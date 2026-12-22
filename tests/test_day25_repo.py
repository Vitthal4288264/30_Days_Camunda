"""Day 25: the notes, the pictures, the progress records and the Day-25 snapshot hold together."""

import json
import re
from pathlib import Path

import pytest

DOC = Path("docs/day25_credit_eligibility.md")
SNAPSHOT = Path("Day-25")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MODELS = ["day25_credit_eligibility.dmn", "day25_credit_check.bpmn"]
PICTURES = ["day25_credit_eligibility_drd.png", "day25_eligibility_table.png", "day25_credit_check.png"]
TOOLS = ["dmn_subset.py", "validate_dmn.py", "feel_subset.py", "evaluate_decision.py",
         "camunda_ops.py", "credit_applications.json"]


def test_the_notes_say_what_was_read_checked_and_not_verified():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("docs version 8.10", "2026-12-22", "Nothing was run against a Camunda cluster", "Not verified",
                   "Sources", "my reading", "not Camunda's engine", "Mutation check", "made up"):
        assert needle in text or needle.lower() in text.lower(), needle
    for page in ("modeler/dmn/", "dmn/decision-table/", "decision-table-hit-policy", "decision-table-input",
                 "decision-table-output", "decision-table-rule", "decision-literal-expression",
                 "decision-requirements-graph", "dmn-data-types", "bpmn/business-rule-tasks", "feel-unary-tests",
                 "feel-data-types", "feel-built-in-functions-numeric", "feel-built-in-functions-list",
                 "specifications/evaluate-decision", "specifications/create-deployment"):
        assert "https://docs.camunda.io/docs/" in text and page in text, page


def test_the_notes_name_every_model_decision_variable_and_option():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("creditEligibility", "credit-check", "riskBand", "debtToIncome", "eligibility", "reviewFlags",
                   "creditOffer", "creditScore", "annualIncome", "monthlyDebtPayments", "hasRecentDefault",
                   "requestedAmount", "employmentStatus", "UNIQUE", "FIRST", "COLLECT", "RATIO_UNKNOWN",
                   "NO_RULE_APPROVED", "UNKNOWN_EMPLOYMENT", "INCOME_PROOF", "LARGE_REQUEST", "HIGH_AMOUNT",
                   "zeebe:calledDecision", "resultVariable", "bindingType", "deployment", "credit-underwriters",
                   "offer.needsReview", "tools/dmn_subset.py", "tools/validate_dmn.py", "tools/evaluate_decision.py",
                   "tools/credit_applications.json", "--application", "--dry-run", "--vars-file",
                   "/decision-definitions/evaluation", "documented, not executed", "PRIORITY"):
        assert needle in text, needle


def test_the_figures_in_the_notes_are_filled_in():
    text = DOC.read_text(encoding="utf-8")
    assert not re.search(r"__[A-Z]+__", text) and "@@" not in text


def test_the_test_counts_in_the_notes_are_the_real_ones():
    """The notes quote the number of tests of the day; a count that went stale is a small lie."""
    import subprocess
    import sys

    text = DOC.read_text(encoding="utf-8")
    root = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                           "tests/test_day25_credit_eligibility.py"], capture_output=True, text=True).stdout
    count = int(re.search(r"(\d+) tests? collected", root).group(1))
    assert f"{count} tests in `tests/test_day25_credit_eligibility.py`" in text
    assert f"The same {count} run from inside the `Day-25` folder" in text


@pytest.mark.parametrize("name", PICTURES)
def test_the_pictures_are_png_files_and_the_notes_show_them(name):
    path = Path("docs/diagrams") / name
    assert path.read_bytes()[:8] == PNG_SIGNATURE and path.stat().st_size > 5_000
    assert f"diagrams/{name}" in DOC.read_text(encoding="utf-8")


def test_every_relative_image_link_in_the_notes_exists():
    links = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", DOC.read_text(encoding="utf-8"))
    assert len(links) == 3
    for target in links:
        assert (DOC.parent / target).exists(), target


def test_readme_marks_day_25_done_and_links_the_notes():
    readme = Path("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| 25 |"))
    assert row.endswith("| done |") and "docs/day25_credit_eligibility.md" in row
    assert "docs/day25_credit_eligibility.md" in readme.split("## Progress")[0]  # the how-to paragraph above the table
    assert "tools/validate_dmn.py" in readme.split("## Progress")[0]


def test_progress_records_day_25_once_and_in_order():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    days = [e["day"] for e in progress["completed"]]
    assert days == sorted(days) and days.count(25) == 1
    entry = next(e for e in progress["completed"] if e["day"] == 25)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and entry["feature"]
    previous = next(e for e in progress["completed"] if e["day"] == 24)
    assert entry["date"] > previous["date"]  # one day per run


@pytest.mark.parametrize("name", MODELS)
def test_snapshot_models_are_the_cumulative_models(name):
    assert (SNAPSHOT / name).read_bytes() == Path("bpmn", name).read_bytes()


@pytest.mark.parametrize("name", PICTURES)
def test_snapshot_pictures_are_the_cumulative_pictures(name):
    assert (SNAPSHOT / "diagrams" / name).read_bytes() == Path("docs/diagrams", name).read_bytes()


@pytest.mark.parametrize("name", TOOLS)
def test_snapshot_tools_are_the_cumulative_ones(name):
    assert (SNAPSHOT / name).read_bytes() == Path("tools", name).read_bytes(), name


def test_snapshot_validator_still_agrees_with_the_current_one():
    """Day 26 grew validate_bpmn.py (compensation and escalation rules), so the day 25 copy is no longer byte-identical
    to tools/. A snapshot is the work as of its day: the old copy must still load and agree with the current one on
    the models of that day."""
    from snapshot_helpers import load_module
    from validate_bpmn import validate_bpmn as current

    old = load_module(SNAPSHOT / "validate_bpmn.py", "old_validate_bpmn_day25")
    for name in MODELS:
        if name.endswith(".bpmn"):
            source = Path("bpmn", name).read_text(encoding="utf-8")
            assert old.validate_bpmn(source) == current(source) == [], name
    assert (SNAPSHOT / "validate_bpmn.py").exists()


def test_the_notes_live_once_in_docs_and_the_snapshot_readme_links_to_them():
    """Fewer documents: the snapshot holds a short README that points at docs/, not a second copy of the notes."""
    assert not (SNAPSHOT / DOC.name).exists()
    readme = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    assert f"../docs/{DOC.name}" in readme
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        assert (SNAPSHOT / target).exists(), target


def test_snapshot_tests_are_the_day_25_tests_with_only_the_folders_changed():
    root = Path("tests/test_day25_credit_eligibility.py").read_text(encoding="utf-8")
    copy = (SNAPSHOT / "tests/test_credit_eligibility.py").read_text(encoding="utf-8")
    assert copy == root.replace('MODELS = Path("bpmn")\nTOOLS = Path("tools")\n',
                                'MODELS = Path(__file__).resolve().parents[1]\nTOOLS = MODELS\n')
    assert copy != root


def test_snapshot_readme_has_the_standard_sections():
    text = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    for heading in ("## What was built", "## How to open or run it", "## What I learned", "## Not verified yet"):
        assert heading in text, heading
    assert "Documented, not executed" in text or "documented, not executed" in text
    for name in MODELS + TOOLS + ["validate_bpmn.py"]:
        assert name in text, name


def test_the_root_tests_do_not_collect_the_snapshot_tests():
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    assert 'testpaths = ["tests"]' in pyproject
    assert not list(Path("tests").rglob("test_credit_eligibility.py"))


def test_no_secrets_or_caches_in_the_snapshot():
    names = {p.name for p in SNAPSHOT.rglob("*")}
    assert not names & {".env", "__pycache__", ".pytest_cache"}


def test_the_default_paths_of_both_validators_include_the_snapshot_folders():
    from validate_bpmn import default_files as bpmn_files
    from validate_dmn import default_files as dmn_files

    assert Path("bpmn/day25_credit_eligibility.dmn") in dmn_files()
    assert SNAPSHOT / "day25_credit_eligibility.dmn" in dmn_files()
    assert SNAPSHOT / "day25_credit_check.bpmn" in bpmn_files()


def test_every_decision_model_in_the_repo_passes_the_dmn_validator():
    from validate_dmn import default_files, validate_dmn

    files = default_files()
    assert len(files) >= 2
    for path in files:
        assert validate_dmn(path.read_text(encoding="utf-8")) == [], path


def test_the_sample_applications_are_documented_in_the_notes():
    samples = json.loads(Path("tools/credit_applications.json").read_text(encoding="utf-8"))["applications"]
    text = DOC.read_text(encoding="utf-8")
    assert len(samples) == 11 and "11 named applications" in text
    for sample in samples:
        assert f"`{sample['name']}`" in text, sample["name"]
