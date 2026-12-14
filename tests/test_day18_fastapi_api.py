"""Day 18: the verification API agrees with the model and the workers, and the day 18 snapshot is in place.

Nothing here imports the SDK or FastAPI: the project's own tests need them and run in their own folder
(`cd python && pytest -q`, the "python-client" job of GitHub Actions). This only reads files.
"""

import ast
import json
import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT = Path("python")
API = PROJECT / "src/camunda30/api.py"
WORKER = PROJECT / "src/camunda30/customer_validation_worker.py"
RULES = PROJECT / "src/camunda30/customer_validation.py"
PYPROJECT = PROJECT / "pyproject.toml"
MODEL = Path("bpmn/day09_customer_validation.bpmn")
DOC = Path("docs/day18_fastapi_verification_api.md")
SNAPSHOT = Path("Day-18")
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


def _json_names(class_name: str) -> list[str]:
    """The fields of a Pydantic class in api.py, as to_camel writes them."""
    tree = ast.parse(API.read_text(encoding="utf-8"))
    body = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name).body
    names = [node.target.id for node in body if isinstance(node, ast.AnnAssign)]
    return [re.sub(r"_(\w)", lambda match: match[1].upper(), name) for name in names]


def test_the_api_starts_the_process_of_the_day_9_model():
    root = ET.parse(MODEL).getroot()
    assert [process.get("id") for process in root.iter(f"{BPMN}process")] == [_constants(API)["PROCESS_ID"]]
    types = [definition.get("type") for definition in root.iter(f"{ZEEBE}taskDefinition")]
    assert _constants(WORKER)["JOB_TYPE"] in types


def test_the_request_has_the_fields_the_rules_read():
    read = re.findall(r'_text\(customer, "(\w+)", errors\)', RULES.read_text(encoding="utf-8"))
    assert _json_names("Customer") == read


def test_the_answer_uses_the_variable_names_of_the_worker():
    worker = _constants(WORKER)
    assert _json_names("Verification") == [worker["VALID_VARIABLE"], worker["ERRORS_VARIABLE"]]


def test_the_web_packages_are_pinned_and_python_3_10_is_still_supported():
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    assert project["requires-python"] == ">=3.10"
    pins = dict(d.split("==") for d in project["dependencies"] if "==" in d)
    assert {"fastapi", "uvicorn"} <= set(pins)
    doc = DOC.read_text(encoding="utf-8")
    for name in ("fastapi", "uvicorn"):
        assert f"`{name}=={pins[name]}`" in doc, name
    assert project["scripts"]["camunda30-api"] == "camunda30.api:main"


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
                 "src/camunda30/__init__.py", "src/camunda30/api.py", "src/camunda30/config.py",
                 "src/camunda30/client_factory.py", "src/camunda30/connection_check.py",
                 "src/camunda30/customer_validation.py", "src/camunda30/customer_validation_worker.py",
                 "src/camunda30/inventory.py", "src/camunda30/order_workers.py",
                 "tests/conftest.py", "tests/stub_cluster.py", "tests/java_validation_cases.json",
                 "tests/java_inventory_cases.json", "tests/test_api.py", "tests/test_config.py",
                 "tests/test_client_factory.py", "tests/test_connection_check.py",
                 "tests/test_customer_validation.py", "tests/test_customer_validation_worker.py",
                 "tests/test_inventory.py", "tests/test_order_workers.py"):
        assert (SNAPSHOT / name).is_file(), name
    for model in ("day09_customer_validation.bpmn", "day14_order_fulfillment.bpmn"):
        assert (SNAPSHOT / model).read_text(encoding="utf-8") == (Path("bpmn") / model).read_text(encoding="utf-8")


def test_ci_runs_the_snapshot_tests():
    job = CI.read_text(encoding="utf-8").split("python-client:", 1)[1]
    assert "working-directory: Day-18" in job


def test_progress_and_readme_record_day_18():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    entry = next(e for e in progress["completed"] if e["day"] == 18)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and "FastAPI" in entry["feature"]
    row = next(line for line in Path("README.md").read_text(encoding="utf-8").splitlines() if line.startswith("| 18 |"))
    assert "docs/day18_fastapi_verification_api.md" in row and row.rstrip().endswith("done |")
