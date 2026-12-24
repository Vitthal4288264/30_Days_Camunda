"""Day 28: the notes, the progress records, the CI file and the Day-28 snapshot hold together."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

DOC = Path("docs/day28_monitoring.md")
RUNBOOK = Path("docs/day28_operations_runbook.md")
SNAPSHOT = Path("Day-28")
MONITORING = Path("monitoring")
NOT_COPIED = {"__pycache__", ".pytest_cache", ".venv", ".env", ".idea"}


def _collected(path: str) -> int:
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", path],
                         capture_output=True, text=True).stdout
    return int(re.search(r"(\d+) tests? collected", out).group(1))


def _files(root: Path) -> dict[str, Path]:
    return {str(p.relative_to(root)): p for p in sorted(root.rglob("*"))
            if p.is_file() and not (set(p.relative_to(root).parts) & NOT_COPIED) and p.suffix not in (".pyc",)}


def test_the_notes_say_what_was_read_checked_and_not_verified():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("docs version 8.10", "2026-12-25", "Nothing was run against a Camunda cluster", "Not verified",
                   "Sources", "my reading", "Mutation check", "documented, not executed", "No expression was evaluated",
                   "promtool", "was not imported into Grafana", "were read through Firecrawl", "thresholds are mine"):
        assert needle in text or needle.lower() in text.lower(), needle
    for page in ("operational-guides/monitoring/metrics", "concepts/monitoring", "configure-flow-control",
                 "monitoring/log-levels", "configuration/logging", "operate/operate-introduction",
                 "optimize/what-is-optimize", "specifications/search-incidents"):
        assert f"https://docs.camunda.io/docs/" in text and page in text, page


def test_the_notes_name_every_alert_metric_and_setting():
    import validate_monitoring as vm

    text = DOC.read_text(encoding="utf-8")
    alerts = {r["alert"] for g in yaml.safe_load(Path("monitoring/prometheus/alerts.yml").read_text(encoding="utf-8"))["groups"]
              for r in g["rules"]}
    assert len(alerts) == 8
    for name in alerts:
        assert f"`{name}`" in text, name
    used = set()
    for path in (MONITORING / "prometheus" / "alerts.yml", MONITORING / "grafana" / "dashboards" / "camunda-order-operations.json"):
        used |= {n for n in vm.KNOWN if n in path.read_text(encoding="utf-8")}
    for metric in used - {"zeebe_stream_processor_latency_bucket", "zeebe_stream_processor_latency_seconds_bucket"}:
        assert f"`{metric}" in text, metric
    for needle in ("management.endpoint.prometheus.access", "management.prometheus.metrics.export.enabled", ":9600/actuator/prometheus",
                   "/actuator/health/liveness", "/actuator/health/readiness", "actuator/flowControl", "CAMUNDA_LOG_LEVEL",
                   "ZEEBE_LOG_LEVEL", "CAMUNDA_LOG_FILE_APPENDER_ENABLED", "Stackdriver", "camunda.client.worker.poll.in.flight",
                   "READ_PROCESS_INSTANCE", "RESOURCE_EXHAUSTED", "`unless`", "GRAFANA_ADMIN_PASSWORD", "PROMETHEUS_IMAGE",
                   "timed out", "tools/validate_monitoring.py", "--require-promql", "docker compose -f monitoring/compose.yaml config"):
        assert needle in text, needle


def test_the_figures_in_the_notes_are_filled_in():
    text = DOC.read_text(encoding="utf-8")
    assert not re.search(r"@@[A-Z]+@@", text) and not re.search(r"__[A-Z]+__", text) and "{{" not in text


def test_the_numbers_in_the_notes_are_the_real_ones():
    import validate_monitoring as vm

    text = DOC.read_text(encoding="utf-8")
    board = json.loads((MONITORING / "grafana/dashboards/camunda-order-operations.json").read_text(encoding="utf-8"))
    queries = sum(len(p["targets"]) for p in board["panels"])
    problems, counts = vm.validate(MONITORING, RUNBOOK)
    assert problems == [] and queries == 21
    assert counts == {"alerts": 8, "dashboard expressions": queries}
    assert f"{len(board['panels'])} panels, {queries} queries" in text
    assert f"ok, {counts['alerts']} alerts, {counts['dashboard expressions']} dashboard expressions" in text
    count = _collected("tests/test_day28_monitoring.py")
    repo = _collected("tests/test_day28_repo.py")
    assert f"{count} tests in `tests/test_day28_monitoring.py`" in text
    assert f"the same {count} run from inside the `Day-28` folder" in text
    assert f"{repo} more in `tests/test_day28_repo.py`" in text
    assert f"{count} tests" in (SNAPSHOT / "README.md").read_text(encoding="utf-8")


def test_readme_marks_day_28_done_and_links_the_notes():
    readme = Path("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| 28 |"))
    assert row.endswith("| done |") and "docs/day28_monitoring.md" in row and "docs/day28_operations_runbook.md" in row
    before_table = readme.split("## Progress")[0]
    assert "docs/day28_monitoring.md" in before_table and "docs/day28_operations_runbook.md" in before_table
    assert "tools/validate_monitoring.py" in before_table and "Nothing was run against a cluster" in before_table
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        if not target.startswith("http"):
            assert Path(target).exists(), target


def test_progress_records_day_28_once_and_in_order():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    days = [e["day"] for e in progress["completed"]]
    assert days == sorted(days) and days.count(28) == 1
    entry = next(e for e in progress["completed"] if e["day"] == 28)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and entry["feature"]
    previous = next(e for e in progress["completed"] if e["day"] == 27)
    assert entry["date"] > previous["date"]  # one day per run


def test_the_snapshot_monitoring_folder_is_the_cumulative_one_file_for_file():
    root, copy = _files(MONITORING), _files(SNAPSHOT / "monitoring")
    assert sorted(root) == sorted(copy), set(root) ^ set(copy)
    for name, path in root.items():
        assert copy[name].read_bytes() == path.read_bytes(), name


@pytest.mark.parametrize(("copy", "original"), [
    ("validate_monitoring.py", "tools/validate_monitoring.py"),
    ("day28_operations_runbook.md", "docs/day28_operations_runbook.md"),
    ("day14_order_fulfillment.bpmn", "bpmn/day14_order_fulfillment.bpmn"),
    ("tests/test_day28_monitoring.py", "tests/test_day28_monitoring.py"),
])
def test_the_snapshot_files_are_the_cumulative_ones(copy, original):
    assert (SNAPSHOT / copy).read_bytes() == Path(original).read_bytes(), copy


def test_the_notes_live_once_in_docs_and_the_snapshot_readme_links_to_them():
    assert not (SNAPSHOT / DOC.name).exists()
    readme = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    assert f"../docs/{DOC.name}" in readme
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        assert (SNAPSHOT / target).exists(), target


def test_the_snapshot_holds_only_what_the_day_made():
    names = {str(p.relative_to(SNAPSHOT)) for p in SNAPSHOT.rglob("*") if p.is_file()}
    assert not [n for n in names if n.startswith(("java/", "python/"))]
    assert {"README.md", "pytest.ini", "validate_monitoring.py", "day28_operations_runbook.md", "day14_order_fulfillment.bpmn",
            "tests/test_day28_monitoring.py"} <= names


def test_snapshot_readme_has_the_standard_sections():
    text = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    for heading in ("## What was built", "## How to open or run it", "## What I learned", "## Not verified yet"):
        assert heading in text, heading
    assert "Nothing here was run against a live Camunda cluster" in text and "Not run" in text
    for name in ("validate_monitoring.py", "day28_operations_runbook.md", "day14_order_fulfillment.bpmn",
                 "monitoring/prometheus/alerts.yml", "monitoring/compose.yaml"):
        assert name in text, name


def test_the_snapshot_runs_its_own_tests_with_the_snapshot_settings():
    config = (SNAPSHOT / "pytest.ini").read_text(encoding="utf-8")
    assert "pythonpath = ." in config and "testpaths = tests" in config


def test_the_root_tests_do_not_collect_the_snapshot_tests():
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    assert 'testpaths = ["tests"]' in pyproject
    assert not [p for p in Path("tests").rglob("*") if "Day-28" in p.parts]


def test_no_secrets_or_caches_in_the_snapshot_or_the_monitoring_folder():
    for root in (SNAPSHOT, MONITORING):
        names = {p.name for p in root.rglob("*")}
        assert not names & {".env", "__pycache__", ".pytest_cache", "target"}, root


def test_no_example_settings_file_holds_a_value_for_a_secret():
    secret = re.compile(r"^(?:#\s*)?[A-Z0-9_]*(?:PASSWORD|SECRET|TOKEN)(?:_FILE)?=(.+)$")
    for path in list(Path(".").glob("**/.env.example")):
        if "node_modules" in path.parts:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            found = secret.match(line.strip())
            assert not found or not found.group(1).strip(), (path, line)


def test_the_validator_of_the_models_still_includes_the_snapshot_folder():
    from validate_bpmn import default_files

    assert Path("bpmn/day14_order_fulfillment.bpmn") in default_files()
    assert SNAPSHOT / "day14_order_fulfillment.bpmn" in default_files()


def test_the_ci_file_checks_the_monitoring_files_and_the_snapshot():
    ci = yaml.safe_load(Path(".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = ci["jobs"]["bpmn-and-python"]["steps"]
    runs = [s.get("run", "") for s in steps]
    assert any("promql-parser" in r for r in runs)
    assert any(r.strip() == "python tools/validate_monitoring.py --require-promql" for r in runs)
    # The snapshot's own tests need the PromQL parser and PyYAML too.
    assert any(s.get("run", "").strip() == "pytest -q" and s.get("working-directory") == "Day-28" for s in steps)


def test_the_helper_script_of_the_dashboard_was_not_committed():
    """The dashboard JSON is the deliverable, edited by hand from here on; no generator is shipped beside it."""
    assert not list(Path(".").glob("**/build_dashboard.py"))
