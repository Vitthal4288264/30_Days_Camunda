"""Day 19: the Python payment worker agrees with the model and the Java worker, and the day 19 snapshot is in place.

Nothing here imports the Camunda SDK: the project's own tests need it and run in their own folder
(`cd python && pytest -q`, the "python-client" job of GitHub Actions). This only reads files, apart from one test that
runs the Java payment classes again when a JDK is installed.
"""

import ast
import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import java_payment_cases
from validate_bpmn import default_files

PROJECT = Path("python")
WORKER = PROJECT / "src/camunda30/payment_worker.py"
PAYMENT = PROJECT / "src/camunda30/payment.py"
FAILURES = PROJECT / "src/camunda30/payment_failures.py"
JAVA_JOBS = Path("java/src/main/java/io/github/vitthal4288264/camunda30/spring/PaymentJobs.java")
JAVA_POLICY = Path("java/src/main/java/io/github/vitthal4288264/camunda30/payment/PaymentFailurePolicy.java")
YAML = Path("java/src/main/resources/application.yaml")
MODEL = Path("bpmn/day12_payment_failures.bpmn")
STUB = Path("tools/payment_stub.py")
DOC = Path("docs/day19_python_payment_failures.md")
SNAPSHOT = Path("Day-19")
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
    return re.search(rf'String {name} = "([^"]+)";', JAVA_JOBS.read_text(encoding="utf-8")).group(1)


def _yaml_block(job_type: str) -> str:
    """The lines of one worker under camunda.client.worker.override, up to the next worker."""
    text = YAML.read_text(encoding="utf-8")
    start = text.index(f"        {job_type}:\n")
    end = re.search(r"\n(?=        \S|\S)", text[start + 1:])
    return text[start: start + 1 + (end.start() if end else len(text))]


def _seconds(iso: str) -> int:
    return int(re.fullmatch(r"PT(\d+)S", iso).group(1))


@pytest.mark.parametrize(
    "name",
    ["JOB_TYPE", "ORDER_VARIABLE", "STATUS_VARIABLE", "PAYMENT_ID_VARIABLE", "DECLINE_REASON_VARIABLE",
     "PAYMENT_REJECTED_ERROR", "FAILURE_VARIABLE"],
)
def test_the_python_worker_uses_the_java_workers_names(name):
    assert _constants(WORKER)[name] == _java_string(name)


def test_the_python_worker_has_a_name_of_its_own_so_a_job_shows_which_of_the_two_took_it():
    assert _constants(WORKER)["WORKER_NAME"] != _java_string("WORKER_NAME")


def test_timeout_capacity_and_back_off_are_those_of_the_java_application():
    block = _yaml_block("process-payment")
    constants = _constants(WORKER)
    assert constants["JOB_TIMEOUT_MS"] == 1000 * _seconds(re.search(r"timeout: (PT\d+S)", block).group(1))
    assert constants["MAX_CONCURRENT_JOBS"] == int(re.search(r"max-jobs-active: (\d+)", block).group(1))
    assert constants["UNPLANNED_BACK_OFF_MS"] == 1000 * _seconds(re.search(r"retry-backoff: (PT\d+S)", block).group(1))
    java = JAVA_POLICY.read_text(encoding="utf-8")
    failures = _constants(FAILURES)
    assert failures["FIRST_BACK_OFF_MS"] == 1000 * int(re.search(r"FIRST_BACKOFF = Duration\.ofSeconds\((\d+)\)", java).group(1))
    assert failures["LAST_BACK_OFF_MS"] == 1000 * int(re.search(r"LAST_BACKOFF = Duration\.ofSeconds\((\d+)\)", java).group(1))


def test_the_http_defaults_are_those_of_the_java_application_and_the_stub():
    yaml = YAML.read_text(encoding="utf-8")
    payment = _constants(PAYMENT)
    assert payment["DEFAULT_BASE_URL"] == re.search(r"base-url: (\S+)", yaml).group(1)
    assert payment["DEFAULT_TIMEOUT_SECONDS"] == _seconds(re.search(r"api:\n(?:.*\n)*?\s+timeout: (PT\d+S)", yaml).group(1))
    assert f":{re.search(r'--port.*?default=(\d+)', STUB.read_text(encoding='utf-8')).group(1)}" in payment["DEFAULT_BASE_URL"]
    # One call has to end before the job times out, or the cluster hands the job out again while the call still runs.
    assert 1000 * payment["DEFAULT_TIMEOUT_SECONDS"] < _constants(WORKER)["JOB_TIMEOUT_MS"]


def test_the_model_has_the_task_the_error_event_and_the_variables_the_worker_uses():
    root = ET.parse(MODEL).getroot()
    constants = _constants(WORKER)
    (definition,) = [d for d in root.iter(f"{ZEEBE}taskDefinition") if d.get("type") == constants["JOB_TYPE"]]
    assert definition.get("retries") == "3"  # the timeline of the doc: 2 left, 1 left, 0 left
    errors = {error.get("id"): error.get("errorCode") for error in root.iter(f"{BPMN}error")}
    (boundary,) = root.iter(f"{BPMN}boundaryEvent")
    reference = boundary.find(f"{BPMN}errorEventDefinition").get("errorRef")
    assert errors[reference] == constants["PAYMENT_REJECTED_ERROR"]
    outputs = [(o.get("source"), o.get("target")) for o in boundary.iter(f"{ZEEBE}output")]
    assert outputs == [(f"= {constants['FAILURE_VARIABLE']}", constants["FAILURE_VARIABLE"])]
    conditions = [c.text for c in root.iter(f"{BPMN}conditionExpression")]
    assert conditions == [f'= {constants["STATUS_VARIABLE"]} = "APPROVED"']


def test_the_back_off_follows_the_retries_the_model_gives_the_task():
    failures = _constants(FAILURES)
    # retries="3": after the failures of attempts 1, 2 and 3 the job has 2, 1 and 0 retries left.
    left = [3 - attempt for attempt in (1, 2, 3)]
    waits = [failures["FIRST_BACK_OFF_MS"] if remaining >= 2 else failures["LAST_BACK_OFF_MS"] for remaining in left]
    assert (left, waits) == ([2, 1, 0], [10_000, 60_000, 60_000])


def test_the_python_unit_for_the_back_off_is_milliseconds_and_says_so():
    assert "milliseconds" in FAILURES.read_text(encoding="utf-8")
    assert _constants(FAILURES)["FIRST_BACK_OFF_MS"] == 10_000


def test_the_settings_and_the_script_are_in_the_project_files():
    names = [_constants(PAYMENT)[n] for n in ("BASE_URL_VARIABLE", "TOKEN_VARIABLE", "TIMEOUT_VARIABLE")]
    example = (PROJECT / ".env.example").read_text(encoding="utf-8").splitlines()
    for name in names:
        assert any(line.startswith(f"{name}=") for line in example), name
    assert "PAYMENT_API_TOKEN=" in example  # a name and no value
    assert 'camunda30-process-payment = "camunda30.payment_worker:main"' in (PROJECT / "pyproject.toml").read_text(encoding="utf-8")


def test_the_worker_module_leaves_the_environment_and_the_token_to_the_settings_class():
    source = WORKER.read_text(encoding="utf-8")
    assert "PAYMENT_API_TOKEN" not in source and "os.environ" not in source  # the settings class reads the environment
    assert "token" not in "".join(line for line in source.splitlines() if "print(" in line).lower()


def test_the_copies_of_the_payment_stub_are_the_stub():
    original = STUB.read_bytes()
    assert (PROJECT / "tests/payment_stub.py").read_bytes() == original
    assert (SNAPSHOT / "tests/payment_stub.py").read_bytes() == original


@pytest.mark.skipif(not (shutil.which("javac") and shutil.which("java")), reason="needs a JDK")
def test_the_recorded_java_answers_are_still_what_java_answers():
    recorded = json.loads(java_payment_cases.FIXTURE.read_text(encoding="utf-8"))
    answers = java_payment_cases.java_answers()
    # What the policy decides does not depend on the JDK release.
    assert answers["reactions"] == recorded["reactions"]
    assert answers["backoff_millis"] == recorded["backoff_millis"]
    # The currency table does: another JDK release can know other codes, and the orders name some of them.
    if answers["java_version"] != recorded["java_version"]:
        pytest.skip(f"recorded with Java {recorded['java_version']}; this JDK is {answers['java_version']}")
    assert answers["orders"] == recorded["orders"]
    assert answers["currencies"] == recorded["currencies"]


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
    for name in ("README.md", "pyproject.toml", ".env.example",
                 "src/camunda30/__init__.py", "src/camunda30/api.py", "src/camunda30/config.py",
                 "src/camunda30/client_factory.py", "src/camunda30/connection_check.py",
                 "src/camunda30/customer_validation.py", "src/camunda30/customer_validation_worker.py",
                 "src/camunda30/inventory.py", "src/camunda30/order_workers.py",
                 "src/camunda30/payment.py", "src/camunda30/payment_failures.py", "src/camunda30/payment_worker.py",
                 "tests/conftest.py", "tests/stub_cluster.py", "tests/payment_stub.py", "tests/payment_api_server.py",
                 "tests/java_validation_cases.json", "tests/java_inventory_cases.json", "tests/java_payment_cases.json",
                 "tests/test_api.py", "tests/test_config.py", "tests/test_client_factory.py",
                 "tests/test_connection_check.py", "tests/test_customer_validation.py",
                 "tests/test_customer_validation_worker.py", "tests/test_inventory.py", "tests/test_order_workers.py",
                 "tests/test_payment.py", "tests/test_payment_client.py", "tests/test_payment_worker.py"):
        assert (SNAPSHOT / name).is_file(), name
    # The files of today are the files of python/, byte for byte.
    # (payment_worker.py is not compared any more: day 27 made it read secret files, see Day-27.)
    for name in ("src/camunda30/payment.py", "src/camunda30/payment_failures.py",
                 "tests/test_payment.py", "tests/test_payment_client.py", "tests/test_payment_worker.py",
                 "tests/payment_api_server.py", "tests/java_payment_cases.json"):
        assert (SNAPSHOT / name).read_bytes() == (PROJECT / name).read_bytes(), name
    for model in ("day09_customer_validation.bpmn", "day12_payment_failures.bpmn", "day14_order_fulfillment.bpmn"):
        assert (SNAPSHOT / model).read_text(encoding="utf-8") == (Path("bpmn") / model).read_text(encoding="utf-8")
    assert Path(SNAPSHOT / "day12_payment_failures.bpmn") in default_files()  # the validator checks the snapshot's model


def test_no_cache_or_environment_is_part_of_the_snapshot():
    junk = [p for p in SNAPSHOT.rglob("*") if p.name in ("__pycache__", ".pytest_cache", ".venv") or p.suffix == ".pyc"
            or p.name.endswith(".egg-info")]
    assert junk == []


def test_the_root_tests_leave_the_snapshots_alone():
    assert 'testpaths = ["tests"]' in Path("pyproject.toml").read_text(encoding="utf-8")


def test_ci_runs_the_snapshot_tests():
    job = CI.read_text(encoding="utf-8").split("python-client:", 1)[1]
    assert "working-directory: Day-19" in job


def test_progress_and_readme_record_day_19():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    entry = next(e for e in progress["completed"] if e["day"] == 19)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and "payment" in entry["feature"]
    row = next(line for line in Path("README.md").read_text(encoding="utf-8").splitlines() if line.startswith("| 19 |"))
    assert "docs/day19_python_payment_failures.md" in row and row.rstrip().endswith("done |")
