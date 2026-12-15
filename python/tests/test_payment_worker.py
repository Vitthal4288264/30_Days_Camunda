"""The payment worker: the handler on its own, the retry timeline against the payment stub, and the real SDK working jobs
against the loopback stand-in cluster (not Camunda) with the payment stub (not a payment system)."""

import asyncio
import io
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from camunda_orchestration_sdk import JobError, JobFailure

from camunda30 import payment_worker as worker
from camunda30.config import ConfigurationError, ConnectionSettings
from camunda30.payment import PaymentApiError, PaymentApiSettings, PaymentResponse
from payment_stub import PaymentStub
from stub_cluster import StubCluster, activated_job

ORDER = {"orderId": "A-2001", "customerId": "C-1001", "amount": 100, "currency": "INR"}
APPROVED = PaymentResponse("pay-1", "APPROVED", None)
SECRET = "SECRET-4111-1111"


# --- the handler alone, with a fake payment client ------------------------------------------------------------------


class FakePayments:
    """Plays its outcomes in order (the last one repeats): a PaymentResponse is returned, an exception is raised."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes) or [APPROVED]
        self.calls = []

    async def charge(self, request, idempotency_key):
        self.calls.append((request, idempotency_key))
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class Log:
    def __init__(self):
        self.lines = {"info": [], "warning": [], "error": []}

    def __getattr__(self, level):
        return self.lines[level].append

    @property
    def everything(self) -> str:
        return "\n".join(line for lines in self.lines.values() for line in lines)


def make_job(order=ORDER, *, retries=3, variables=None):
    variables = {"order": order} if variables is None else variables
    return SimpleNamespace(
        job_key="7", process_instance_key="1007", retries=retries, log=Log(),
        variables=SimpleNamespace(to_dict=lambda: variables),
    )


def run(payments, job):
    return asyncio.run(worker.payment_handler(payments)(job))


def outcome(payments, job):
    """What the handler did, as a tuple: the variables, or the exception it raised."""
    try:
        return run(payments, job)
    except (JobFailure, JobError) as signal_:
        return signal_


def test_an_approved_payment_completes_the_job_with_three_variables():
    payments = FakePayments()
    job = make_job()
    assert run(payments, job) == {"paymentStatus": "APPROVED", "paymentId": "pay-1", "paymentDeclineReason": None}
    (request, key), = payments.calls
    assert key == "order-A-2001" and request.amount == Decimal("100.00") and request.currency == "INR"
    assert job.log.lines["info"] == ["job 7 of process instance 1007 handled, paymentStatus=APPROVED"]


def test_a_decline_is_a_result_not_an_error():
    declined = PaymentResponse("pay-2", "DECLINED", "over the limit")
    assert run(FakePayments(declined), make_job()) == {
        "paymentStatus": "DECLINED", "paymentId": "pay-2", "paymentDeclineReason": "over the limit",
    }


def test_an_approval_sends_a_null_decline_reason_so_that_an_old_reason_is_overwritten():
    assert "paymentDeclineReason" in run(FakePayments(), make_job())


def test_a_decline_reason_that_comes_with_an_approval_is_not_passed_on():
    odd = PaymentResponse("pay-3", "APPROVED", "left over from an earlier answer")
    assert run(FakePayments(odd), make_job())["paymentDeclineReason"] is None


def test_the_log_has_keys_and_outcome_but_no_order_data():
    job = make_job({**ORDER, "customerId": "C-SECRET"})
    run(FakePayments(), job)
    assert "SECRET" not in job.log.everything and "C-1001" not in job.log.everything


# --- what each kind of failure becomes ------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504, 200, 201, None])
def test_a_failure_that_may_pass_fails_the_job_with_one_retry_fewer_and_a_back_off(status):
    problem = outcome(FakePayments(PaymentApiError("trouble", status)), make_job(retries=3))
    assert isinstance(problem, JobFailure)
    assert (problem.message, problem.retries, problem.retry_back_off) == ("trouble", 2, 10_000)


def test_the_retry_timeline_with_retries_3_in_the_model():
    """Attempt 1 fails -> 2 retries left, 10 s. Attempt 2 -> 1 left, 60 s. Attempt 3 -> 0 left: an incident."""
    payments = FakePayments(PaymentApiError("outage", 503))
    seen = [outcome(payments, make_job(retries=left)) for left in (3, 2, 1)]
    assert [(f.retries, f.retry_back_off) for f in seen] == [(2, 10_000), (1, 60_000), (0, 60_000)]


@pytest.mark.parametrize("status", [409, 422])
def test_a_refused_charge_throws_the_bpmn_error_with_the_reason_as_a_variable(status):
    problem = outcome(FakePayments(PaymentApiError(f"payment API answered HTTP {status}", status)), make_job())
    assert isinstance(problem, JobError)
    assert problem.error_code == "PAYMENT_REJECTED"
    assert problem.message == f"payment API answered HTTP {status}"
    assert problem.variables == {"paymentFailureReason": f"payment API answered HTTP {status}"}


@pytest.mark.parametrize("status", [400, 401, 403, 404, 302])
def test_a_failure_that_waiting_cannot_fix_fails_the_job_with_no_retries_left(status):
    problem = outcome(FakePayments(PaymentApiError(f"payment API answered HTTP {status}", status)), make_job(retries=3))
    assert isinstance(problem, JobFailure)
    assert (problem.retries, problem.retry_back_off) == (0, 0)


@pytest.mark.parametrize(
    ("variables", "message"),
    [
        ({}, "variable 'order' is missing or is not an object"),
        ({"order": None}, "variable 'order' is missing or is not an object"),
        ({"order": "A-2001"}, "variable 'order' is missing or is not an object"),
        ({"order": [ORDER]}, "variable 'order' is missing or is not an object"),
        ({"order": {**ORDER, "amount": "100"}}, "amount must be a number"),
        ({"order": {**ORDER, "amount": 0}}, "amount must be greater than zero"),
        ({"order": {**ORDER, "amount": 100.555}}, "amount has more decimals than the currency allows"),
        ({"order": {**ORDER, "orderId": f"{SECRET} 1"}}, "orderId must be 1 to 64 letters, digits, dots, underscores or hyphens"),
        ({"order": {**ORDER, "currency": SECRET}}, "currency must be an ISO 4217 currency code"),
    ],
)
def test_a_broken_order_fails_the_job_with_no_retries_left_and_no_call_to_the_api(variables, message):
    payments = FakePayments()
    problem = outcome(payments, make_job(variables=variables, retries=3))
    assert isinstance(problem, JobFailure)
    assert (problem.message, problem.retries, problem.retry_back_off) == (message, 0, 0)
    assert payments.calls == []
    assert SECRET not in problem.message


def test_a_failure_nobody_planned_for_fails_the_job_with_the_type_only():
    job = make_job(retries=3)
    problem = outcome(FakePayments(RuntimeError(f"card {SECRET} could not be read")), job)
    assert isinstance(problem, JobFailure)
    assert problem.message == "unexpected RuntimeError while processing the payment"
    assert (problem.retries, problem.retry_back_off) == (2, 10_000)
    assert SECRET not in problem.message
    (line,) = job.log.lines["error"]
    assert re.fullmatch(r"job 7 of process instance 1007: unexpected RuntimeError at test_payment_worker\.py:\d+", line)
    assert isinstance(problem.__cause__, RuntimeError)  # kept for a debugger, not sent anywhere


def test_an_unplanned_failure_on_the_last_attempt_leaves_no_retries():
    assert outcome(FakePayments(KeyError("x")), make_job(retries=1)).retries == 0


def test_a_decision_made_further_down_is_not_wrapped_again():
    chosen = JobFailure("chosen", retries=5, retry_back_off=1)
    assert outcome(FakePayments(chosen), make_job()) is chosen
    thrown = JobError("SOMETHING_ELSE", "x")
    assert outcome(FakePayments(thrown), make_job()) is thrown


def test_cancelling_the_job_is_not_turned_into_a_failure():
    async def scenario():
        task = asyncio.ensure_future(worker.payment_handler(FakePayments(asyncio.CancelledError()))(make_job()))
        await asyncio.wait({task})
        return task.cancelled()

    assert asyncio.run(scenario()) is True


def test_a_warning_has_the_keys_the_status_line_and_the_reaction_but_nothing_else():
    job = make_job()
    outcome(FakePayments(PaymentApiError("payment API answered HTTP 503", 503)), job)
    assert job.log.lines["warning"] == [
        "job 7 of process instance 1007: payment API answered HTTP 503, reaction RETRY_LATER"
    ]


def test_the_worker_settings_and_the_timeout_rule():
    config = worker.worker_config()
    assert (config.job_type, config.worker_name, config.job_timeout_milliseconds) == ("process-payment", "payment-python", 60_000)
    assert (config.max_concurrent_jobs, config.request_timeout_milliseconds, config.fetch_variables) == (4, 10_000, ["order"])
    worker.check_timeouts(PaymentApiSettings(timeout_seconds=59.9))
    for seconds in (60, 61, 600):
        with pytest.raises(ConfigurationError, match="must be shorter than the job timeout of 60 seconds"):
            worker.check_timeouts(PaymentApiSettings(timeout_seconds=seconds))


# --- the retry timeline against the payment stub (a real HTTP API with a memory) ------------------------------------


@contextmanager
def payment_stub(**options):
    server = PaymentStub(0, **options)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def stub_settings(server, token=None, timeout=5.0) -> PaymentApiSettings:
    return PaymentApiSettings(f"http://127.0.0.1:{server.server_port}", token, timeout)


def attempts(server, retries_per_attempt, *, timeout=5.0, order=ORDER):
    """The handler with the real HTTP client, once per attempt, the way the cluster would hand the job out again."""

    async def scenario():
        async with worker.HttpPaymentClient(stub_settings(server, timeout=timeout)) as payments:
            handler = worker.payment_handler(payments)
            results = []
            for retries in retries_per_attempt:
                try:
                    results.append(await handler(make_job(order, retries=retries)))
                except (JobFailure, JobError) as signal_:
                    results.append(signal_)
            return results

    return asyncio.run(scenario())


def test_two_outages_then_a_payment_charged_once():
    with payment_stub(fail_first=2) as server:
        first, second, third = attempts(server, (3, 2, 1))
        charged = list(server.payments)
    assert (first.message, first.retries, first.retry_back_off) == ("payment API answered HTTP 503", 2, 10_000)
    assert (second.retries, second.retry_back_off) == (1, 60_000)
    assert third == {"paymentStatus": "APPROVED", "paymentId": "pay-1", "paymentDeclineReason": None}
    assert charged == ["order-A-2001"]


def test_three_outages_use_up_the_retries():
    with payment_stub(fail_first=3) as server:
        results = attempts(server, (3, 2, 1))
    assert [r.retries for r in results] == [2, 1, 0]  # 0 left: the cluster raises an incident


def test_a_timeout_does_not_charge_twice_because_the_key_brings_the_first_payment_back():
    """The stub records the charge and then holds the answer back, as a provider could when it is slow."""
    with payment_stub(delay_first=1.0) as server:
        first, second = attempts(server, (3, 2), timeout=0.3)
        charged = list(server.payments)
    assert isinstance(first, JobFailure) and first.message == "payment API did not answer within 0.3 s"
    assert (first.retries, first.retry_back_off) == (2, 10_000)
    assert second == {"paymentStatus": "APPROVED", "paymentId": "pay-1", "paymentDeclineReason": None}
    assert charged == ["order-A-2001"]  # one payment, two attempts


def test_a_changed_amount_under_the_same_order_is_rejected_and_becomes_the_bpmn_error():
    with payment_stub() as server:
        first, second = attempts(server, (3,)), attempts(server, (3,), order={**ORDER, "amount": 200})
    assert first[0]["paymentStatus"] == "APPROVED"
    assert isinstance(second[0], JobError) and second[0].error_code == "PAYMENT_REJECTED"
    assert second[0].message == "payment API answered HTTP 409"


def test_a_wrong_token_is_an_incident_at_once():
    with payment_stub(token="right") as server:
        (result,) = attempts(server, (3,))
    assert isinstance(result, JobFailure) and result.message == "payment API answered HTTP 401" and result.retries == 0


def test_an_amount_over_the_limit_is_declined_and_completes():
    with payment_stub() as server:
        (result,) = attempts(server, (3,), order={**ORDER, "amount": 20000})
    assert result["paymentStatus"] == "DECLINED" and result["paymentDeclineReason"] == "amount over the stub's limit"


# --- the real SDK against the stand-in cluster ---------------------------------------------------------------------


def settings_for(cluster, **env) -> ConnectionSettings:
    return ConnectionSettings.from_environment({"CAMUNDA_REST_ADDRESS": cluster.url, **env})


async def until(condition, *, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("the expected requests did not arrive")
        await asyncio.sleep(0.02)


def work(cluster, payment, *, commands, **options):
    """Run the worker until the stand-in has received that many job commands, then stop it the way SIGTERM does."""

    async def scenario():
        task = asyncio.create_task(worker.serve(settings_for(cluster), payment, **options))
        await until(lambda: task.done() or len(cluster.job_commands()) >= commands)
        task.cancel()
        await asyncio.wait_for(task, 10)

    asyncio.run(scenario())
    return cluster.job_commands()


def payment_job(key, order=ORDER, *, retries=3):
    return activated_job(key, {"order": order}, job_type="process-payment", retries=retries)


def test_the_activation_request_carries_the_worker_settings():
    with StubCluster() as cluster:

        async def scenario():
            task = asyncio.create_task(worker.serve(settings_for(cluster), PaymentApiSettings()))
            await until(lambda: cluster.requests_to("/v2/jobs/activation"))
            task.cancel()
            await asyncio.wait_for(task, 10)

        asyncio.run(scenario())
    assert cluster.requests_to("/v2/jobs/activation")[0].json() == {
        "type": "process-payment",
        "worker": "payment-python",
        "timeout": 60_000,
        "maxJobsToActivate": 4,
        "requestTimeout": 10_000,
        "fetchVariable": ["order"],
        "tenantIds": ["<default>"],
    }


def test_worker_variables_of_the_environment_do_not_change_those_settings(monkeypatch):
    monkeypatch.setenv("CAMUNDA_WORKER_TIMEOUT", "1")
    monkeypatch.setenv("CAMUNDA_WORKER_MAX_CONCURRENT_JOBS", "1")
    monkeypatch.setenv("CAMUNDA_WORKER_NAME", "someone-else")
    with payment_stub() as server, StubCluster(jobs=[payment_job(1)]) as cluster:
        work(cluster, stub_settings(server), commands=1)
    sent = cluster.requests_to("/v2/jobs/activation")[0].json()
    assert (sent["timeout"], sent["maxJobsToActivate"], sent["worker"]) == (60_000, 4, "payment-python")


def test_an_approved_and_a_declined_order_complete_their_jobs_with_the_variables():
    jobs = [payment_job(1), payment_job(2, {**ORDER, "orderId": "A-2002", "amount": 20000})]
    with payment_stub() as server, StubCluster(jobs=jobs) as cluster:
        commands = work(cluster, stub_settings(server), commands=2)
    # The worker handles both jobs at once, so which one the stub numbers first is not fixed: compare without the number.
    approved, declined = commands[1, "completion"]["variables"], commands[2, "completion"]["variables"]
    assert (approved["paymentStatus"], approved["paymentDeclineReason"]) == ("APPROVED", None)
    assert (declined["paymentStatus"], declined["paymentDeclineReason"]) == ("DECLINED", "amount over the stub's limit")
    assert {approved["paymentId"], declined["paymentId"]} == {"pay-1", "pay-2"}
    assert set(approved) == set(declined) == {"paymentStatus", "paymentId", "paymentDeclineReason"}
    assert len(commands) == 2


def test_an_outage_becomes_a_failure_command_with_the_retries_left_and_the_back_off_in_milliseconds():
    jobs = [payment_job(1, retries=3), payment_job(2, {**ORDER, "orderId": "A-2002"}, retries=1)]
    with payment_stub(fail_first=5) as server, StubCluster(jobs=jobs) as cluster:
        commands = work(cluster, stub_settings(server), commands=2)
    message = "payment API answered HTTP 503"
    assert commands[1, "failure"] == {"retries": 2, "errorMessage": message, "retryBackOff": 10_000}
    assert commands[2, "failure"] == {"retries": 0, "errorMessage": message, "retryBackOff": 60_000}  # incident on a cluster


def test_a_refused_charge_becomes_an_error_command_with_the_code_and_the_variable():
    with payment_stub() as server, StubCluster(jobs=[payment_job(1, {**ORDER, "amount": 200})]) as cluster:
        # The order was charged before with another amount, so the stub answers 409 to the same key.
        server.charge("order-A-2001", {**ORDER, "amount": Decimal("100.00")})
        commands = work(cluster, stub_settings(server), commands=1)
    assert commands[1, "error"] == {
        "errorCode": "PAYMENT_REJECTED",
        "errorMessage": "payment API answered HTTP 409",
        "variables": {"paymentFailureReason": "payment API answered HTTP 409"},
    }


def test_bad_setup_and_bad_data_become_failure_commands_without_retries():
    jobs = [payment_job(1), payment_job(2, {**ORDER, "orderId": "A-2002", "amount": "100"})]
    with payment_stub(token="right") as server, StubCluster(jobs=jobs) as cluster:
        commands = work(cluster, stub_settings(server), commands=2)
        assert server.payments == {} and server.refused == {}  # the broken order never reached the API
    assert commands[1, "failure"] == {"retries": 0, "errorMessage": "payment API answered HTTP 401", "retryBackOff": 0}
    assert commands[2, "failure"] == {"retries": 0, "errorMessage": "amount must be a number", "retryBackOff": 0}


def test_an_api_that_is_down_is_a_failure_with_a_back_off():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    payment = PaymentApiSettings(f"http://127.0.0.1:{port}", None, 2)
    with StubCluster(jobs=[payment_job(1)]) as cluster:
        commands = work(cluster, payment, commands=1)
    assert commands[1, "failure"] == {
        "retries": 2, "errorMessage": "payment API call failed: ConnectError", "retryBackOff": 10_000,
    }


def test_an_unplanned_exception_reaches_the_cluster_as_its_type_only():
    class Exploding:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def charge(self, request, key):
            raise ValueError(f"card {SECRET}")

    with StubCluster(jobs=[payment_job(1)]) as cluster:
        commands = work(cluster, PaymentApiSettings(), commands=1, payments_factory=lambda settings: Exploding())
    assert commands[1, "failure"] == {
        "retries": 2, "errorMessage": "unexpected ValueError while processing the payment", "retryBackOff": 10_000,
    }
    assert SECRET not in str(cluster.requests)


def test_the_token_is_sent_to_the_payment_api_and_not_to_the_cluster():
    with payment_stub(token="right") as server, StubCluster(jobs=[payment_job(1)]) as cluster:
        commands = work(cluster, stub_settings(server, token="right"), commands=1)
    assert (1, "completion") in commands
    assert "right" not in str([r.body for r in cluster.requests]) and "bearer" not in str(
        [r.headers for r in cluster.requests]
    ).lower()


# --- the command line ----------------------------------------------------------------------------------------------


def test_wrong_settings_of_both_kinds_end_with_code_2_before_a_worker_starts():
    out, err = io.StringIO(), io.StringIO()
    env = {"CAMUNDA_BASIC_AUTH_USERNAME": "demo", "PAYMENT_API_BASE_URL": "nope", "PAYMENT_API_TOKEN": SECRET}
    assert worker.main([], env=env, stdout=out, stderr=err) == 2
    assert "CAMUNDA_BASIC_AUTH_PASSWORD is required" in err.getvalue()
    assert "PAYMENT_API_BASE_URL must be an http or https URL with a host" in err.getvalue()
    assert out.getvalue() == "" and SECRET not in err.getvalue()


def test_a_payment_timeout_longer_than_the_job_timeout_ends_with_code_2():
    out, err = io.StringIO(), io.StringIO()
    code = worker.main([], env={"PAYMENT_API_TIMEOUT_SECONDS": "90"}, stdout=out, stderr=err)
    assert code == 2 and "must be shorter than the job timeout of 60 seconds" in err.getvalue()


def test_an_answer_this_sdk_cannot_read_stops_the_worker_with_code_1():
    job = payment_job(1)
    del job["physicalTenantId"]
    out, err = io.StringIO(), io.StringIO()
    with StubCluster(jobs=[job]) as cluster:
        env = {"CAMUNDA_REST_ADDRESS": cluster.url, "PAYMENT_API_TOKEN": SECRET}
        code = worker.main([], env=env, stdout=out, stderr=err)
    assert code == 1 and "worker stopped: MissingRequiredFieldError" in err.getvalue()
    assert "worker payment-python for job type process-payment" in out.getvalue()
    assert "token set" in out.getvalue() and SECRET not in out.getvalue() + err.getvalue()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_the_program_charges_an_order_and_ends_cleanly_on_a_signal(stop_signal):
    sources = str(Path(worker.__file__).resolve().parents[1])
    with payment_stub() as server, StubCluster(jobs=[payment_job(1)]) as cluster:
        env = {
            **os.environ, "PYTHONPATH": sources, "CAMUNDA_REST_ADDRESS": cluster.url,
            "PAYMENT_API_BASE_URL": f"http://127.0.0.1:{server.server_port}", "NO_PROXY": "127.0.0.1,localhost",
        }
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            env.pop(name, None)
        process = subprocess.Popen(
            [sys.executable, "-m", "camunda30.payment_worker"],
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
        charged = list(server.payments)
    assert process.returncode == 0, err
    assert cluster.job_commands()[1, "completion"]["variables"]["paymentStatus"] == "APPROVED"
    assert charged == ["order-A-2001"] and "worker stopped" in out
    assert "C-1001" not in out + err
