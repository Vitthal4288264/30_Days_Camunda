"""The order workers in one program, on one asyncio event loop.

    python -m camunda30.order_workers      # or: camunda30-order-workers

It runs two job workers side by side: "validate-customer" (day 16, unchanged) and "reserve-inventory" (the Python
twin of the Java worker from day 13). Stop it with Ctrl-C or SIGTERM. Connection settings come from the environment
(day 15). The stock comes from INVENTORY_SEED, for example "BOLT-10=100,NUT-20=100", and lives in this process only.

How the concurrency works:

* each worker has its own polling task and its own limit of jobs held at once;
* every job is a task on the same event loop. Jobs overlap wherever a handler awaits, and only there;
* so an "async def" handler must never block (time.sleep, a synchronous HTTP or database call): that stops every job
  and both pollers. Use an async library, or "await asyncio.to_thread(...)", or write a plain "def" handler, which
  the SDK runs in a thread pool.

Exit codes: 0 stopped on request, 1 a worker stopped on an error (both are then closed), 2 the settings are wrong.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, TextIO

from camunda_orchestration_sdk import ConnectedJobContext, JobFailure, WorkerConfig

from . import customer_validation_worker
from .client_factory import build_async_client
from .config import ConfigurationError, ConnectionSettings
from .inventory import (
    DEFAULT_STOCK,
    ConflictingOrderError,
    InMemoryInventory,
    OrderError,
    OrderRequest,
    parse_stock,
)

JOB_TYPE = "reserve-inventory"
WORKER_NAME = "order-python"
ORDER_VARIABLE = "order"
STATUS_VARIABLE = "reservationStatus"
RESERVATION_ID_VARIABLE = "reservationId"
REASON_VARIABLE = "reservationReason"
STOCK_SETTING = "INVENTORY_SEED"

# As in the Java application.yaml of day 13.
JOB_TIMEOUT_MS = 30_000
MAX_CONCURRENT_JOBS = 16

EXIT_OK = 0
EXIT_WORKER_FAILED = 1
EXIT_BAD_SETTINGS = 2

ClientFactory = Callable[..., Any]
Handler = Callable[[ConnectedJobContext], Awaitable[dict[str, object]]]


def reserve_inventory_handler(inventory: InMemoryInventory) -> Handler:
    """The handler for one inventory. All jobs of the worker share it."""

    async def handle_reserve_inventory(job: ConnectedJobContext) -> dict[str, object]:
        order = job.variables.to_dict().get(ORDER_VARIABLE)
        try:
            if not isinstance(order, dict):
                raise OrderError(f"variable '{ORDER_VARIABLE}' is missing or is not an object")
            reservation = await inventory.reserve(OrderRequest.from_order(order))
        except (OrderError, ConflictingOrderError) as problem:
            # Trying again gives the same answer: no retries left, so a person looks at it (as in Java).
            raise JobFailure(str(problem), retries=0) from problem
        # Keys and the outcome only: the order stays out of the log.
        job.log.info(
            f"job {job.job_key} of process instance {job.process_instance_key} handled, "
            f"{STATUS_VARIABLE}={reservation.status}, {RESERVATION_ID_VARIABLE}={reservation.reservation_id}"
        )
        # All three every time: a None overwrites what an earlier pass over the same instance may have left.
        return {
            STATUS_VARIABLE: reservation.status,
            RESERVATION_ID_VARIABLE: reservation.reservation_id,
            REASON_VARIABLE: reservation.reason,
        }

    return handle_reserve_inventory


def inventory_worker_config() -> WorkerConfig:
    """Set explicitly, so CAMUNDA_WORKER_* variables do not change these."""
    return WorkerConfig(
        job_type=JOB_TYPE,
        worker_name=WORKER_NAME,
        job_timeout_milliseconds=JOB_TIMEOUT_MS,
        max_concurrent_jobs=MAX_CONCURRENT_JOBS,
        request_timeout_milliseconds=customer_validation_worker.LONG_POLL_MS,
        fetch_variables=[ORDER_VARIABLE],
    )


async def serve(
    settings: ConnectionSettings,
    inventory: InMemoryInventory,
    *,
    client_factory: ClientFactory = build_async_client,
) -> None:
    """Run both workers until this task is cancelled or the SDK gives one of them up (then the error is raised)."""
    async with client_factory(settings) as client:
        client.create_job_worker(
            config=customer_validation_worker.worker_config(),
            callback=customer_validation_worker.handle_validate_customer,
        )
        client.create_job_worker(config=inventory_worker_config(), callback=reserve_inventory_handler(inventory))
        await client.run_workers()


async def _serve_until_signalled(settings: ConnectionSettings, stock: Mapping[str, int]) -> None:
    task = asyncio.current_task()
    assert task is not None
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    except NotImplementedError:  # Windows: Ctrl-C still works
        pass
    await serve(settings, InMemoryInventory(stock))


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="camunda30-order-workers",
        description=f"Work jobs of types {customer_validation_worker.JOB_TYPE} and {JOB_TYPE} until stopped.",
    )
    parser.parse_args(argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    source = env if env is not None else os.environ

    try:
        settings = ConnectionSettings.from_environment(env, secret_files=True)
        stock = parse_stock(source.get(STOCK_SETTING, "").strip() or DEFAULT_STOCK)
    except ConfigurationError as error:
        for problem in error.problems:
            print(f"settings: {problem}", file=err)
        return EXIT_BAD_SETTINGS
    except ValueError as error:
        print(f"settings: {STOCK_SETTING}: {error}", file=err)
        return EXIT_BAD_SETTINGS

    job_types = f"{customer_validation_worker.JOB_TYPE} and {JOB_TYPE}"
    print(f"workers for job types {job_types}: {settings.describe()}", file=out, flush=True)
    try:
        asyncio.run(_serve_until_signalled(settings, stock))
    except (KeyboardInterrupt, asyncio.CancelledError):  # stopped before the workers were up
        pass
    except Exception as error:
        reason = error.args[0] if error.args else ""  # MissingRequiredFieldError is a KeyError: str() would quote it
        print(f"workers stopped: {type(error).__name__}: {reason}", file=err)
        return EXIT_WORKER_FAILED
    print("workers stopped", file=out)
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
