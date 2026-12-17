"""Log output of the order application (day 20): one line per event, with the job's keys and without its data."""

import asyncio
import io
import json
from types import SimpleNamespace

import pytest
from camunda_orchestration_sdk import JobError, JobFailure
from loguru import logger

from camunda30.logs import configure_logging, job_logging

pytestmark = pytest.mark.usefixtures("restore_logging")


def capture(log_format="json", level="DEBUG") -> io.StringIO:
    stream = io.StringIO()
    configure_logging(level, log_format, stream)
    return stream


def entries(stream) -> list:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_a_json_line_has_time_level_message_and_what_was_bound():
    stream = capture()
    logger.bind(sdk="camunda_orchestration_sdk", worker="w", job_key="7").warning("something happened")
    (entry,) = entries(stream)
    assert entry["level"] == "WARNING" and entry["message"] == "something happened"
    assert (entry["worker"], entry["job_key"]) == ("w", "7") and "sdk" not in entry
    assert entry["time"].endswith("Z") and "T" in entry["time"]


@pytest.mark.parametrize("log_format", ["json", "text"])
def test_text_from_outside_cannot_start_a_second_line(log_format):
    stream = capture(log_format)
    logger.info("refused: bad\n2026-01-01T00:00:00Z ERROR forged\r\x1b[31m")
    assert len(stream.getvalue().splitlines()) == 1 and "\x1b" not in stream.getvalue()


def test_a_text_line_ends_with_the_fields():
    stream = capture("text")
    logger.bind(job_type="t", job_key="7").info("job done")
    assert stream.getvalue().rstrip().endswith("INFO    job done [job_type=t job_key=7]")


def test_a_traceback_and_the_values_in_it_stay_out():
    stream = capture()
    try:
        secret = "SECRET-4111"
        raise ValueError(f"card {secret}")
    except ValueError:
        logger.exception("it failed")
    (entry,) = entries(stream)
    assert entry["exception"] == "ValueError" and "SECRET" not in stream.getvalue()


def test_the_level_filters():
    stream = capture(level="WARNING")
    logger.info("quiet")
    logger.warning("loud")
    assert [e["message"] for e in entries(stream)] == ["loud"]


def make_job(retries=3):
    return SimpleNamespace(job_key="7", process_instance_key="1007", retries=retries)


def run_logged(handler, job=None):
    return asyncio.run(job_logging("process-payment", handler)(job or make_job()))


def test_a_finished_job_is_one_line_with_keys_outcome_and_duration():
    stream = capture()

    async def handler(job):
        logger.info("inside")
        await asyncio.sleep(0.02)
        return {"paymentStatus": "APPROVED"}

    assert run_logged(handler) == {"paymentStatus": "APPROVED"}
    inside, done = entries(stream)
    for entry in (inside, done):
        assert (entry["job_type"], entry["job_key"], entry["process_instance_key"]) == ("process-payment", "7", "1007")
    assert (done["message"], done["outcome"], done["level"]) == ("job done", "done", "INFO")
    assert done["duration_ms"] >= 10 and "APPROVED" not in stream.getvalue()


@pytest.mark.parametrize(
    ("raised", "outcome", "level", "field", "value"),
    [
        (JobFailure("SECRET message", retries=1), "failed", "WARNING", "retries_left", 1),
        (JobFailure("SECRET message"), "failed", "WARNING", "retries_left", 2),
        (JobError("PAYMENT_REJECTED", "SECRET message"), "bpmn_error", "WARNING", "error_code", "PAYMENT_REJECTED"),
        (RuntimeError("SECRET message"), "exception", "ERROR", "error_type", "RuntimeError"),
    ],
    ids=["failure", "failure-sdk-counts", "bpmn-error", "exception"],
)
def test_every_other_ending_is_logged_and_passed_on_unchanged(raised, outcome, level, field, value):
    stream = capture()

    async def handler(job):
        raise raised

    with pytest.raises(type(raised)) as caught:
        run_logged(handler)
    assert caught.value is raised
    (entry,) = entries(stream)
    assert (entry["outcome"], entry["level"], entry[field]) == (outcome, level, value)
    assert outcome != "exception" or entry["at"].startswith("test_logs.py:")
    assert "SECRET" not in stream.getvalue()


def test_a_cancelled_job_is_logged_and_stays_cancelled():
    stream = capture()

    async def handler(job):
        await asyncio.sleep(10)

    async def scenario():
        task = asyncio.create_task(job_logging("process-payment", handler)(make_job()))
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert [e["outcome"] for e in entries(stream)] == ["cancelled"]


def test_jobs_that_run_at_the_same_time_keep_their_own_keys():
    stream = capture()

    async def handler(job):
        await asyncio.sleep(0.01)
        logger.info(f"working on {job.job_key}")
        return {}

    async def scenario():
        jobs = [SimpleNamespace(job_key=str(n), process_instance_key=str(n + 1000), retries=3) for n in range(5)]
        await asyncio.gather(*(job_logging("t", handler)(job) for job in jobs))

    asyncio.run(scenario())
    working = [e for e in entries(stream) if e["message"].startswith("working on ")]
    assert len(working) == 5 and all(e["message"] == f"working on {e['job_key']}" for e in working)
