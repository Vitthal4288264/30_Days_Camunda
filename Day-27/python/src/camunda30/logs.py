"""Logging for the order application: one line per event, as text or JSON, with the job it belongs to.

The Camunda Python SDK logs through loguru unless it is given another logger, and binds the worker name, job type and
job key to a job's logger. So configuring loguru here covers the SDK's lines and the application's.

* only the message and the type of an exception are written, never loguru's formatted traceback: its default output
  prints the values of variables next to a traceback, which is where an order or a token would leak;
* a message is kept on one line, so that text from outside cannot look like a second log entry.
"""

from __future__ import annotations

import asyncio
import json
import sys
import traceback
from collections.abc import Awaitable, Callable, Mapping
from datetime import timezone
from pathlib import Path
from typing import Any, TextIO

from camunda_orchestration_sdk import ConnectedJobContext, JobError, JobFailure
from loguru import logger

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
FORMATS = ("text", "json")
# The extra fields worth showing, in this order; anything else follows.
_FIRST = ("worker", "job_type", "job_key", "process_instance_key", "outcome", "duration_ms")
_HIDDEN = frozenset({"sdk"})

Handler = Callable[[ConnectedJobContext], Awaitable[dict[str, object]]]


def _fields(record: Mapping[str, Any]) -> dict[str, Any]:
    extra = record["extra"]
    names = [n for n in _FIRST if n in extra] + sorted(n for n in extra if n not in _FIRST and n not in _HIDDEN)
    fields: dict[str, Any] = {
        "time": record["time"].astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "level": record["level"].name,
        "message": record["message"],
    }
    fields.update((name, extra[name]) for name in names if name not in fields)
    if record["exception"] is not None and record["exception"].type is not None:
        fields["exception"] = record["exception"].type.__name__  # the type only: the text can quote data
    return fields


def json_line(record: Mapping[str, Any]) -> str:
    return json.dumps(_fields(record), default=str)


def text_line(record: Mapping[str, Any]) -> str:
    fields = _fields(record)
    head = f"{fields.pop('time')} {fields.pop('level'):<7} {fields.pop('message')}"
    tail = " ".join(f"{name}={value}" for name, value in fields.items())
    line = f"{head} [{tail}]" if tail else head
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in line)


def configure_logging(level: str, log_format: str, stream: TextIO | None = None) -> None:
    """Replace loguru's outputs with one. Changes the process-wide logger, so only a program's start should call it."""
    target = sys.stderr if stream is None else stream
    render = json_line if log_format == "json" else text_line

    def write(message: Any) -> None:
        target.write(render(message.record) + "\n")
        target.flush()

    logger.remove()
    # The formatted text is not used, so loguru need not collect variable values for it.
    logger.add(write, level=level, format="{message}", diagnose=False, backtrace=False)


def job_logging(job_type: str, handler: Handler) -> Handler:
    """Wraps a handler: every line logged while it runs carries the job's keys, and one line at the end says what became
    of the job and how long the handler took. Never the variables. The handler's decision passes through unchanged.

    "done" means the handler returned; the SDK sends the completion after that, and logs if it cannot.
    """

    async def handle(job: ConnectedJobContext) -> dict[str, object]:
        loop = asyncio.get_running_loop()
        started = loop.time()

        def finished(level: str, outcome: str, **more: object) -> None:
            duration_ms = round((loop.time() - started) * 1000)
            logger.bind(outcome=outcome, duration_ms=duration_ms, **more).log(level, f"job {outcome}")

        keys = {"job_type": job_type, "job_key": str(job.job_key), "process_instance_key": str(job.process_instance_key)}
        with logger.contextualize(**keys):
            try:
                result = await handler(job)
            except JobError as error:
                finished("WARNING", "bpmn_error", error_code=error.error_code)
                raise
            except JobFailure as failure:
                left = failure.retries if failure.retries is not None else max(job.retries - 1, 0)
                finished("WARNING", "failed", retries_left=left)
                raise
            except asyncio.CancelledError:
                finished("WARNING", "cancelled")
                raise
            except Exception as error:  # the SDK fails the job with the exception's text
                frame = traceback.extract_tb(error.__traceback__)[-1]
                where = f"{Path(frame.filename).name}:{frame.lineno}"
                finished("ERROR", "exception", error_type=type(error).__name__, at=where)
                raise
            finished("INFO", "done")
            return result

    return handle
