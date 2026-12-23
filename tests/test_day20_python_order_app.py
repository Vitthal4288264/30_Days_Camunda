"""Day 20: the Python order application agrees with the order model and the Java settings, and the day 20 snapshot is in
place.

Nothing here imports the Camunda SDK: the project's own tests need it and run in their own folder
(`cd python && pytest -q`, the "python-client" job of GitHub Actions). This only reads files.
"""

import ast
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from validate_bpmn import default_files

PROJECT = Path("python")
PACKAGE = PROJECT / "src/camunda30"
YAML = Path("java/src/main/resources/application.yaml")
MODEL = Path("bpmn/day14_order_fulfillment.bpmn")
DOC = Path("docs/day20_robust_order_processing.md")
SNAPSHOT = Path("Day-20")
CI = Path(".github/workflows/ci.yml")

ZEEBE = "{http://camunda.org/schema/zeebe/1.0}"
WORKERS = ("customer_validation_worker.py", "order_workers.py", "payment_worker.py")
JOB_TYPES = ("validate-customer", "reserve-inventory", "process-payment")


def _constants(path: Path) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
    }


def test_the_application_serves_exactly_the_job_types_of_the_order_model():
    definitions = [d.get("type") for d in ET.parse(MODEL).getroot().iter(f"{ZEEBE}taskDefinition")]
    assert sorted(definitions) == sorted(_constants(PACKAGE / module)["JOB_TYPE"] for module in WORKERS)
    assert sorted(definitions) == sorted(JOB_TYPES)


@pytest.mark.parametrize(("module", "job_type"), list(zip(WORKERS, JOB_TYPES)))
def test_the_default_limits_are_those_of_the_java_application(module, job_type):
    text = YAML.read_text(encoding="utf-8")
    block = text[text.index(f"        {job_type}:\n"):]
    constants = _constants(PACKAGE / module)
    assert constants["MAX_CONCURRENT_JOBS"] == int(re.search(r"max-jobs-active: (\d+)", block).group(1))
    assert constants["JOB_TIMEOUT_MS"] == 1000 * int(re.search(r"timeout: PT(\d+)S", block).group(1))


def test_the_default_drain_is_long_enough_for_a_payment_call():
    assert _constants(PACKAGE / "app_settings.py")["DEFAULT_DRAIN_SECONDS"] > _constants(PACKAGE / "payment.py")[
        "DEFAULT_TIMEOUT_SECONDS"
    ]


def test_the_example_lists_every_new_variable_without_a_value():
    lines = (PROJECT / ".env.example").read_text(encoding="utf-8").splitlines()
    per_type = [f"ORDER_APP_{t.upper().replace('-', '_')}_{s}" for t in JOB_TYPES for s in ("MAX_JOBS", "TIMEOUT_SECONDS")]
    secrets = ["CAMUNDA_BASIC_AUTH_PASSWORD_FILE", "CAMUNDA_CLIENT_SECRET_FILE", "PAYMENT_API_TOKEN_FILE"]
    others = ["ORDER_APP_DRAIN_SECONDS", "ORDER_APP_LOG_LEVEL", "ORDER_APP_LOG_FORMAT", "INVENTORY_DB"]
    for name in per_type + secrets + others:
        assert f"{name}=" in lines, name


def test_the_script_and_the_ignored_database_are_in_the_project_files():
    pyproject = (PROJECT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'camunda30-order-app = "camunda30.order_app:main"' in pyproject
    assert "*.db" in Path(".gitignore").read_text(encoding="utf-8").splitlines()


def test_the_doc_keeps_its_honest_sections():
    text = DOC.read_text(encoding="utf-8")
    assert "**Verification, plainly:**" in text
    assert "**Nothing was run against a Camunda cluster.**" in text
    for heading in ("## What I built", "## How to run it", "## What I learned", "## Questions answered",
                    "## Not covered or not verified", "## Sources"):
        assert heading in text, heading
    pins = dict(re.findall(r"`(camunda-orchestration-sdk)==([\d.]+)`", text))
    pyproject = (PROJECT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'"camunda-orchestration-sdk=={pins["camunda-orchestration-sdk"]}"' in pyproject


def test_the_snapshot_is_a_self_contained_project_with_its_models():
    # An explicit list, so that files added to python/ on later days are not expected here.
    today = ("src/camunda30/order_app.py", "src/camunda30/app_settings.py", "src/camunda30/secret_files.py",
             "src/camunda30/logs.py", "src/camunda30/inventory_store.py", "tests/conftest.py", "tests/test_order_app.py",
             "tests/test_app_settings.py", "tests/test_secret_files.py", "tests/test_logs.py",
             "tests/test_inventory_store.py")
    carried = ("src/camunda30/__init__.py", "src/camunda30/api.py", "src/camunda30/config.py",
               "src/camunda30/client_factory.py", "src/camunda30/connection_check.py",
               "src/camunda30/customer_validation.py", "src/camunda30/customer_validation_worker.py",
               "src/camunda30/inventory.py", "src/camunda30/order_workers.py", "src/camunda30/payment.py",
               "src/camunda30/payment_failures.py", "src/camunda30/payment_worker.py", "tests/stub_cluster.py",
               "tests/payment_stub.py", "tests/payment_api_server.py", "tests/java_validation_cases.json",
               "tests/java_inventory_cases.json", "tests/java_payment_cases.json", "tests/test_api.py",
               "tests/test_config.py", "tests/test_client_factory.py", "tests/test_connection_check.py",
               "tests/test_customer_validation.py", "tests/test_customer_validation_worker.py",
               "tests/test_inventory.py", "tests/test_order_workers.py", "tests/test_payment.py",
               "tests/test_payment_client.py", "tests/test_payment_worker.py")
    for name in ("README.md",) + today + carried:
        assert (SNAPSHOT / name).is_file(), name
    # pyproject.toml and .env.example grew on day 21, so python/ is no longer compared with them.
    for name in ("pyproject.toml", ".env.example"):
        assert (SNAPSHOT / name).is_file(), name
    # The files of that day are still the files of python/, byte for byte.
    # secret_files.py grew on day 27 (a names argument), so python/ is no longer compared with it.
    for name in today:
        if name == "src/camunda30/secret_files.py":
            continue
        assert (SNAPSHOT / name).read_bytes() == (PROJECT / name).read_bytes(), name
    for model in ("day09_customer_validation.bpmn", "day12_payment_failures.bpmn", "day14_order_fulfillment.bpmn"):
        assert (SNAPSHOT / model).read_text(encoding="utf-8") == (Path("bpmn") / model).read_text(encoding="utf-8")
    assert Path(SNAPSHOT / "day14_order_fulfillment.bpmn") in default_files()  # the validator checks the snapshot's model


def test_no_cache_environment_or_database_is_part_of_the_snapshot():
    junk = [p for p in SNAPSHOT.rglob("*") if p.name in ("__pycache__", ".pytest_cache", ".venv", ".env")
            or p.suffix in (".pyc", ".db") or p.name.endswith(".egg-info")]
    assert junk == []


def test_ci_runs_the_snapshot_tests():
    job = CI.read_text(encoding="utf-8").split("python-client:", 1)[1]
    assert "working-directory: Day-20" in job


def test_progress_and_readme_record_day_20():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    entry = next(e for e in progress["completed"] if e["day"] == 20)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and "order" in entry["feature"]
    row = next(line for line in Path("README.md").read_text(encoding="utf-8").splitlines() if line.startswith("| 20 |"))
    assert "docs/day20_robust_order_processing.md" in row and row.rstrip().endswith("done |")
