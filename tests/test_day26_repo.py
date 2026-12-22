"""Day 26: the notes, the pictures, the progress records and the Day-26 snapshot hold together."""

import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

DOC = Path("docs/day26_cancellation_refund.md")
SNAPSHOT = Path("Day-26")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MODELS = ["day26_order_cancellation.bpmn", "day26_payment_refund.bpmn"]
KEPT_FOR_CROSS_CHECKS = ["day05_payment_timeout.bpmn", "day14_order_fulfillment.bpmn"]
PICTURES = ["day26_order_cancellation.png", "day26_payment_refund.png"]
TOOLS = ["cancel_order.py", "validate_bpmn.py", "feel_subset.py", "camunda_ops.py", "publish_payment_message.py"]
NS = {"bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL", "zeebe": "http://camunda.org/schema/zeebe/1.0"}


def _collected(path: str) -> int:
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", path],
                         capture_output=True, text=True).stdout
    return int(re.search(r"(\d+) tests? collected", out).group(1))


def test_the_notes_say_what_was_read_checked_and_not_verified():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("docs version 8.10", "2026-12-23", "Nothing was run against a Camunda cluster", "Not verified",
                   "Sources", "my reading", "not the engine", "Mutation check", "made up", "documented, not executed"):
        assert needle in text or needle.lower() in text.lower(), needle
    for page in ("bpmn/compensation-events", "bpmn/compensation-handler", "bpmn/error-events", "bpmn/escalation-events",
                 "bpmn/terminate-events", "bpmn/event-subprocesses", "bpmn/call-activities", "bpmn/bpmn-coverage",
                 "specifications/cancel-process-instance"):
        assert f"https://docs.camunda.io/docs/" in text and page in text, page


def test_the_notes_name_every_process_error_job_type_variable_and_option():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("order-with-cancellation", "payment-refund", "order-cancel-requested", "= orderId", "isForCompensation",
                   "PAYMENT_REJECTED", "ORDER_REJECTED", "ORDER_CANCELLED", "SHIPMENT_FAILED", "REFUND_REJECTED",
                   "LARGE_REFUND", "finance-operations", "refundAmount", "paymentId", "cancelReason", "CUSTOMER_REQUEST",
                   "propagateAllParentVariables", "bindingType", "deployment", "activityRef", "= refundAmount > 500",
                   "tools/cancel_order.py", "--dry-run", "--yes", "/messages/correlation", "CANCEL_PROCESS_INSTANCE",
                   "Walk", "idempotent", "payment in flight", "transaction subprocess"):
        assert needle in text, needle


def test_the_notes_name_every_job_type_and_error_code_of_the_models():
    text = DOC.read_text(encoding="utf-8")
    for name in MODELS:
        root = ET.parse(Path("bpmn") / name).getroot()
        for el in root.iter("{%s}taskDefinition" % NS["zeebe"]):
            assert f"`{el.get('type')}`" in text, el.get("type")
        for el in root.findall("bpmn:error", NS) + root.findall("bpmn:escalation", NS):
            assert (el.get("errorCode") or el.get("escalationCode")) in text
        for el in root.iter("{%s}process" % NS["bpmn"]):
            assert f"`{el.get('id')}`" in text


def test_the_figures_in_the_notes_are_filled_in():
    text = DOC.read_text(encoding="utf-8")
    assert not re.search(r"__[A-Z]+__", text) and "@@" not in text and "{{" not in text and "}}" not in text


def test_the_test_counts_in_the_notes_are_the_real_ones():
    """The notes quote the number of tests of the day; a count that went stale is a small lie."""
    text = DOC.read_text(encoding="utf-8")
    count = _collected("tests/test_day26_cancellation_refund.py")
    assert f"{count} tests in `tests/test_day26_cancellation_refund.py`" in text
    assert f"The same {count} run from inside the `Day-26` folder" in text
    repo = _collected("tests/test_day26_repo.py")
    assert f"{repo} more in `tests/test_day26_repo.py`" in text


@pytest.mark.parametrize("name", PICTURES)
def test_the_pictures_are_png_files_and_the_notes_show_them(name):
    path = Path("docs/diagrams") / name
    assert path.read_bytes()[:8] == PNG_SIGNATURE and path.stat().st_size > 5_000
    assert f"diagrams/{name}" in DOC.read_text(encoding="utf-8")


def test_every_relative_image_link_in_the_notes_exists():
    links = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", DOC.read_text(encoding="utf-8"))
    assert len(links) == 2
    for target in links:
        assert (DOC.parent / target).exists(), target


def test_readme_marks_day_26_done_and_links_the_notes():
    readme = Path("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| 26 |"))
    assert row.endswith("| done |") and "docs/day26_cancellation_refund.md" in row
    before_table = readme.split("## Progress")[0]
    assert "docs/day26_cancellation_refund.md" in before_table  # the how-to paragraph above the table
    assert "tools/cancel_order.py" in before_table and "Nothing was run against a cluster" in before_table


def test_progress_records_day_26_once_and_in_order():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    days = [e["day"] for e in progress["completed"]]
    assert days == sorted(days) and days.count(26) == 1
    entry = next(e for e in progress["completed"] if e["day"] == 26)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and entry["feature"]
    previous = next(e for e in progress["completed"] if e["day"] == 25)
    assert entry["date"] > previous["date"]  # one day per run


@pytest.mark.parametrize("name", MODELS + KEPT_FOR_CROSS_CHECKS)
def test_snapshot_models_are_the_cumulative_models(name):
    assert (SNAPSHOT / name).read_bytes() == Path("bpmn", name).read_bytes()


@pytest.mark.parametrize("name", PICTURES)
def test_snapshot_pictures_are_the_cumulative_pictures(name):
    assert (SNAPSHOT / "diagrams" / name).read_bytes() == Path("docs/diagrams", name).read_bytes()


@pytest.mark.parametrize("name", TOOLS)
def test_snapshot_tools_are_the_cumulative_ones(name):
    assert (SNAPSHOT / name).read_bytes() == Path("tools", name).read_bytes(), name


def test_the_notes_live_once_in_docs_and_the_snapshot_readme_links_to_them():
    """Fewer documents: the snapshot holds a short README that points at docs/, not a second copy of the notes."""
    assert not (SNAPSHOT / DOC.name).exists()
    readme = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    assert f"../docs/{DOC.name}" in readme
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        assert (SNAPSHOT / target).exists(), target


def test_snapshot_tests_are_the_day_26_tests_with_only_the_models_folder_changed():
    root = Path("tests/test_day26_cancellation_refund.py").read_text(encoding="utf-8")
    copy = (SNAPSHOT / "tests/test_cancellation_refund.py").read_text(encoding="utf-8")
    assert copy == root.replace('MODELS = Path("bpmn")\n', 'MODELS = Path(__file__).resolve().parents[1]\n')
    assert copy != root


def test_snapshot_readme_has_the_standard_sections():
    text = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    for heading in ("## What was built", "## How to open or run it", "## What I learned", "## Not verified yet"):
        assert heading in text, heading
    assert "Documented, not executed" in text or "documented, not executed" in text
    for name in MODELS + TOOLS + KEPT_FOR_CROSS_CHECKS:
        assert name in text, name


def test_the_root_tests_do_not_collect_the_snapshot_tests():
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    assert 'testpaths = ["tests"]' in pyproject
    assert not list(Path("tests").rglob("test_cancellation_refund.py"))


def test_no_secrets_or_caches_in_the_snapshot():
    names = {p.name for p in SNAPSHOT.rglob("*")}
    assert not names & {".env", "__pycache__", ".pytest_cache"}


def test_the_default_paths_of_the_validator_include_the_snapshot_folder():
    from validate_bpmn import default_files

    for name in MODELS:
        assert Path("bpmn") / name in default_files()
        assert SNAPSHOT / name in default_files()


def test_the_snapshot_runs_its_own_tests_with_the_snapshot_settings():
    config = (SNAPSHOT / "pytest.ini").read_text(encoding="utf-8")
    assert "pythonpath = ." in config and "testpaths = tests" in config


def test_every_model_in_the_repo_still_passes_the_validator():
    from validate_bpmn import default_files, validate_bpmn

    files = default_files()
    assert len(files) >= 20
    for path in files:
        assert validate_bpmn(path.read_text(encoding="utf-8")) == [], path


def test_the_script_and_the_models_are_documented_together():
    """The notes show the commands of the script, and each of them is a real subcommand of the script."""
    import cancel_order

    text = DOC.read_text(encoding="utf-8")
    parser = cancel_order.build_parser()
    commands = sorted(next(a for a in parser._actions if a.dest == "command").choices)
    assert commands == ["cancel", "refund", "start", "terminate"]
    for command in commands:
        assert f"cancel_order.py {command}" in text, command
