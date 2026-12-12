"""Day 16: the Python worker agrees with the models and the Java worker, and the day 16 snapshot is in place.

Nothing here imports the Camunda SDK: the project's own tests need it and run in their own folder
(`cd python && pytest -q`, the "python-client" job of GitHub Actions). This only reads files, apart from one test that
runs the Java validator again when a JDK is installed.
"""

import ast
import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import java_validation_cases

PROJECT = Path("python")
WORKER = PROJECT / "src/camunda30/customer_validation_worker.py"
RULES = PROJECT / "src/camunda30/customer_validation.py"
JAVA_WORKER = Path("java/src/main/java/io/github/vitthal4288264/camunda30/worker/CustomerValidationWorker.java")
JAVA_VALIDATOR = Path("java/src/main/java/io/github/vitthal4288264/camunda30/validation/CustomerValidator.java")
MODEL = Path("bpmn/day09_customer_validation.bpmn")
ORDER_MODEL = Path("bpmn/day14_order_fulfillment.bpmn")
DOC = Path("docs/day16_python_job_worker.md")
SNAPSHOT = Path("Day-16")
CI = Path(".github/workflows/ci.yml")

BPMN = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
ZEEBE = "{http://camunda.org/schema/zeebe/1.0}"


def _constants() -> dict:
    tree = ast.parse(WORKER.read_text(encoding="utf-8"))
    return {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
    }


def _java_string(name: str) -> str:
    return re.search(rf'String {name} = "([^"]+)";', JAVA_WORKER.read_text(encoding="utf-8")).group(1)


@pytest.mark.parametrize("name", ["JOB_TYPE", "CUSTOMER_VARIABLE", "VALID_VARIABLE", "ERRORS_VARIABLE"])
def test_the_python_worker_uses_the_java_workers_names(name):
    assert _constants()[name] == _java_string(name)


def test_the_python_worker_uses_the_java_workers_timeout_and_capacity():
    java = JAVA_WORKER.read_text(encoding="utf-8")
    assert _constants()["JOB_TIMEOUT_MS"] == 1000 * int(re.search(r"Duration\.ofSeconds\((\d+)\)", java).group(1))
    assert _constants()["MAX_CONCURRENT_JOBS"] == int(re.search(r"MAX_JOBS_ACTIVE = (\d+);", java).group(1))
    assert _constants()["WORKER_NAME"] != _java_string("WORKER_NAME")  # so a job shows which of the two took it


@pytest.mark.parametrize("model", [MODEL, ORDER_MODEL], ids=lambda path: path.stem)
def test_the_models_create_jobs_of_this_type_and_route_on_the_result(model):
    root = ET.parse(model).getroot()
    types = [definition.get("type") for definition in root.iter(f"{ZEEBE}taskDefinition")]
    assert _constants()["JOB_TYPE"] in types
    conditions = [condition.text for condition in root.iter(f"{BPMN}conditionExpression")]
    assert any(_constants()["VALID_VARIABLE"] in condition for condition in conditions)


def test_the_error_messages_are_the_java_ones():
    java = JAVA_VALIDATOR.read_text(encoding="utf-8")
    python = RULES.read_text(encoding="utf-8")
    for message in ("email is not a valid address", "country must be a two-letter ISO 3166 code in upper case"):
        assert message in java and message in python
    for suffix in (" must be text", " is required"):
        assert suffix in java and suffix in python


@pytest.mark.skipif(not (shutil.which("javac") and shutil.which("java")), reason="needs a JDK")
def test_the_recorded_java_answers_are_still_what_java_answers():
    recorded = json.loads(java_validation_cases.FIXTURE.read_text(encoding="utf-8"))
    assert java_validation_cases.java_answers() == recorded


def test_the_doc_keeps_its_honest_sections():
    text = DOC.read_text(encoding="utf-8")
    assert "**Verification, plainly:**" in text
    assert "Nothing was run against a Camunda cluster" in text
    for heading in ("## What I built", "## How to run it", "## What I learned", "## Questions answered",
                    "## Not covered or not verified", "## Sources"):
        assert heading in text, heading


def test_the_snapshot_is_a_self_contained_project_with_the_model():
    # An explicit list, so that files added to python/ on later days are not expected here.
    for name in ("README.md", "pyproject.toml", ".env.example", "day16_python_job_worker.md",
                 "day09_customer_validation.bpmn",
                 "src/camunda30/__init__.py", "src/camunda30/config.py", "src/camunda30/client_factory.py",
                 "src/camunda30/connection_check.py", "src/camunda30/customer_validation.py",
                 "src/camunda30/customer_validation_worker.py",
                 "tests/conftest.py", "tests/stub_cluster.py", "tests/java_validation_cases.json",
                 "tests/test_config.py", "tests/test_client_factory.py", "tests/test_connection_check.py",
                 "tests/test_customer_validation.py", "tests/test_customer_validation_worker.py"):
        assert (SNAPSHOT / name).is_file(), name


def test_ci_runs_the_snapshot_tests():
    job = CI.read_text(encoding="utf-8").split("python-client:", 1)[1]
    assert "working-directory: Day-16" in job


def test_progress_and_readme_record_day_16():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    entry = next(e for e in progress["completed"] if e["day"] == 16)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and "Python" in entry["feature"]
    row = next(line for line in Path("README.md").read_text(encoding="utf-8").splitlines() if line.startswith("| 16 |"))
    assert "docs/day16_python_job_worker.md" in row and row.rstrip().endswith("done |")
