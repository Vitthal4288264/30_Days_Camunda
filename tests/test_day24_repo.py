"""Day 24: the notes, the diagram, the progress records and the Day-24 snapshot hold together."""

import json
import re
from pathlib import Path

import pytest

DOC = Path("docs/day24_payment_confirmation.md")
SNAPSHOT = Path("Day-24")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MODELS = ["day24_payment_confirmation.bpmn", "day05_payment_timeout.bpmn"]
PICTURE = "day24_payment_confirmation.png"


def test_the_notes_say_what_was_read_checked_and_not_verified():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("docs version 8.10", "2026-12-21", "Nothing was run against a Camunda cluster", "Not verified",
                   "Sources", "my reading", "not the engine"):
        assert needle in text, needle
    for page in ("concepts/messages", "bpmn/message-events", "bpmn/event-based-gateways", "specifications/publish-message",
                 "specifications/correlate-message", "concepts/variables"):
        assert "https://docs.camunda.io/docs/" in text and page in text, page


def test_the_notes_name_every_model_message_variable_and_option():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("payment-confirmation", "payment-confirmed", "payment-failed", "= paymentId", "request-payment",
                   "cancel-order", "mark-order-paid", "publish-order-paid", "flag-payment-mismatch", "PT30M",
                   "PAYMENT_FAILED", "PAYMENT_TIMEOUT", "providerReference", "paidAmount", "paidCurrency",
                   "failureReason", "cancelReason", "messageId", "timeToLive", "--correlate", "--dry-run", "--ttl-ms",
                   "--message-id", "tools/publish_payment_message.py", "/messages/publication", "/messages/correlation",
                   "documented, not executed", "= paidAmount = amount and paidCurrency = currency"):
        assert needle in text, needle


def test_the_figures_in_the_notes_are_filled_in():
    assert "@@" not in DOC.read_text(encoding="utf-8")


def test_the_picture_is_a_png_file_and_the_notes_show_it():
    path = Path("docs/diagrams") / PICTURE
    assert path.read_bytes()[:8] == PNG_SIGNATURE and path.stat().st_size > 5_000
    assert f"diagrams/{PICTURE}" in DOC.read_text(encoding="utf-8")


def test_every_relative_image_link_in_the_notes_exists():
    for target in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", DOC.read_text(encoding="utf-8")):
        assert (DOC.parent / target).exists(), target


def test_readme_marks_day_24_done_and_links_the_notes():
    readme = Path("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| 24 |"))
    assert row.endswith("| done |") and "docs/day24_payment_confirmation.md" in row
    assert "docs/day24_payment_confirmation.md" in readme.split("## Progress")[0]  # the how-to paragraph above the table


def test_progress_records_day_24_once_and_in_order():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    days = [e["day"] for e in progress["completed"]]
    assert days == sorted(days) and days.count(24) == 1
    entry = next(e for e in progress["completed"] if e["day"] == 24)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and entry["feature"]
    previous = next(e for e in progress["completed"] if e["day"] == 23)
    assert entry["date"] > previous["date"]  # one day per run


@pytest.mark.parametrize("name", MODELS)
def test_snapshot_models_are_the_cumulative_models(name):
    assert (SNAPSHOT / name).read_bytes() == Path("bpmn", name).read_bytes()


def test_snapshot_picture_is_the_cumulative_picture():
    assert (SNAPSHOT / "diagrams" / PICTURE).read_bytes() == Path("docs/diagrams", PICTURE).read_bytes()


def test_the_notes_live_once_in_docs_and_the_snapshot_readme_links_to_them():
    """Fewer documents: the snapshot holds a short README that points at docs/, not a second copy of the notes."""
    assert not (SNAPSHOT / DOC.name).exists()
    readme = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    assert f"../docs/{DOC.name}" in readme
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        assert (SNAPSHOT / target).exists(), target


def test_snapshot_tools_are_the_cumulative_ones():
    for name in ("camunda_ops.py", "publish_payment_message.py"):
        assert (SNAPSHOT / name).read_bytes() == Path("tools", name).read_bytes(), name


def test_snapshot_stand_in_and_validator_still_agree_with_the_current_ones():
    """Day 25 grew feel_subset.py (floor, min, max) and validate_bpmn.py (business rule tasks), so the day 24 copies
    are no longer byte-identical to tools/. A snapshot is the work as of its day: the old copies must still load and
    agree with the current ones on what that day used them for."""
    from snapshot_helpers import assert_old_stand_in_still_agrees, load_module
    from validate_bpmn import validate_bpmn as current

    assert_old_stand_in_still_agrees(SNAPSHOT)
    old = load_module(SNAPSHOT / "validate_bpmn.py", "old_validate_bpmn_day24")
    for name in MODELS:
        source = Path("bpmn", name).read_text(encoding="utf-8")
        assert old.validate_bpmn(source) == current(source) == [], name


def test_snapshot_tests_are_the_day_24_tests_with_only_the_model_folder_changed():
    root = Path("tests/test_day24_payment_confirmation.py").read_text(encoding="utf-8")
    copy = (SNAPSHOT / "tests/test_payment_confirmation.py").read_text(encoding="utf-8")
    assert copy == root.replace('MODELS = Path("bpmn")', "MODELS = Path(__file__).resolve().parents[1]")
    assert copy != root


def test_snapshot_readme_has_the_standard_sections():
    text = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    for heading in ("## What was built", "## How to open or run it", "## What I learned", "## Not verified yet"):
        assert heading in text, heading
    assert "Documented, not executed" in text or "documented, not executed" in text


def test_the_root_tests_do_not_collect_the_snapshot_tests():
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    assert 'testpaths = ["tests"]' in pyproject
    assert not list(Path("tests").rglob("test_payment_confirmation.py"))


def test_no_secrets_or_caches_in_the_snapshot():
    names = {p.name for p in SNAPSHOT.rglob("*")}
    assert not names & {".env", "__pycache__", ".pytest_cache"}


def test_the_script_reads_its_settings_from_the_environment_and_holds_no_secret():
    source = Path("tools/publish_payment_message.py").read_text(encoding="utf-8")
    assert "from camunda_ops import" in source  # the same settings as the day 7 client
    assert not re.search(r"(?i)(password|token|secret)\s*=\s*[\"'][^\"']+[\"']", source)
