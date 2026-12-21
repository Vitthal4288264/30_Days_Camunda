"""Day 23: the notes, the diagrams, the progress records and the Day-23 snapshot hold together."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

DOC = Path("docs/day23_multi_instance_batch.md")
SNAPSHOT = Path("Day-23")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MODELS = ["day23_batch_customer_verification.bpmn", "day23_batch_verification_fail_fast.bpmn", "day09_customer_validation.bpmn"]
PICTURES = ["day23_batch_customer_verification.png", "day23_batch_verification_fail_fast.png"]


def test_the_notes_say_what_was_read_checked_and_not_verified():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("docs version 8.10", "2026-12-20", "Nothing was run against a Camunda cluster", "Not verified",
                   "Sources", "my reading", "not the engine"):
        assert needle in text, needle
    for page in ("bpmn/multi-instance", "concepts/variables", "create-process-instance", "feel-data-types",
                 "feel-list-expressions", "feel-built-in-functions-list"):
        assert f"https://docs.camunda.io/docs/" in text and page in text, page


def test_the_notes_name_every_model_variable_and_setting():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("batch-customer-verification", "batch-verification-fail-fast", "validate-customer", "inputCollection",
                   "inputElement", "outputCollection", "outputElement", "completionCondition", "loopCounter",
                   "numberOfInstances", "requests", "results", "verdict", "customerValid", "customerValidationErrors",
                   "= count(results[item.valid != true]) = 0", "= verdict.valid != true", "--max-bytes", "4 MB",
                   "tools/generate_verification_batch.py", "documented, not executed"):
        assert needle in text, needle


def test_the_figures_in_the_notes_are_filled_in():
    assert "@@" not in DOC.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", PICTURES)
def test_pictures_are_png_files_and_the_notes_show_them(name):
    path = Path("docs/diagrams") / name
    assert path.read_bytes()[:8] == PNG_SIGNATURE and path.stat().st_size > 5_000
    assert f"diagrams/{name}" in DOC.read_text(encoding="utf-8")


def test_every_relative_image_link_in_the_notes_exists():
    for target in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", DOC.read_text(encoding="utf-8")):
        assert (DOC.parent / target).exists(), target


def test_readme_marks_day_23_done_and_links_the_notes():
    readme = Path("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| 23 |"))
    assert row.endswith("| done |") and "docs/day23_multi_instance_batch.md" in row
    assert "docs/day23_multi_instance_batch.md" in readme.split("## Progress")[0]  # the how-to paragraph above the table


def test_progress_records_day_23_once_and_in_order():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    days = [e["day"] for e in progress["completed"]]
    assert days == sorted(days) and days.count(23) == 1
    entry = next(e for e in progress["completed"] if e["day"] == 23)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and entry["feature"]
    previous = next(e for e in progress["completed"] if e["day"] == 22)
    assert entry["date"] > previous["date"]  # one day per run


@pytest.mark.parametrize("name", MODELS)
def test_snapshot_models_are_the_cumulative_models(name):
    assert (SNAPSHOT / name).read_bytes() == Path("bpmn", name).read_bytes()


@pytest.mark.parametrize("name", PICTURES)
def test_snapshot_pictures_are_the_cumulative_pictures(name):
    assert (SNAPSHOT / "diagrams" / name).read_bytes() == Path("docs/diagrams", name).read_bytes()


def test_the_notes_live_once_in_docs_and_the_snapshot_readme_links_to_them():
    """Fewer documents: the snapshot holds a short README that points at docs/, not a second copy of the notes."""
    assert not (SNAPSHOT / DOC.name).exists()
    readme = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    assert f"../docs/{DOC.name}" in readme
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        assert (SNAPSHOT / target).exists(), target


def test_snapshot_tools_are_the_cumulative_ones():
    assert (SNAPSHOT / "generate_verification_batch.py").read_bytes() == Path("tools/generate_verification_batch.py").read_bytes()
    assert (SNAPSHOT / "customer_validation.py").read_bytes() == Path("python/src/camunda30/customer_validation.py").read_bytes()


def test_snapshot_stand_in_is_the_day_23_one_and_still_agrees_with_the_current_one():
    """Day 25 added floor, min and max to the stand-in, so the day 23 copy is no longer byte-identical to tools/."""
    from snapshot_helpers import assert_old_stand_in_still_agrees

    assert_old_stand_in_still_agrees(SNAPSHOT)


def test_snapshot_validator_keeps_its_day_23_rules_and_still_agrees_on_the_day_23_models():
    """Day 24 added message rules to the validator, so the day 23 copy is no longer byte-identical to tools/. A
    snapshot is the work as of its day: the old copy must still load and agree with the current one on these models."""
    from snapshot_helpers import load_module
    from validate_bpmn import validate_bpmn as current

    old = load_module(SNAPSHOT / "validate_bpmn.py", "old_validate_bpmn_day23")
    for name in MODELS:
        source = Path("bpmn", name).read_text(encoding="utf-8")
        assert old.validate_bpmn(source) == current(source) == [], name


def test_the_sample_batch_is_what_the_generator_writes_with_its_defaults(tmp_path):
    batch, expected = tmp_path / "batch.json", tmp_path / "expected.json"
    subprocess.run([sys.executable, "-I", "tools/generate_verification_batch.py", "--output", str(batch),
                    "--expected", str(expected)], check=True, capture_output=True)
    assert (SNAPSHOT / "sample_batch_100.json").read_bytes() == batch.read_bytes()
    assert (SNAPSHOT / "sample_expected_100.json").read_bytes() == expected.read_bytes()


def test_snapshot_tests_are_the_day_23_tests_with_only_two_paths_changed():
    root = Path("tests/test_day23_batch_verification.py").read_text(encoding="utf-8")
    copy = (SNAPSHOT / "tests/test_batch_verification.py").read_text(encoding="utf-8")
    expected = root.replace('MODELS = Path("bpmn")', "MODELS = Path(__file__).resolve().parents[1]").replace(
        'RULES = Path("python/src/camunda30/customer_validation.py")',
        'RULES = Path(__file__).resolve().parents[1] / "customer_validation.py"',
    )
    assert copy == expected and copy != root


def test_snapshot_readme_has_the_standard_sections():
    text = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    for heading in ("## What was built", "## How to open or run it", "## What I learned", "## Not verified yet"):
        assert heading in text, heading
    assert "Documented, not executed" in text or "documented, not executed" in text


def test_the_root_tests_do_not_collect_the_snapshot_tests():
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    assert 'testpaths = ["tests"]' in pyproject
    assert not list(Path("tests").rglob("test_batch_verification.py"))


def test_no_secrets_or_caches_in_the_snapshot():
    names = {p.name for p in SNAPSHOT.rglob("*")}
    assert not names & {".env", "__pycache__", ".pytest_cache"}
