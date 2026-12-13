"""Day 17: the async workers agree with the Java inventory worker and the models, and the day 17 snapshot is in place.

Nothing here imports the Camunda SDK: the project's own tests need it and run in their own folder
(`cd python && pytest -q`, the "python-client" job of GitHub Actions). This only reads files, apart from one test that
runs the Java inventory again when a JDK is installed.
"""

import ast
import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import java_inventory_cases

PROJECT = Path("python")
WORKERS = PROJECT / "src/camunda30/order_workers.py"
INVENTORY = PROJECT / "src/camunda30/inventory.py"
JAVA_WORKER = Path("java/src/main/java/io/github/vitthal4288264/camunda30/spring/OrderJobs.java")
YAML = Path("java/src/main/resources/application.yaml")
MODELS = [Path("bpmn/day13_order_processing.bpmn"), Path("bpmn/day14_order_fulfillment.bpmn")]
DOC = Path("docs/day17_async_workers.md")
SNAPSHOT = Path("Day-17")
CI = Path(".github/workflows/ci.yml")

BPMN = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
ZEEBE = "{http://camunda.org/schema/zeebe/1.0}"


def _constants(path: Path) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
    }


def _java_string(name: str) -> str:
    return re.search(rf'String {name} = "([^"]+)";', JAVA_WORKER.read_text(encoding="utf-8")).group(1)


@pytest.mark.parametrize(
    "name", ["JOB_TYPE", "ORDER_VARIABLE", "STATUS_VARIABLE", "RESERVATION_ID_VARIABLE", "REASON_VARIABLE"])
def test_the_python_worker_uses_the_java_workers_names(name):
    assert _constants(WORKERS)[name] == _java_string(name)


def test_the_two_inventory_workers_can_be_told_apart():
    assert _constants(WORKERS)["WORKER_NAME"] != _java_string("WORKER_NAME")


def test_timeout_capacity_and_stock_are_the_java_applications():
    yaml = YAML.read_text(encoding="utf-8")
    block = re.search(r"\n {8}reserve-inventory:\n {10}timeout: PT(\d+)S\n {10}max-jobs-active: (\d+)", yaml)
    assert _constants(WORKERS)["JOB_TIMEOUT_MS"] == 1000 * int(block[1])
    assert _constants(WORKERS)["MAX_CONCURRENT_JOBS"] == int(block[2])
    assert _constants(INVENTORY)["DEFAULT_STOCK"] == re.search(r"\n {2}seed: (\S+)", yaml)[1]


@pytest.mark.parametrize("model", MODELS, ids=lambda path: path.stem)
def test_the_models_create_these_jobs_and_route_on_the_status(model):
    root = ET.parse(model).getroot()
    types = [definition.get("type") for definition in root.iter(f"{ZEEBE}taskDefinition")]
    assert _constants(WORKERS)["JOB_TYPE"] in types
    conditions = [condition.text for condition in root.iter(f"{BPMN}conditionExpression")]
    assert f'= {_constants(WORKERS)["STATUS_VARIABLE"]} = "{_constants(INVENTORY)["RESERVED"]}"' in conditions


@pytest.mark.skipif(not (shutil.which("javac") and shutil.which("java")), reason="needs a JDK")
def test_the_recorded_java_answers_are_still_what_java_answers():
    recorded = json.loads(java_inventory_cases.FIXTURE.read_text(encoding="utf-8"))
    assert java_inventory_cases.java_answers() == recorded


def test_the_doc_keeps_its_honest_sections():
    text = DOC.read_text(encoding="utf-8")
    assert "**Verification, plainly:**" in text
    assert "Nothing was run against a Camunda cluster" in text
    for heading in ("## What I built", "## How to run it", "## What I learned", "## Questions answered",
                    "## Not covered or not verified", "## Sources"):
        assert heading in text, heading


def test_the_snapshot_is_a_self_contained_project_with_its_models():
    # An explicit list, so that files added to python/ on later days are not expected here.
    for name in ("README.md", "pyproject.toml", ".env.example",
                 "src/camunda30/__init__.py", "src/camunda30/config.py", "src/camunda30/client_factory.py",
                 "src/camunda30/connection_check.py", "src/camunda30/customer_validation.py",
                 "src/camunda30/customer_validation_worker.py", "src/camunda30/inventory.py",
                 "src/camunda30/order_workers.py",
                 "tests/conftest.py", "tests/stub_cluster.py", "tests/java_validation_cases.json",
                 "tests/java_inventory_cases.json", "tests/test_config.py", "tests/test_client_factory.py",
                 "tests/test_connection_check.py", "tests/test_customer_validation.py",
                 "tests/test_customer_validation_worker.py", "tests/test_inventory.py",
                 "tests/test_order_workers.py"):
        assert (SNAPSHOT / name).is_file(), name
    for model in ("day09_customer_validation.bpmn", "day14_order_fulfillment.bpmn"):
        assert (SNAPSHOT / model).read_text(encoding="utf-8") == (Path("bpmn") / model).read_text(encoding="utf-8")


def test_ci_runs_the_snapshot_tests():
    job = CI.read_text(encoding="utf-8").split("python-client:", 1)[1]
    assert "working-directory: Day-17" in job


def test_progress_and_readme_record_day_17():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    entry = next(e for e in progress["completed"] if e["day"] == 17)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and "Python" in entry["feature"]
    row = next(line for line in Path("README.md").read_text(encoding="utf-8").splitlines() if line.startswith("| 17 |"))
    assert "docs/day17_async_workers.md" in row and row.rstrip().endswith("done |")
