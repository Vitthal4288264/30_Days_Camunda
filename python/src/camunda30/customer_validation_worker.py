"""A job worker for the job type "validate-customer". The Python twin of the Java worker from day 9.

    python -m camunda30.customer_validation_worker      # or: camunda30-validate-customer

It activates jobs, validates the "customer" variable and completes each job with "customerValid" and
"customerValidationErrors". Stop it with Ctrl-C or SIGTERM. Connection settings come from the environment (day 15).

How the SDK turns what the handler does into a command:

* returning a dict completes the job with those variables;
* raising an exception fails the job with one retry fewer, str(exception) as the error message and no back-off.

A customer that breaks a rule is a normal result, so the job is completed. A job without a "customer" object is a
fault in the process data: the handler raises, and with no retries left the cluster raises an incident.

Exit codes: 0 stopped on request, 1 the worker stopped on an error, 2 the settings are wrong. A wrong address or
password does not end the worker: the SDK logs "Error polling" and tries again.
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any, TextIO

from camunda_orchestration_sdk import ConnectedJobContext, WorkerConfig

from .client_factory import build_async_client
from .config import ConfigurationError, ConnectionSettings
from .customer_validation import validate_customer

JOB_TYPE = "validate-customer"
WORKER_NAME = "customer-validation-python"
CUSTOMER_VARIABLE = "customer"
VALID_VARIABLE = "customerValid"
ERRORS_VARIABLE = "customerValidationErrors"

# How long an activated job stays reserved for this worker, and how many the worker holds at once (as in Java).
JOB_TIMEOUT_MS = 30_000
MAX_CONCURRENT_JOBS = 10
# How long the cluster may hold an empty activation request open. It has to stay well below the HTTP timeout of the
# client (client_factory.DEFAULT_TIMEOUT_SECONDS), or every poll that finds no job ends as a timeout error.
LONG_POLL_MS = 10_000

EXIT_OK = 0
EXIT_WORKER_FAILED = 1
EXIT_BAD_SETTINGS = 2

ClientFactory = Callable[..., Any]


def validation_variables(variables: Mapping[str, object]) -> dict[str, object]:
    """The job's variables in, the variables to set on the process instance out."""
    customer = variables.get(CUSTOMER_VARIABLE)
    if not isinstance(customer, dict):
        raise ValueError(f"variable '{CUSTOMER_VARIABLE}' is missing or is not an object")
    errors = validate_customer(customer)
    return {VALID_VARIABLE: not errors, ERRORS_VARIABLE: errors}


async def handle_validate_customer(job: ConnectedJobContext) -> dict[str, object]:
    """One job. It is "async def", so it runs on the event loop: fine for pure checks, not for blocking calls."""
    result = validation_variables(job.variables.to_dict())
    # Keys and the outcome only: the customer's data stays out of the log.
    job.log.info(
        f"job {job.job_key} of process instance {job.process_instance_key} validated, "
        f"{VALID_VARIABLE}={result[VALID_VARIABLE]}"
    )
    return result


def worker_config() -> WorkerConfig:
    """Set explicitly, so CAMUNDA_WORKER_* variables do not change these four numbers and names."""
    return WorkerConfig(
        job_type=JOB_TYPE,
        worker_name=WORKER_NAME,
        job_timeout_milliseconds=JOB_TIMEOUT_MS,
        max_concurrent_jobs=MAX_CONCURRENT_JOBS,
        request_timeout_milliseconds=LONG_POLL_MS,
        fetch_variables=[CUSTOMER_VARIABLE],
    )


async def serve(settings: ConnectionSettings, *, client_factory: ClientFactory = build_async_client) -> None:
    """Run the worker until this task is cancelled or the SDK gives the worker up (then the error is raised).

    On cancellation run_workers() closes the worker and returns. Jobs that are still being handled at that moment are
    cancelled; the cluster hands them out again when their timeout ends.
    """
    async with client_factory(settings) as client:
        client.create_job_worker(config=worker_config(), callback=handle_validate_customer)
        await client.run_workers()


async def _serve_until_signalled(settings: ConnectionSettings) -> None:
    task = asyncio.current_task()
    assert task is not None
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    except NotImplementedError:  # Windows: Ctrl-C still works
        pass
    await serve(settings)


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="camunda30-validate-customer", description=f"Work jobs of type {JOB_TYPE} until stopped."
    )
    parser.parse_args(argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr

    try:
        settings = ConnectionSettings.from_environment(env, secret_files=True)
    except ConfigurationError as error:
        for problem in error.problems:
            print(f"settings: {problem}", file=err)
        return EXIT_BAD_SETTINGS

    print(f"worker {WORKER_NAME} for job type {JOB_TYPE}: {settings.describe()}", file=out, flush=True)
    try:
        asyncio.run(_serve_until_signalled(settings))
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
