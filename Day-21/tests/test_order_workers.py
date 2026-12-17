"""Both workers in one program, and how the real SDK runs handlers concurrently, against the loopback stand-in.

The stand-in is not Camunda. The "characterization" tests pin down what SDK 10.4.6 does with handlers. They count how
many are running at the same time instead of measuring time, so a slow machine cannot turn them red or green.
"""

import asyncio
import io
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from camunda_orchestration_sdk import CamundaAsyncClient, JobFailure, WorkerConfig

from camunda30 import order_workers
from camunda30.config import ConnectionSettings
from camunda30.inventory import InMemoryInventory
from stub_cluster import StubCluster, activated_job

CUSTOMER = {"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}


def order(order_id="A-1", quantity=4, sku="BOLT-10") -> dict:
    return {"orderId": order_id, "items": [{"sku": sku, "quantity": quantity}]}


def reserve_job(key, variables, **more) -> dict:
    return activated_job(key, variables, job_type="reserve-inventory", **more)


def settings_for(cluster) -> ConnectionSettings:
    return ConnectionSettings.from_environment({"CAMUNDA_REST_ADDRESS": cluster.url})


async def until(condition, *, seconds=15.0):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("the expected state was not reached")
        await asyncio.sleep(0.02)


async def stop(task):
    """The way SIGTERM stops the program."""
    task.cancel()
    await asyncio.wait_for(task, 10)


def fake_job(variables):
    lines = []
    job = SimpleNamespace(
        job_key="7", process_instance_key="1007",
        variables=SimpleNamespace(to_dict=lambda: variables),
        log=SimpleNamespace(info=lines.append),
    )
    return job, lines


# --- the handler alone ---------------------------------------------------------------------------------------------


def test_the_handler_returns_all_three_variables_for_both_outcomes():
    handler = order_workers.reserve_inventory_handler(InMemoryInventory({"BOLT-10": 4}))

    async def scenario():
        first, _ = fake_job({"order": order("A-1")})
        second, _ = fake_job({"order": order("A-2")})
        return await handler(first), await handler(second)

    reserved, refused = asyncio.run(scenario())
    assert reserved == {"reservationStatus": "RESERVED", "reservationId": "res-1", "reservationReason": None}
    assert refused == {"reservationStatus": "OUT_OF_STOCK", "reservationId": None,
                       "reservationReason": "not enough stock for BOLT-10"}


@pytest.mark.parametrize(
    ("variables", "message"),
    [
        ({}, "variable 'order' is missing or is not an object"),
        ({"order": "A-1"}, "variable 'order' is missing or is not an object"),
        ({"order": order(quantity=0)}, "quantity must be a whole number from 1 to 1000"),
        ({"order": order("A-1", quantity=5)}, "the order id was reserved before with different quantities"),
    ],
    ids=["no order", "text", "bad quantity", "conflict"],
)
def test_a_problem_a_retry_cannot_fix_fails_the_job_with_no_retries_left(variables, message):
    inventory = InMemoryInventory({"BOLT-10": 100})
    handler = order_workers.reserve_inventory_handler(inventory)

    async def scenario():
        await handler(fake_job({"order": order("A-1")})[0])
        await handler(fake_job(variables)[0])

    with pytest.raises(JobFailure) as failure:
        asyncio.run(scenario())
    assert (failure.value.message, failure.value.retries, failure.value.retry_back_off) == (message, 0, 0)
    assert inventory.available("BOLT-10") == 96


def test_the_handler_logs_keys_and_outcome_but_no_order_data():
    job, lines = fake_job({"order": {**order("ORDER-SECRET"), "customerId": "C-SECRET"}})
    asyncio.run(order_workers.reserve_inventory_handler(InMemoryInventory({"BOLT-10": 4}))(job))
    assert lines == ["job 7 of process instance 1007 handled, reservationStatus=RESERVED, reservationId=res-1"]


# --- both workers, the real SDK ------------------------------------------------------------------------------------


def serve_until(cluster, inventory, condition):
    async def scenario():
        task = asyncio.create_task(order_workers.serve(settings_for(cluster), inventory))
        await until(lambda: task.done() or condition())
        await stop(task)

    asyncio.run(scenario())


def test_each_worker_asks_for_its_own_jobs_with_its_own_settings():
    with StubCluster() as cluster:
        serve_until(cluster, InMemoryInventory({}), lambda: len(cluster.requests_to("/v2/jobs/activation")) >= 2)
    bodies = {r.json()["type"]: r.json() for r in cluster.requests_to("/v2/jobs/activation")}
    assert bodies["reserve-inventory"] == {
        "type": "reserve-inventory", "worker": "order-python", "timeout": 30_000, "maxJobsToActivate": 16,
        "requestTimeout": 10_000, "fetchVariable": ["order"], "tenantIds": ["<default>"],
    }
    assert bodies["validate-customer"]["worker"] == "customer-validation-python"
    assert bodies["validate-customer"]["maxJobsToActivate"] == 10


def test_jobs_of_both_types_are_completed_or_failed():
    jobs = [
        activated_job(1, {"customer": CUSTOMER}),
        reserve_job(2, {"order": order("A-1")}),
        reserve_job(3, {"order": order("A-1")}),  # the same order again
        reserve_job(4, {"order": order("A-2", quantity=1000)}),
        reserve_job(5, {"order": order("A-3", quantity=0)}),
    ]
    inventory = InMemoryInventory({"BOLT-10": 10})
    with StubCluster(jobs=jobs) as cluster:
        serve_until(cluster, inventory, lambda: len(cluster.job_commands()) >= 5)
    commands = cluster.job_commands()
    assert commands[1, "completion"]["variables"] == {"customerValid": True, "customerValidationErrors": []}
    reserved = {"reservationStatus": "RESERVED", "reservationId": "res-1", "reservationReason": None}
    assert commands[2, "completion"]["variables"] == commands[3, "completion"]["variables"] == reserved
    assert commands[4, "completion"]["variables"] == {
        "reservationStatus": "OUT_OF_STOCK", "reservationId": None, "reservationReason": "not enough stock for BOLT-10"}
    assert commands[5, "failure"] == {
        "retries": 0, "errorMessage": "quantity must be a whole number from 1 to 1000", "retryBackOff": 0}
    assert inventory.available("BOLT-10") == 6


def test_a_waiting_inventory_does_not_hold_up_customer_validation():
    """The reservation waits for its "database" until the validations are done. That only ends if the other worker
    keeps working on the same event loop."""
    jobs = [reserve_job(1, {"order": order()})] + [activated_job(k, {"customer": CUSTOMER}) for k in (2, 3, 4)]
    with StubCluster(jobs=jobs) as cluster:

        async def scenario():
            database_answers = asyncio.Event()
            inventory = InMemoryInventory({"BOLT-10": 10}, save=database_answers.wait)
            task = asyncio.create_task(order_workers.serve(settings_for(cluster), inventory))
            await until(lambda: len(cluster.job_commands()) >= 3)
            before = set(cluster.job_commands())
            database_answers.set()
            await until(lambda: len(cluster.job_commands()) >= 4)
            await stop(task)
            return before

        before = asyncio.run(scenario())
    assert before == {(2, "completion"), (3, "completion"), (4, "completion")}
    assert (1, "completion") in cluster.job_commands()


def test_an_unreadable_job_of_one_worker_stops_the_whole_program():
    broken = reserve_job(1, {"order": order()})
    del broken["physicalTenantId"]
    out, err = io.StringIO(), io.StringIO()
    with StubCluster(jobs=[broken]) as cluster:
        code = order_workers.main([], env={"CAMUNDA_REST_ADDRESS": cluster.url}, stdout=out, stderr=err)
    assert code == 1
    assert "workers stopped: MissingRequiredFieldError" in err.getvalue()


# --- how the SDK runs handlers (characterization) ------------------------------------------------------------------


def run_handler(handler, *, jobs, slots, **worker_options):
    """One worker with the given handler until every job has a command. Returns the stand-in for inspection."""
    with StubCluster(jobs=[activated_job(k, {}, job_type="probe") for k in range(1, jobs + 1)]) as cluster:

        async def scenario():
            async with CamundaAsyncClient(configuration={"CAMUNDA_REST_ADDRESS": cluster.url}) as client:
                config = WorkerConfig(job_type="probe", job_timeout_milliseconds=30_000, max_concurrent_jobs=slots)
                worker = client.create_job_worker(config=config, callback=handler, **worker_options)
                await until(lambda: len(cluster.job_commands()) >= jobs)
                await worker.aclose()

        asyncio.run(scenario())
    return cluster


class Gauge:
    """How many are inside right now, and the most there ever were."""

    def __init__(self):
        self.now = self.peak = 0
        self._lock = threading.Lock()

    def __enter__(self):
        with self._lock:
            self.now += 1
            self.peak = max(self.peak, self.now)

    def __exit__(self, *exc):
        with self._lock:
            self.now -= 1


def test_characterization_async_handlers_overlap_where_they_await():
    arrived = []
    everyone = None

    async def handler(job):
        nonlocal everyone
        everyone = everyone or asyncio.Event()
        arrived.append(job.job_key)
        if len(arrived) == 5:
            everyone.set()
        await asyncio.wait_for(everyone.wait(), 5)  # ends only if all five are in flight together
        return {}

    commands = run_handler(handler, jobs=5, slots=5).job_commands()
    assert {kind for _, kind in commands} == {"completion"}


def test_characterization_max_concurrent_jobs_limits_how_many_are_held():
    gauge = Gauge()

    async def handler(job):
        with gauge:
            await asyncio.sleep(0.2)
        return {}

    cluster = run_handler(handler, jobs=6, slots=3)
    assert gauge.peak == 3
    asked = [r.json()["maxJobsToActivate"] for r in cluster.requests_to("/v2/jobs/activation")]
    assert asked[0] == 3 and max(asked) == 3


def test_characterization_a_blocking_call_in_an_async_handler_runs_the_jobs_one_at_a_time():
    """The mistake to avoid. time.sleep gives nothing back to the event loop, so no other job can start."""
    gauge = Gauge()

    async def blocking(job):
        with gauge:
            time.sleep(0.05)
        return {}

    run_handler(blocking, jobs=4, slots=4)
    assert gauge.peak == 1


def test_asyncio_to_thread_lets_a_blocking_call_overlap():
    together = threading.Barrier(3, timeout=5)

    async def handler(job):
        await asyncio.to_thread(together.wait)  # raises unless three threads wait at once
        return {}

    commands = run_handler(handler, jobs=3, slots=3).job_commands()
    assert {kind for _, kind in commands} == {"completion"}


def test_characterization_a_plain_def_handler_runs_in_a_thread_pool():
    together = threading.Barrier(3, timeout=5)
    threads = set()

    def handler(job):
        threads.add(threading.get_ident())
        together.wait()
        return {}

    commands = run_handler(handler, jobs=3, slots=3).job_commands()
    assert {kind for _, kind in commands} == {"completion"}
    assert len(threads) == 3 and threading.get_ident() not in threads


# --- the command line ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"INVENTORY_SEED": "BOLT-10"}, "settings: INVENTORY_SEED: a stock entry must look like SKU=quantity"),
        ({"CAMUNDA_BASIC_AUTH_USERNAME": "demo"}, "CAMUNDA_BASIC_AUTH_PASSWORD is required"),
    ],
    ids=["stock", "connection"],
)
def test_wrong_settings_end_with_code_2_before_a_worker_starts(env, message):
    out, err = io.StringIO(), io.StringIO()
    assert order_workers.main([], env=env, stdout=out, stderr=err) == 2
    assert message in err.getvalue() and out.getvalue() == ""


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_the_program_works_both_job_types_and_ends_cleanly_on_a_signal(stop_signal):
    sources = str(Path(order_workers.__file__).resolve().parents[1])
    jobs = [activated_job(1, {"customer": CUSTOMER}), reserve_job(2, {"order": order("ORDER-SECRET", quantity=2)})]
    with StubCluster(jobs=jobs) as cluster:
        env = {**os.environ, "PYTHONPATH": sources, "CAMUNDA_REST_ADDRESS": cluster.url, "INVENTORY_SEED": "BOLT-10=1"}
        process = subprocess.Popen(
            [sys.executable, "-m", "camunda30.order_workers"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 30
            while len(cluster.job_commands()) < 2 and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            process.send_signal(stop_signal)
            out, err = process.communicate(timeout=20)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    assert process.returncode == 0, err
    # INVENTORY_SEED was read: one unit is not enough for two.
    assert cluster.job_commands()[2, "completion"]["variables"]["reservationStatus"] == "OUT_OF_STOCK"
    assert (1, "completion") in cluster.job_commands()
    assert "workers stopped" in out
    assert "Asha" not in out + err and "ORDER-SECRET" not in out + err
