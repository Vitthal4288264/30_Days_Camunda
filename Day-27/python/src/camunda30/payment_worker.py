"""A job worker for the job type "process-payment" that charges an order and handles every way that can go wrong.
The Python twin of PaymentJobs.java (days 11 and 12).

    python -m camunda30.payment_worker      # or: camunda30-process-payment

It reads the "order" variable, charges it through the payment API with an idempotency key built from the order id, and
completes the job with "paymentStatus", "paymentId" and "paymentDeclineReason". Stop it with Ctrl-C or SIGTERM.
Connection settings come from the environment (day 15), payment API settings from PAYMENT_API_* (see .env.example).

What the handler does with each outcome, and the SDK command that follows:

* approved or declined: returns a dict, so the job is completed. The gateway in the model tells the two apart;
* the API refuses the charge (409, 422): raises JobError("PAYMENT_REJECTED", ...), a BPMN error, which the error
  boundary event of bpmn/day12_payment_failures.bpmn catches;
* it may work later (no response, 408, 429, 5xx, an unusable 2xx): raises JobFailure with one retry fewer and a
  back-off, so the same task is tried again, and an incident follows when no retries are left;
* the order variable or the setup is wrong (a 400, 401, 403, 404, a broken order): raises JobFailure with 0 retries,
  which raises an incident at once;
* anything the handler did not plan for: also a JobFailure, with a message that holds only the exception's type.

A job that times out is not a failure: the cluster hands it out again and no retry is used up. So the HTTP timeout has
to stay well below the job timeout (check_timeouts), or a slow API could repeat the same job without end.

Exit codes: 0 stopped on request, 1 the worker stopped on an error, 2 the settings are wrong.
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
import traceback
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from camunda_orchestration_sdk import ConnectedJobContext, JobError, JobFailure, WorkerConfig

from . import customer_validation_worker
from .client_factory import build_async_client
from .config import ConfigurationError, ConnectionSettings
from .payment import DECLINED, HttpPaymentClient, PaymentApiError, PaymentApiSettings, PaymentClient, PaymentRequest
from .payment_failures import Reaction, reaction_to, retry_back_off_ms

JOB_TYPE = "process-payment"
WORKER_NAME = "payment-python"
ORDER_VARIABLE = "order"
STATUS_VARIABLE = "paymentStatus"
PAYMENT_ID_VARIABLE = "paymentId"
DECLINE_REASON_VARIABLE = "paymentDeclineReason"
PAYMENT_REJECTED_ERROR = "PAYMENT_REJECTED"
FAILURE_VARIABLE = "paymentFailureReason"

# As in the Java application.yaml: the job belongs to the worker for a minute, and four jobs are held at once.
JOB_TIMEOUT_MS = 60_000
MAX_CONCURRENT_JOBS = 4
# For a failure nobody planned for. Planned failures carry their own back-off (payment_failures.retry_back_off_ms).
UNPLANNED_BACK_OFF_MS = 10_000

EXIT_OK = 0
EXIT_WORKER_FAILED = 1
EXIT_BAD_SETTINGS = 2

ClientFactory = Callable[..., Any]
PaymentsFactory = Callable[[PaymentApiSettings], Any]
Handler = Callable[[ConnectedJobContext], Awaitable[dict[str, object]]]


def read_order(variables: Mapping[str, object]) -> PaymentRequest:
    """The charge to make. A broken order is a fault in the process data: a retry would read the same variable, so the
    job fails with no retries left and an incident shows it. Once the variable is corrected the incident can be resolved."""
    order = variables.get(ORDER_VARIABLE)
    if not isinstance(order, dict):
        raise JobFailure(f"variable '{ORDER_VARIABLE}' is missing or is not an object", retries=0)
    try:
        return PaymentRequest.from_order(order)
    except ValueError as invalid:  # the message names the field, never its value
        raise JobFailure(str(invalid), retries=0) from invalid


def signal_for(reaction: Reaction, failure: PaymentApiError, retries_left: int) -> JobError | JobFailure:
    """The exception the SDK turns into a command for this failure. retries_left is what the job will have after it."""
    message = str(failure)
    if reaction is Reaction.RETRY_LATER:
        return JobFailure(message, retries=retries_left, retry_back_off=retry_back_off_ms(retries_left))
    if reaction is Reaction.REJECT:
        return JobError(PAYMENT_REJECTED_ERROR, message, {FAILURE_VARIABLE: message})
    return JobFailure(message, retries=0)


def payment_handler(payments: PaymentClient) -> Handler:
    """The handler for one payment client. All jobs of the worker share it."""

    async def handle_process_payment(job: ConnectedJobContext) -> dict[str, object]:
        try:
            return await _process(job, payments)
        except (JobError, JobFailure):
            raise  # already a decision
        except Exception as unplanned:
            raise _unplanned(job, unplanned) from unplanned

    return handle_process_payment


async def _process(job: ConnectedJobContext, payments: PaymentClient) -> dict[str, object]:
    request = read_order(job.variables.to_dict())
    retries_left = max(job.retries - 1, 0)  # what the job has after this attempt; the SDK computes the same
    try:
        response = await payments.charge(request, request.idempotency_key)
    except PaymentApiError as failure:
        reaction = reaction_to(failure)
        # Keys, the status line and the reaction only: no order, no token, no response body.
        job.log.warning(
            f"job {job.job_key} of process instance {job.process_instance_key}: {failure}, reaction {reaction.value}"
        )
        raise signal_for(reaction, failure, retries_left) from failure
    job.log.info(
        f"job {job.job_key} of process instance {job.process_instance_key} handled, {STATUS_VARIABLE}={response.status}"
    )
    # All three every time: a None overwrites a decline reason that an earlier pass over the same instance left.
    return {
        STATUS_VARIABLE: response.status,
        PAYMENT_ID_VARIABLE: response.payment_id,
        DECLINE_REASON_VARIABLE: response.decline_reason if response.status == DECLINED else None,
    }


def _unplanned(job: ConnectedJobContext, error: Exception) -> JobFailure:
    """A bug or a case nobody thought of. The SDK would send str(error) to the cluster, and the text of an exception can
    quote the data that caused it, so only its type goes out. Where it happened goes to the log, without values."""
    name = type(error).__name__
    frames = traceback.extract_tb(error.__traceback__)
    where = f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "unknown"
    job.log.error(f"job {job.job_key} of process instance {job.process_instance_key}: unexpected {name} at {where}")
    return JobFailure(
        f"unexpected {name} while processing the payment",
        retries=max(job.retries - 1, 0),
        retry_back_off=UNPLANNED_BACK_OFF_MS,
    )


def worker_config() -> WorkerConfig:
    """Set explicitly, so CAMUNDA_WORKER_* variables do not change these numbers and names."""
    return WorkerConfig(
        job_type=JOB_TYPE,
        worker_name=WORKER_NAME,
        job_timeout_milliseconds=JOB_TIMEOUT_MS,
        max_concurrent_jobs=MAX_CONCURRENT_JOBS,
        request_timeout_milliseconds=customer_validation_worker.LONG_POLL_MS,
        fetch_variables=[ORDER_VARIABLE],
    )


def check_timeouts(payment: PaymentApiSettings) -> None:
    """One call must end before the job does. Otherwise the cluster hands the job out again while the first call may
    still be running, and no retry is used up."""
    if payment.timeout_seconds * 1000 >= JOB_TIMEOUT_MS:
        raise ConfigurationError(
            [f"PAYMENT_API_TIMEOUT_SECONDS must be shorter than the job timeout of {JOB_TIMEOUT_MS // 1000} seconds"]
        )


async def serve(
    settings: ConnectionSettings,
    payment: PaymentApiSettings,
    *,
    client_factory: ClientFactory = build_async_client,
    payments_factory: PaymentsFactory = HttpPaymentClient,
) -> None:
    """Run the worker until this task is cancelled or the SDK gives the worker up (then the error is raised)."""
    check_timeouts(payment)
    async with payments_factory(payment) as payments, client_factory(settings) as client:
        client.create_job_worker(config=worker_config(), callback=payment_handler(payments))
        await client.run_workers()


async def _serve_until_signalled(settings: ConnectionSettings, payment: PaymentApiSettings) -> None:
    task = asyncio.current_task()
    assert task is not None
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    except NotImplementedError:  # Windows: Ctrl-C still works
        pass
    await serve(settings, payment)


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="camunda30-process-payment", description=f"Work jobs of type {JOB_TYPE} until stopped."
    )
    parser.parse_args(argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr

    problems: list[str] = []
    settings = payment = None
    try:
        settings = ConnectionSettings.from_environment(env, secret_files=True)
    except ConfigurationError as error:
        problems.extend(error.problems)
    try:
        payment = PaymentApiSettings.from_environment(env)
        check_timeouts(payment)
    except ConfigurationError as error:
        problems.extend(error.problems)
    if problems or settings is None or payment is None:
        for problem in problems:
            print(f"settings: {problem}", file=err)
        return EXIT_BAD_SETTINGS

    print(
        f"worker {WORKER_NAME} for job type {JOB_TYPE}: {settings.describe()}; payment API {payment.describe()}",
        file=out,
        flush=True,
    )
    try:
        asyncio.run(_serve_until_signalled(settings, payment))
    except (KeyboardInterrupt, asyncio.CancelledError):  # stopped before the worker was up
        pass
    except Exception as error:
        reason = error.args[0] if error.args else ""  # MissingRequiredFieldError is a KeyError: str() would quote it
        print(f"worker stopped: {type(error).__name__}: {reason}", file=err)
        return EXIT_WORKER_FAILED
    print("worker stopped", file=out)
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
