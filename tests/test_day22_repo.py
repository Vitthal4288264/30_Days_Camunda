"""Day 22: the notes, the diagrams, the progress records and the Day-22 snapshot hold together."""

import json
import re
from pathlib import Path

import pytest

DOC = Path("docs/day22_onboarding_subprocesses.md")
SNAPSHOT = Path("Day-22")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MODELS = ["day22_customer_onboarding.bpmn", "day22_identity_verification.bpmn", "day09_customer_validation.bpmn"]
PICTURES = ["day22_customer_onboarding.png", "day22_identity_verification.png"]


def test_the_notes_say_what_was_read_checked_and_not_verified():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("version 8.10", "2026-12-19", "Nothing was run against a Camunda cluster", "Not verified", "Sources", "my reading"):
        assert needle in text, needle
    for page in ("call-activities", "embedded-subprocesses", "event-subprocesses", "error-events", "escalation-events",
                 "message-events", "timer-events", "concepts/variables"):
        assert f"https://docs.camunda.io/docs/components/" in text and page in text, page


def test_the_notes_name_every_model_and_job_type():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("customer-onboarding", "identity-verification", "customer-validation", "IDENTITY_REJECTED",
                   "ACCOUNT_ALREADY_EXISTS", "check-identity-documents", "create-account", "send-welcome-message",
                   "link-existing-account", "cancel-onboarding", "update-contact-details", "escalate-onboarding",
                   "onboarding-withdrawn", "contact-details-updated", "PT72H"):
        assert needle in text, needle


@pytest.mark.parametrize("name", PICTURES)
def test_pictures_are_png_files_and_the_notes_show_them(name):
    path = Path("docs/diagrams") / name
    assert path.read_bytes()[:8] == PNG_SIGNATURE and path.stat().st_size > 5_000
    assert f"diagrams/{name}" in DOC.read_text(encoding="utf-8")


def test_every_relative_image_link_in_the_notes_exists():
    for target in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", DOC.read_text(encoding="utf-8")):
        assert (DOC.parent / target).exists(), target


def test_readme_marks_day_22_done_and_links_the_notes():
    readme = Path("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| 22 |"))
    assert row.endswith("| done |") and "docs/day22_onboarding_subprocesses.md" in row


def test_progress_records_day_22_once_and_in_order():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    days = [e["day"] for e in progress["completed"]]
    assert days == sorted(days) and days.count(22) == 1
    entry = next(e for e in progress["completed"] if e["day"] == 22)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and entry["feature"]
    previous = next(e for e in progress["completed"] if e["day"] == 21)
    assert entry["date"] > previous["date"]  # one day per run


@pytest.mark.parametrize("name", MODELS)
def test_snapshot_models_are_the_cumulative_models(name):
    assert (SNAPSHOT / name).read_bytes() == Path("bpmn", name).read_bytes()


@pytest.mark.parametrize("name", PICTURES)
def test_snapshot_pictures_are_the_cumulative_pictures(name):
    assert (SNAPSHOT / "diagrams" / name).read_bytes() == Path("docs/diagrams", name).read_bytes()


def test_snapshot_notes_are_the_cumulative_ones():
    assert (SNAPSHOT / DOC.name).read_bytes() == DOC.read_bytes()


def test_snapshot_keeps_its_own_tools_and_they_still_agree_on_the_day_22_models():
    """Day 23 grew the validator (multi-instance rules) and the FEEL stand-in (lists, contexts, filters, count), so
    the day 22 copies are no longer byte-identical to tools/. A snapshot is the work as of its day: the old copies
    must still load, agree on the day 22 models, and answer the old FEEL slice the same way."""
    from snapshot_helpers import assert_old_stand_in_still_agrees, load_module
    from validate_bpmn import validate_bpmn as current

    old = load_module(SNAPSHOT / "validate_bpmn.py", "old_validate_bpmn_day22")
    for name in MODELS:
        source = Path("bpmn", name).read_text(encoding="utf-8")
        assert old.validate_bpmn(source) == current(source) == [], name
    assert_old_stand_in_still_agrees(SNAPSHOT)


def test_snapshot_tests_are_the_day_22_tests_with_only_the_model_folder_changed():
    root = Path("tests/test_day22_onboarding.py").read_text(encoding="utf-8")
    copy = (SNAPSHOT / "tests/test_onboarding_models.py").read_text(encoding="utf-8")
    assert copy == root.replace('MODELS = Path("bpmn")', "MODELS = Path(__file__).resolve().parents[1]")
    assert copy != root


def test_snapshot_readme_has_the_standard_sections():
    text = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    for heading in ("## What was built", "## How to open or run it", "## What I learned", "## Not verified yet"):
        assert heading in text, heading
    assert "Documented, not executed" in text or "documented, not executed" in text


def test_no_secrets_or_caches_in_the_snapshot():
    names = {p.name for p in SNAPSHOT.rglob("*")}
    assert not names & {".env", "__pycache__", ".pytest_cache"}
