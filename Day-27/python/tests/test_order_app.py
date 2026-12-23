"""The order application (day 20): the real SDK working jobs of all three types against the loopback stand-in cluster
(not Camunda), with a payment client that the test controls or with the payment stub (not a payment system)."""

import asyncio
import contextlib
import io
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from loguru import logger

from camunda30 import order_app
from camunda30.app_settings import AppSettings
from camunda30.config import ConnectionSettings
from camunda30.inventory import InMemoryInventory
from camunda30.payment import PaymentApiSettings, PaymentResponse
from payment_stub import PaymentStub
from stub_cluster import StubCluster, activated_job

pytestmark = pytest.mark.usefixtures("restore_logging")

ORDER = {
    "orderId": "A-2001", "customerId": "C-SECRET", "amount": 100, "currency": "INR",
    "items": [{"sku": "BOLT-10", "quantity": 2}],
}
CUSTOMER = {
    "customerId": "C-SECRET", "name": "Asha SECRET", "email": "asha.SECRET@example.com", "age": 30, "country": "IN",
}


def customer_job(key):
    return activated_job(key, {"customer": CUSTOMER}, job_type="validate-customer")


def inventory_job(key, order=ORDER):
    return activated_job(key, {"order": order}, job_type="reserve-inventory")


def payment_job(key, order=ORDER):
    return activated_job(key, {"order": order}, job_type="process-payment")


class Payments:
    """A payment client that answers when the test says so."""

    def __init__(self, *, held=False):
        self.held = held
        self.release = None
        self.calls = []
        self.cancelled = 0

    async def __aenter__(self):
        self.release = asyncio.Event()
        if not self.held:
            self.release.set()
        return self

    async def __aexit__(self, *exc):
        return None

    async def charge(self, request, key):
        self.calls.append(key)
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        return PaymentResponse("pay-1", "APPROVED", None)


async def until(condition, *, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("it did not happen in time")
        await asyncio.sleep(0.02)


class Running:
    """serve() as a task, with its events."""

    def __init__(self, cluster, payments, inventory=None, **env):
        self.stop, self.force = asyncio.Event(), asyncio.Event()
        app = AppSettings.from_environment(env)
        self.task = asyncio.create_task(
            order_app.serve(
                ConnectionSettings.from_environment({"CAMUNDA_REST_ADDRESS": cluster.url}),
                PaymentApiSettings(),
                app,
                inventory or InMemoryInventory(app.stock),
                stop=self.stop,
                force=self.force,
                payments_factory=lambda settings: payments,
            )
        )

    async def ended(self, seconds=10.0):
        return await asyncio.wait_for(self.task, seconds)


@contextlib.contextmanager
def recorded_logs():
    records = []
    sink = logger.add(lambda message: records.append(message.record), level="DEBUG", format="{message}")
    try:
        yield records
    finally:
        logger.remove(sink)


def messages(records):
    return [record["message"] for record in records]


def all_three_jobs():
    return [customer_job(1), inventory_job(2), payment_job(3)]


def test_one_application_completes_a_job_of_each_of_the_three_types():
    payments = Payments()
    with StubCluster(jobs=all_three_jobs()) as cluster:

        async def scenario():
            running = Running(cluster, payments)
            await until(lambda: len(cluster.job_commands()) == 3)
            running.stop.set()
            assert await running.ended() == 0

        asyncio.run(scenario())
    commands = {key: body["variables"] for (key, kind), body in cluster.job_commands().items() if kind == "completion"}
    assert commands[1] == {"customerValid": True, "customerValidationErrors": []}
    assert commands[2] == {"reservationStatus": "RESERVED", "reservationId": "res-1", "reservationReason": None}
    assert commands[3]["paymentStatus"] == "APPROVED" and payments.calls == ["order-A-2001"]


def test_the_activation_requests_carry_the_limits_from_the_environment():
    env = {
        "ORDER_APP_VALIDATE_CUSTOMER_MAX_JOBS": "3", "ORDER_APP_RESERVE_INVENTORY_TIMEOUT_SECONDS": "45",
        "ORDER_APP_PROCESS_PAYMENT_MAX_JOBS": "2", "ORDER_APP_PROCESS_PAYMENT_TIMEOUT_SECONDS": "90",
    }
    with StubCluster() as cluster:

        async def scenario():
            running = Running(cluster, Payments(), **env)
            await until(lambda: len({r.json()["type"] for r in cluster.requests_to("/v2/jobs/activation")}) == 3)
            running.stop.set()
            await running.ended()

        asyncio.run(scenario())
    asked = {r.json()["type"]: r.json() for r in cluster.requests_to("/v2/jobs/activation")}
    limits = {name: (body["maxJobsToActivate"], body["timeout"]) for name, body in asked.items()}
    assert limits == {
        "validate-customer": (3, 30_000), "reserve-inventory": (16, 45_000), "process-payment": (2, 90_000),
    }


def test_a_running_job_finishes_after_the_stop_and_its_result_is_sent():
    payments = Payments(held=True)
    with StubCluster(jobs=[payment_job(1)]) as cluster, recorded_logs() as records:

        async def scenario():
            running = Running(cluster, payments)
            await until(lambda: payments.calls)
            running.stop.set()
            await until(lambda: any(m.startswith("stopping:") for m in messages(records)))
            cluster.jobs.append(inventory_job(2))  # arrives after the stop: nobody may take it
            await asyncio.sleep(1.5)  # longer than the second the SDK sleeps between two polls
            assert not running.task.done() and cluster.job_commands() == {}
            payments.release.set()
            assert await running.ended() == 0

        asyncio.run(scenario())
        left = [job["jobKey"] for job in cluster.jobs]
    assert list(cluster.job_commands()) == [(1, "completion")] and left == ["2"]
    assert "stopping: no new jobs are taken, 1 in progress, waiting up to 15 s" in messages(records)


@pytest.mark.parametrize("how", ["drain-time-over", "second-signal"])
def test_a_job_that_does_not_finish_is_cancelled_and_nothing_is_sent_for_it(how):
    payments = Payments(held=True)
    env = {"ORDER_APP_DRAIN_SECONDS": "1" if how == "drain-time-over" else "600"}
    with StubCluster(jobs=[payment_job(1)]) as cluster, recorded_logs() as records:

        async def scenario():
            running = Running(cluster, payments, **env)
            await until(lambda: payments.calls)
            started = time.monotonic()
            running.stop.set()
            if how == "second-signal":
                await asyncio.sleep(0.2)
                running.force.set()
            assert await running.ended() == 1
            return time.monotonic() - started

        took = asyncio.run(scenario())
    assert cluster.job_commands() == {} and payments.cancelled == 1
    assert (1.0 <= took < 5) if how == "drain-time-over" else took < 1.0
    assert "1 job(s) not finished: cancelled, the cluster hands them out again after their timeout" in messages(records)
    assert [r["extra"]["outcome"] for r in records if r["extra"].get("outcome")] == ["cancelled"]


def test_a_worker_the_sdk_gives_up_ends_the_application_after_the_others_drained():
    payments = Payments(held=True)
    unreadable = customer_job(2)
    del unreadable["physicalTenantId"]
    with StubCluster(jobs=[payment_job(1)]) as cluster, recorded_logs() as records:

        async def scenario():
            running = Running(cluster, payments)
            await until(lambda: payments.calls)
            cluster.jobs.append(unreadable)
            await until(lambda: any(m.startswith("stopping:") for m in messages(records)))
            assert not running.task.done()
            payments.release.set()
            with pytest.raises(Exception, match="physicalTenantId") as caught:
                await running.ended()
            assert type(caught.value).__name__ == "MissingRequiredFieldError"

        asyncio.run(scenario())
    assert list(cluster.job_commands()) == [(1, "completion")]


def test_a_failing_database_fails_the_job_with_a_back_off_and_without_its_text():
    class BrokenInventory:
        async def reserve(self, order):
            raise sqlite3.OperationalError("disk I/O error at /secret/path")

    with StubCluster(jobs=[inventory_job(1)]) as cluster:

        async def scenario():
            running = Running(cluster, Payments(), inventory=BrokenInventory())
            await until(lambda: cluster.job_commands())
            running.stop.set()
            await running.ended()

        asyncio.run(scenario())
    assert cluster.job_commands()[1, "failure"] == {
        "retries": 2, "errorMessage": "inventory store failed: OperationalError", "retryBackOff": 5_000,
    }


def test_a_broken_order_is_still_an_incident_at_once():
    with StubCluster(jobs=[inventory_job(1, {"orderId": "A-1", "items": []})]) as cluster:

        async def scenario():
            running = Running(cluster, Payments())
            await until(lambda: cluster.job_commands())
            running.stop.set()
            await running.ended()

        asyncio.run(scenario())
    assert cluster.job_commands()[1, "failure"]["retries"] == 0


def test_every_job_has_one_closing_line_with_its_keys_and_no_line_holds_the_data():
    with StubCluster(jobs=all_three_jobs()) as cluster, recorded_logs() as records:

        async def scenario():
            running = Running(cluster, Payments())
            await until(lambda: len(cluster.job_commands()) == 3)
            running.stop.set()
            await running.ended()

        asyncio.run(scenario())
    done = {r["extra"]["job_key"]: r["extra"] for r in records if r["message"] == "job done"}
    assert {key: extra["job_type"] for key, extra in done.items()} == {
        "1": "validate-customer", "2": "reserve-inventory", "3": "process-payment",
    }
    assert all(extra["process_instance_key"] == str(int(key) + 1000) for key, extra in done.items())
    everything = "".join(f"{r['message']} {r['extra']}" for r in records)
    assert "SECRET" not in everything


# --- main() and the program ----------------------------------------------------------------------------------------


def run_main(argv, env):
    out, err = io.StringIO(), io.StringIO()
    return order_app.main(argv, env=env, stdout=out, stderr=err), out.getvalue(), err.getvalue()


def test_check_config_prints_the_settings_without_secrets_and_touches_nothing(tmp_path):
    token = tmp_path / "token"
    token.write_text("SECRET-token\n")
    database = tmp_path / "stock.db"
    env = {"PAYMENT_API_TOKEN_FILE": str(token), "INVENTORY_DB": str(database), "ORDER_APP_DRAIN_SECONDS": "20"}
    code, out, err = run_main(["--check-config"], env)
    assert (code, err) == (0, "")
    assert "token set" in out and "drain 20 s" in out and "authentication NONE" in out
    assert "SECRET" not in out and not database.exists()


def test_wrong_settings_end_with_code_2_and_every_problem():
    env = {"CAMUNDA_BASIC_AUTH_USERNAME": "demo", "ORDER_APP_LOG_LEVEL": "loud", "PAYMENT_API_TIMEOUT_SECONDS": "x"}
    code, out, err = run_main([], env)
    assert (code, out) == (2, "")
    assert err.count("settings: ") == 3


def test_a_database_that_cannot_be_used_ends_with_code_2(tmp_path):
    env = {"INVENTORY_DB": str(tmp_path / "no" / "such" / "folder.db")}
    code, _, err = run_main([], env)
    assert code == 2 and "settings: INVENTORY_DB: cannot use the database (OperationalError)" in err


def test_an_answer_the_sdk_cannot_read_ends_with_code_1():
    job = payment_job(1)
    del job["physicalTenantId"]
    with StubCluster(jobs=[job]) as cluster:
        code, _, err = run_main([], {"CAMUNDA_REST_ADDRESS": cluster.url, "ORDER_APP_LOG_FORMAT": "json"})
    assert code == 1
    assert "order application stopped: MissingRequiredFieldError" in json.loads(err.splitlines()[-1])["message"]


def test_a_client_secret_from_a_file_reaches_the_token_endpoint_and_no_log(tmp_path, monkeypatch):
    secret = tmp_path / "client-secret"
    secret.write_text("SECRET-from-file\n")
    with StubCluster(jobs=[customer_job(1)], oauth_client=("app", "SECRET-from-file")) as cluster:
        env = {
            "CAMUNDA_REST_ADDRESS": cluster.url, "CAMUNDA_CLIENT_ID": "app",
            "CAMUNDA_CLIENT_SECRET_FILE": str(secret), "CAMUNDA_OAUTH_URL": f"{cluster.url}/oauth/token",
        }
        for name, value in env.items():  # the SDK reads the process environment as well
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("CAMUNDA_TOKEN_CACHE_DISABLED", "true")
        settings, _, app = order_app.read_settings(env)
        with recorded_logs() as records:

            async def scenario():
                stop = asyncio.Event()
                task = asyncio.create_task(
                    order_app.serve(settings, PaymentApiSettings(), app, InMemoryInventory(app.stock), stop=stop)
                )
                await until(lambda: cluster.job_commands() or task.done())
                stop.set()
                await asyncio.wait_for(task, 10)

            asyncio.run(scenario())
    assert (1, "completion") in cluster.job_commands()
    assert cluster.requests_to("/oauth/token")[0].form()["client_secret"] == "SECRET-from-file"
    assert "SECRET" not in "".join(f"{r['message']} {r['extra']}" for r in records) + repr(settings)


@contextlib.contextmanager
def payment_stub(**options):
    server = PaymentStub(0, **options)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def program_environment(cluster, **env):
    sources = str(Path(order_app.__file__).resolve().parents[1])
    environment = {
        **os.environ, "PYTHONPATH": sources, "CAMUNDA_REST_ADDRESS": cluster.url,
        "NO_PROXY": "127.0.0.1,localhost", "ORDER_APP_LOG_FORMAT": "json", **env,
    }
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        environment.pop(name, None)
    return environment


def run_program(env, ready, stop_signal):
    """Start the program, wait until ready() is true, signal it. Returns (exit code, output, log lines)."""
    process = subprocess.Popen(
        [sys.executable, "-m", "camunda30.order_app"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        deadline = time.monotonic() + 30
        while not ready() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        process.send_signal(stop_signal)
        out, err = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    return process.returncode, out + err, [json.loads(line) for line in err.splitlines()]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_the_program_finishes_a_slow_payment_on_a_signal_and_remembers_the_stock_after_a_restart(tmp_path, stop_signal):
    token = tmp_path / "token"
    token.write_text("SECRET-token\n")
    database = str(tmp_path / "stock.db")
    with payment_stub(token="SECRET-token", delay_first=1.5) as server:
        env_of = lambda cluster: program_environment(  # noqa: E731
            cluster, INVENTORY_DB=database, PAYMENT_API_TOKEN_FILE=str(token),
            PAYMENT_API_BASE_URL=f"http://127.0.0.1:{server.server_port}",
        )
        with StubCluster(jobs=all_three_jobs()) as cluster:
            # Signalled while the payment API still holds back its answer.
            code, output, log = run_program(
                env_of(cluster),
                lambda: server.payments and {(1, "completion"), (2, "completion")} <= set(cluster.job_commands()),
                stop_signal,
            )
        assert code == 0, output
        assert set(cluster.job_commands()) == {(1, "completion"), (2, "completion"), (3, "completion")}
        assert cluster.job_commands()[3, "completion"]["variables"]["paymentStatus"] == "APPROVED"
        first_reservation = cluster.job_commands()[2, "completion"]["variables"]
        said = [entry["message"] for entry in log]
        assert "stopping: no new jobs are taken, 1 in progress, waiting up to 15 s" in said
        assert said[-1] == "order application stopped"
        assert "SECRET" not in output

        # A new process: the same order gets the same reservation, and a second order the next number.
        other = {**ORDER, "orderId": "A-2002"}
        with StubCluster(jobs=[inventory_job(4), inventory_job(5, other)]) as cluster:
            code, output, _ = run_program(env_of(cluster), lambda: len(cluster.job_commands()) == 2, stop_signal)
        assert code == 0, output
        assert cluster.job_commands()[4, "completion"]["variables"] == first_reservation
        assert cluster.job_commands()[5, "completion"]["variables"]["reservationId"] == "res-2"
    with contextlib.closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT quantity FROM stock WHERE sku = 'BOLT-10'").fetchone() == (96,)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_second_signal_stops_the_program_without_waiting_for_the_job():
    with payment_stub(delay_first=20.0) as server, StubCluster(jobs=[payment_job(1)]) as cluster:
        env = program_environment(
            cluster, PAYMENT_API_BASE_URL=f"http://127.0.0.1:{server.server_port}",
            PAYMENT_API_TIMEOUT_SECONDS="30", ORDER_APP_DRAIN_SECONDS="600",
        )
        process = subprocess.Popen(
            [sys.executable, "-m", "camunda30.order_app"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        try:
            deadline = time.monotonic() + 30
            while not server.payments and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            process.send_signal(signal.SIGTERM)
            time.sleep(0.5)
            assert process.poll() is None  # still waiting for the payment
            process.send_signal(signal.SIGTERM)
            _, err = process.communicate(timeout=8)  # far less than the 20 s the payment API needs
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    assert process.returncode == 0, err
    assert "1 job(s) not finished: cancelled" in err and cluster.job_commands() == {}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_stock_seed_for_an_existing_database_is_ignored_with_a_warning(tmp_path):
    database = str(tmp_path / "stock.db")
    order_app.SqliteInventory(database, {"BOLT-10": 1})
    with StubCluster() as cluster:
        env = program_environment(cluster, INVENTORY_DB=database, INVENTORY_SEED="BOLT-10=500")
        code, output, log = run_program(env, lambda: cluster.requests_to("/v2/jobs/activation"), signal.SIGTERM)
    assert code == 0, output
    assert [e["level"] for e in log if e["message"] == "the database already exists, so INVENTORY_SEED is ignored"] == ["WARNING"]
