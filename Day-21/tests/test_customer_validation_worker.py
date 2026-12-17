"""The worker: the handler on its own, and the real SDK working jobs against the loopback stand-in (not Camunda)."""

import asyncio
import io
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from camunda_orchestration_sdk import CamundaAsyncClient, JobError, WorkerConfig

from camunda30 import customer_validation_worker as worker
from camunda30.client_factory import DEFAULT_TIMEOUT_SECONDS
from camunda30.config import ConnectionSettings
from stub_cluster import StubCluster, activated_job

VALID = {"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}
INVALID = {"customerId": "C-1002", "name": "Ola Nordmann", "email": "ola", "country": "NO"}


def settings_for(cluster, **env) -> ConnectionSettings:
    return ConnectionSettings.from_environment({"CAMUNDA_REST_ADDRESS": cluster.url, **env})


async def until(condition, *, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("the expected requests did not arrive")
        await asyncio.sleep(0.02)


def work(cluster, *, commands, **env):
    """Run the worker until the stand-in has received that many job commands, then stop it the way SIGTERM does."""

    async def scenario():
        task = asyncio.create_task(worker.serve(settings_for(cluster, **env)))
        await until(lambda: task.done() or len(cluster.job_commands()) >= commands)
        task.cancel()
        await asyncio.wait_for(task, 10)

    asyncio.run(scenario())
    return cluster.job_commands()


# --- the handler alone ---------------------------------------------------------------------------------------------


def test_a_valid_and_an_invalid_customer_are_both_results():
    assert worker.validation_variables({"customer": VALID}) == {"customerValid": True, "customerValidationErrors": []}
    assert worker.validation_variables({"customer": INVALID}) == {
        "customerValid": False,
        "customerValidationErrors": ["email is not a valid address"],
    }


@pytest.mark.parametrize("variables", [{}, {"customer": None}, {"customer": "C-1001"}, {"customer": [VALID]}])
def test_a_job_without_a_customer_object_is_an_error(variables):
    with pytest.raises(ValueError, match="variable 'customer' is missing or is not an object"):
        worker.validation_variables(variables)


def test_the_handler_logs_keys_and_outcome_but_no_customer_data():
    lines = []
    job = SimpleNamespace(
        job_key="7",
        process_instance_key="1007",
        variables=SimpleNamespace(to_dict=lambda: {"customer": INVALID}),
        log=SimpleNamespace(info=lines.append),
    )
    result = asyncio.run(worker.handle_validate_customer(job))
    assert result["customerValid"] is False
    assert lines == ["job 7 of process instance 1007 validated, customerValid=False"]


def test_the_long_poll_ends_before_the_http_client_gives_up():
    assert 0 < worker.LONG_POLL_MS <= (DEFAULT_TIMEOUT_SECONDS - 5) * 1000


# --- the real SDK against the stand-in -----------------------------------------------------------------------------


def test_the_activation_request_carries_the_worker_settings():
    with StubCluster() as cluster:

        async def scenario():
            task = asyncio.create_task(worker.serve(settings_for(cluster)))
            await until(lambda: cluster.requests_to("/v2/jobs/activation"))
            task.cancel()
            await asyncio.wait_for(task, 10)

        asyncio.run(scenario())
    assert cluster.requests_to("/v2/jobs/activation")[0].json() == {
        "type": "validate-customer",
        "worker": "customer-validation-python",
        "timeout": 30_000,
        "maxJobsToActivate": 10,
        "requestTimeout": 10_000,
        "fetchVariable": ["customer"],
        "tenantIds": ["<default>"],  # added by the SDK when no tenant is configured
    }


def test_worker_variables_of_the_environment_do_not_change_those_settings(monkeypatch):
    monkeypatch.setenv("CAMUNDA_WORKER_TIMEOUT", "1")
    monkeypatch.setenv("CAMUNDA_WORKER_MAX_CONCURRENT_JOBS", "1")
    monkeypatch.setenv("CAMUNDA_WORKER_REQUEST_TIMEOUT", "600000")
    monkeypatch.setenv("CAMUNDA_WORKER_NAME", "someone-else")
    with StubCluster(jobs=[activated_job(1, {"customer": VALID})]) as cluster:
        work(cluster, commands=1)
    sent = cluster.requests_to("/v2/jobs/activation")[0].json()
    assert (sent["timeout"], sent["maxJobsToActivate"], sent["requestTimeout"], sent["worker"]) == (
        30_000, 10, 10_000, "customer-validation-python")


def test_the_configured_tenant_reaches_the_activation_request():
    with StubCluster(jobs=[activated_job(1, {"customer": VALID})]) as cluster:
        work(cluster, commands=1, CAMUNDA_TENANT_ID="acme")
    assert cluster.requests_to("/v2/jobs/activation")[0].json()["tenantIds"] == ["acme"]


def test_jobs_are_completed_with_the_result_and_broken_input_fails_the_job():
    jobs = [
        activated_job(1, {"customer": VALID}),
        activated_job(2, {"customer": INVALID}),
        activated_job(3, {}),
        activated_job(4, {"customer": "C-1004"}, retries=1),
    ]
    with StubCluster(jobs=jobs) as cluster:
        commands = work(cluster, commands=4)

    assert commands[1, "completion"] == {"variables": {"customerValid": True, "customerValidationErrors": []}}
    assert commands[2, "completion"] == {
        "variables": {"customerValid": False, "customerValidationErrors": ["email is not a valid address"]}
    }
    missing = "variable 'customer' is missing or is not an object"
    assert commands[3, "failure"] == {"retries": 2, "errorMessage": missing, "retryBackOff": 0}
    assert commands[4, "failure"] == {"retries": 0, "errorMessage": missing, "retryBackOff": 0}  # incident on a cluster
    assert len(commands) == 4


def test_basic_authentication_is_sent_with_activation_and_completion():
    with StubCluster(basic=("demo", "demo-password"), jobs=[activated_job(1, {"customer": VALID})]) as cluster:
        work(cluster, commands=1, CAMUNDA_BASIC_AUTH_USERNAME="demo", CAMUNDA_BASIC_AUTH_PASSWORD="demo-password")
    sent = [r for r in cluster.requests if r.path.startswith("/v2/jobs/")]
    assert all(r.headers["authorization"].startswith("Basic ") for r in sent)


def test_a_completion_for_a_job_that_is_gone_is_not_followed_by_a_failure():
    """404 is what the cluster answers when, for example, the job timed out and another worker finished it."""
    jobs = [activated_job(1, {"customer": VALID}), activated_job(2, {"customer": VALID})]
    with StubCluster(jobs=jobs, command_status={1: 404}) as cluster:
        commands = work(cluster, commands=2)
    assert set(commands) == {(1, "completion"), (2, "completion")}


def test_characterization_a_wrong_password_does_not_stop_the_worker():
    with StubCluster(basic=("demo", "right")) as cluster:

        async def scenario():
            settings = settings_for(cluster, CAMUNDA_BASIC_AUTH_USERNAME="demo", CAMUNDA_BASIC_AUTH_PASSWORD="wrong")
            task = asyncio.create_task(worker.serve(settings))
            await until(lambda: len(cluster.requests_to("/v2/jobs/activation")) >= 2)
            still_running = not task.done()
            task.cancel()
            await asyncio.wait_for(task, 10)
            return still_running

        assert asyncio.run(scenario()) is True


def test_characterization_a_return_value_that_is_not_a_dict_completes_without_variables():
    """Why the handler returns a dict: anything else (here the list of errors) is silently dropped by the SDK."""

    async def forgetful(job):
        return ["email is not a valid address"]

    with StubCluster(jobs=[activated_job(1, {"customer": INVALID})]) as cluster:

        async def scenario():
            async with CamundaAsyncClient(configuration={"CAMUNDA_REST_ADDRESS": cluster.url}) as client:
                config = WorkerConfig(job_type="validate-customer", job_timeout_milliseconds=30_000)
                job_worker = client.create_job_worker(config=config, callback=forgetful)
                await until(lambda: cluster.job_commands())
                await job_worker.aclose()

        asyncio.run(scenario())
    assert cluster.job_commands() == {(1, "completion"): {}}
    assert JobError  # the other documented way out of a handler, for BPMN errors (day 19)


# --- the command line ----------------------------------------------------------------------------------------------


def test_wrong_settings_end_with_code_2_before_a_worker_starts():
    out, err = io.StringIO(), io.StringIO()
    code = worker.main([], env={"CAMUNDA_BASIC_AUTH_USERNAME": "demo"}, stdout=out, stderr=err)
    assert code == 2
    assert "CAMUNDA_BASIC_AUTH_PASSWORD is required" in err.getvalue()
    assert out.getvalue() == ""


def test_an_answer_this_sdk_cannot_read_stops_the_worker_with_code_1():
    """A job without a field the 8.10 page requires, as an older server might send it."""
    job = activated_job(1, {"customer": VALID})
    del job["physicalTenantId"]
    out, err = io.StringIO(), io.StringIO()
    with StubCluster(jobs=[job]) as cluster:
        code = worker.main([], env={"CAMUNDA_REST_ADDRESS": cluster.url}, stdout=out, stderr=err)
    assert code == 1
    assert "worker stopped: MissingRequiredFieldError" in err.getvalue() and "physicalTenantId" in err.getvalue()
    assert cluster.job_commands() == {}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_the_program_works_a_job_and_ends_cleanly_on_a_signal(stop_signal):
    sources = str(Path(worker.__file__).resolve().parents[1])
    with StubCluster(jobs=[activated_job(1, {"customer": VALID})]) as cluster:
        env = {**os.environ, "PYTHONPATH": sources, "CAMUNDA_REST_ADDRESS": cluster.url}
        process = subprocess.Popen(
            [sys.executable, "-m", "camunda30.customer_validation_worker"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 30
            while not cluster.job_commands() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            process.send_signal(stop_signal)
            out, err = process.communicate(timeout=20)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    assert process.returncode == 0, err
    assert (1, "completion") in cluster.job_commands()
    assert "worker stopped" in out
    assert "Asha" not in out + err and "asha.rao" not in out + err
