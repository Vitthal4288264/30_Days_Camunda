"""The order application: the three workers of bpmn/day14_order_fulfillment.bpmn in one program.

    camunda30-order-app                  # or: python -m camunda30.order_app
    camunda30-order-app --check-config   # read and check the environment, print it without secrets, and stop

The handlers are those of days 16, 17 and 19, unchanged. What this adds: limits, shutdown, logs and the inventory
file come from the environment (app_settings), secrets can come from files (secret_files), log lines carry the job
(logs), and stopping lets the jobs in progress finish.

Stopping (SIGTERM or Ctrl-C): no new jobs are taken, the running ones get ORDER_APP_DRAIN_SECONDS to finish and send
their result, and what is left is cancelled. The cluster hands a cancelled job out again when its timeout ends, which
is safe because the inventory and the payment call answer a repeat with the first result. A second signal stops at once.

The SDK's run_workers() cancels running jobs as soon as it is stopped, so this module waits for the workers itself. To
do that it reads three attributes of the SDK's JobWorker that its documentation does not describe (polling_task,
running, active_jobs). The SDK version is pinned, and tests with the real SDK fail if they change.

Exit codes: 0 stopped on request, 1 a worker stopped on an error, 2 the settings are wrong.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import os
import signal
import sqlite3
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, TextIO

from camunda_orchestration_sdk import ConnectedJobContext, JobFailure, WorkerConfig
from loguru import logger

from . import customer_validation_worker, order_workers, payment_worker
from .app_settings import DATABASE_VARIABLE, STOCK_VARIABLE, AppSettings, job_timeout_variable
from .client_factory import build_async_client
from .config import ConfigurationError, ConnectionSettings
from .inventory import InMemoryInventory
from .inventory_store import SqliteInventory
from .logs import Handler, configure_logging, job_logging
from .payment import TIMEOUT_VARIABLE, HttpPaymentClient, PaymentApiSettings
from .secret_files import resolve_secret_files

if TYPE_CHECKING:  # the SDK does not export the class at its top level
    from camunda_orchestration_sdk.runtime.job_worker import JobWorker

# The wait before a job whose database call failed is tried again.
STORE_BACK_OFF_MS = 5_000
# How often the drain looks whether the jobs are done.
DRAIN_CHECK_SECONDS = 0.05

EXIT_OK = 0
EXIT_WORKER_FAILED = 1
EXIT_BAD_SETTINGS = 2

ClientFactory = Callable[..., Any]
PaymentsFactory = Callable[[PaymentApiSettings], Any]


def retry_store_errors(handler: Handler) -> Handler:
    """A locked or broken database may work a moment later. Without this the SDK would send the exception's text to the
    cluster and allow the next attempt at once."""

    async def handle(job: ConnectedJobContext) -> dict[str, object]:
        try:
            return await handler(job)
        except sqlite3.Error as error:
            raise JobFailure(
                f"inventory store failed: {type(error).__name__}",
                retries=max(job.retries - 1, 0),
                retry_back_off=STORE_BACK_OFF_MS,
            ) from error

    return handle


def worker_configs(app: AppSettings) -> list[WorkerConfig]:
    """The configurations of the single workers with the limits of the settings put in."""
    return [
        dataclasses.replace(
            config,
            max_concurrent_jobs=app.limits[config.job_type].max_jobs,
            job_timeout_milliseconds=app.limits[config.job_type].job_timeout_seconds * 1000,
        )
        for config in (
            customer_validation_worker.worker_config(),
            order_workers.inventory_worker_config(),
            payment_worker.worker_config(),
        )
    ]


def check_payment_timeout(app: AppSettings, payment: PaymentApiSettings) -> None:
    """The payment call must end before its job does, whatever the two were set to."""
    job_seconds = app.limits[payment_worker.JOB_TYPE].job_timeout_seconds
    if payment.timeout_seconds >= job_seconds:
        raise ConfigurationError(
            [f"{TIMEOUT_VARIABLE} must be shorter than {job_timeout_variable(payment_worker.JOB_TYPE)} ({job_seconds} s)"]
        )


async def wait_for_stop(workers: Sequence[JobWorker], stop: asyncio.Event) -> BaseException | None:
    """Returns when "stop" is set, or with the error of a worker whose polling ended on one."""
    stopping = asyncio.create_task(stop.wait())
    watched = {stopping, *(worker.polling_task for worker in workers)}
    try:
        while len(watched) > 1:
            done, watched = await asyncio.wait(watched, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task is not stopping and not task.cancelled() and task.exception() is not None:
                    return task.exception()
            if stopping in done:
                return None
        return RuntimeError("every worker stopped polling by itself")
    finally:
        stopping.cancel()


async def drain(workers: Sequence[JobWorker], seconds: float, force: asyncio.Event) -> int:
    """Stops the polling and waits for the running jobs. Returns how many were still running at the end.

    A job the cluster activates in an answer that is cut off here is never seen; it comes back after its timeout.
    """
    for worker in workers:
        worker.running = False
        if worker.polling_task is not None:
            worker.polling_task.cancel()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    busy = sum(worker.active_jobs for worker in workers)
    logger.info(f"stopping: no new jobs are taken, {busy} in progress, waiting up to {seconds:g} s")
    # A job counts as active until the SDK has sent its result.
    while busy and loop.time() < deadline and not force.is_set():
        await asyncio.sleep(DRAIN_CHECK_SECONDS)
        busy = sum(worker.active_jobs for worker in workers)
    if busy:
        logger.warning(f"{busy} job(s) not finished: cancelled, the cluster hands them out again after their timeout")
    return busy


async def serve(
    settings: ConnectionSettings,
    payment: PaymentApiSettings,
    app: AppSettings,
    inventory: InMemoryInventory | SqliteInventory,
    *,
    stop: asyncio.Event,
    force: asyncio.Event | None = None,
    client_factory: ClientFactory = build_async_client,
    payments_factory: PaymentsFactory = HttpPaymentClient,
) -> int:
    """Run the three workers until "stop" is set, then drain. Returns the number of jobs that had to be cancelled.

    A worker that the SDK gives up (an answer it cannot read, for example) ends the run too: the others are drained and
    then its error is raised.
    """
    force = force or asyncio.Event()
    async with payments_factory(payment) as payments, client_factory(settings) as client:
        handlers: dict[str, Handler] = {
            customer_validation_worker.JOB_TYPE: customer_validation_worker.handle_validate_customer,
            order_workers.JOB_TYPE: retry_store_errors(order_workers.reserve_inventory_handler(inventory)),
            payment_worker.JOB_TYPE: payment_worker.payment_handler(payments),
        }
        workers: list[JobWorker] = []
        try:
            for config in worker_configs(app):
                callback = job_logging(config.job_type, handlers[config.job_type])
                workers.append(client.create_job_worker(config=config, callback=callback))
            failure = await wait_for_stop(workers, stop)
            cancelled = await drain(workers, app.drain_seconds, force)
        finally:
            await asyncio.gather(*(worker.aclose() for worker in workers), return_exceptions=True)
    if failure is not None:
        raise failure
    return cancelled


async def _serve_until_signalled(
    settings: ConnectionSettings,
    payment: PaymentApiSettings,
    app: AppSettings,
    inventory: InMemoryInventory | SqliteInventory,
) -> None:
    stop, force = asyncio.Event(), asyncio.Event()

    def on_signal() -> None:
        (force if stop.is_set() else stop).set()

    try:
        for stop_signal in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(stop_signal, on_signal)
    except NotImplementedError:  # Windows: Ctrl-C ends the program without draining
        pass
    await serve(settings, payment, app, inventory, stop=stop, force=force)


def read_settings(env: Mapping[str, str]) -> tuple[ConnectionSettings, PaymentApiSettings, AppSettings]:
    """All three groups of settings. Raises ConfigurationError with every problem of all of them."""
    resolved, problems = resolve_secret_files(env)
    results: list[Any] = []
    for read in (ConnectionSettings, PaymentApiSettings, AppSettings):
        try:
            results.append(read.from_environment(resolved))
        except ConfigurationError as error:
            problems.extend(error.problems)
    if len(results) == 3:
        try:
            check_payment_timeout(results[2], results[1])
        except ConfigurationError as error:
            problems.extend(error.problems)
    if problems:
        raise ConfigurationError(problems)
    return results[0], results[1], results[2]


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="camunda30-order-app", description="Run the order process workers until stopped."
    )
    parser.add_argument("--check-config", action="store_true", help="check the environment, print it and stop")
    arguments = parser.parse_args(argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr

    try:
        settings, payment, app = read_settings(os.environ if env is None else env)
    except ConfigurationError as error:
        for problem in error.problems:
            print(f"settings: {problem}", file=err)
        return EXIT_BAD_SETTINGS

    summary = (
        f"cluster: {settings.describe()}",
        f"payment API: {payment.describe()}",
        f"workers: {app.describe()}",
    )
    if arguments.check_config:
        # Only the values: nothing is opened or contacted.
        for line in summary:
            print(line, file=out)
        return EXIT_OK

    configure_logging(app.log_level, app.log_format, err)
    for line in summary:
        logger.info(line)
    try:
        inventory = SqliteInventory(app.database, app.stock) if app.database else InMemoryInventory(app.stock)
    except sqlite3.Error as error:
        print(f"settings: {DATABASE_VARIABLE}: cannot use the database ({type(error).__name__})", file=err)
        return EXIT_BAD_SETTINGS
    if isinstance(inventory, SqliteInventory) and not inventory.seeded and app.stock_was_set:
        logger.warning(f"the database already exists, so {STOCK_VARIABLE} is ignored")

    try:
        asyncio.run(_serve_until_signalled(settings, payment, app, inventory))
    except (KeyboardInterrupt, asyncio.CancelledError):  # stopped before the workers were up, or on Windows
        pass
    except Exception as error:
        reason = error.args[0] if error.args else ""  # MissingRequiredFieldError is a KeyError: str() would quote it
        logger.error(f"order application stopped: {type(error).__name__}: {reason}")
        return EXIT_WORKER_FAILED
    logger.info("order application stopped")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
