"""Day 13: the concurrent inventory worker. The model, the worker and the settings agree, the settings obey the
sizing rule of the docs, and the doc and the Day-13 snapshot are in place.

The Java and YAML files are only read as text here.
"""

import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from validate_bpmn import default_files, validate_bpmn

JAVA = Path("java")
PACKAGE = Path("src/main/java/io/github/vitthal4288264/camunda30")
JOBS = JAVA / PACKAGE / "spring/OrderJobs.java"
RESERVATION = JAVA / PACKAGE / "order/Reservation.java"
INVENTORY = JAVA / PACKAGE / "order/InMemoryInventory.java"
YAML = JAVA / "src/main/resources/application.yaml"
ENV_EXAMPLE = JAVA / ".env.example"
BPMN = Path("bpmn/day13_order_processing.bpmn")
DAY9_BPMN = Path("bpmn/day09_customer_validation.bpmn")
DAY12_BPMN = Path("bpmn/day12_payment_failures.bpmn")
DOC = Path("docs/day13_order_concurrency.md")
STUB = Path("tools/payment_stub.py")
SNAPSHOT = Path("Day-13")
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}


def _constant(name: str) -> str:
    match = re.search(rf'public static final String {name} = "([^"]+)";', JOBS.read_text(encoding="utf-8"))
    assert match, f"no constant {name} in {JOBS}"
    return match.group(1)


def _root() -> ET.Element:
    return ET.parse(BPMN).getroot()


def _process() -> ET.Element:
    return _root().find("bpmn:process", NS)


def _yaml_value(*path: str) -> str:
    """The scalar at a key path of application.yaml, following the indentation."""
    stack: list[tuple[int, str]] = []
    for line in YAML.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        key, _, value = line.strip().partition(":")
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, key))
        if [k for _, k in stack] == list(path):
            return value.strip()
    raise AssertionError(f"{'.'.join(path)} is not in {YAML}")


def _seconds(duration: str) -> float:
    match = re.fullmatch(r"PT(?:(\d+)M)?(?:(\d+)S)?", duration)
    assert match and any(match.groups()), f"not a duration this test reads: {duration}"
    return int(match.group(1) or 0) * 60 + int(match.group(2) or 0)


def test_model_passes_the_validator_and_is_checked_by_default():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []
    assert {BPMN, SNAPSHOT / BPMN.name} <= set(default_files())


def test_the_service_task_uses_the_job_type_of_the_worker_with_retries():
    definition = _process().find("bpmn:serviceTask/bpmn:extensionElements/zeebe:taskDefinition", NS)
    assert definition.get("type") == _constant("JOB_TYPE") == "reserve-inventory"
    assert definition.get("retries") == "3"


def test_the_gateway_routes_on_the_variable_and_value_the_worker_sets():
    variable = _constant("STATUS_VARIABLE")
    flows = {f.get("id"): f for f in _process().findall("bpmn:sequenceFlow", NS)}
    condition = flows["Flow_Reserved"].find("bpmn:conditionExpression", NS).text
    assert condition == f'= {variable} = "RESERVED"'
    # The value is the name of the enum constant the worker sends.
    assert re.search(r"\bRESERVED,", RESERVATION.read_text(encoding="utf-8"))
    gateway = _process().find("bpmn:exclusiveGateway", NS)
    assert gateway.get("default") == "Flow_OutOfStock", "a status nobody expected must not leave the process stuck"
    assert flows["Flow_OutOfStock"].find("bpmn:conditionExpression", NS) is None


def test_the_process_ends_in_two_distinct_outcomes():
    ends = {e.get("id") for e in _process().findall("bpmn:endEvent", NS)}
    assert ends == {"EndEvent_Reserved", "EndEvent_OutOfStock"}


def test_every_element_has_diagram_information():
    root = _root()
    drawn = {el.get("bpmnElement") for tag in ("BPMNShape", "BPMNEdge") for el in root.iter(f"{{{NS['bpmndi']}}}{tag}")}
    assert {el.get("id") for el in _process() if el.get("id")} == drawn


def test_the_process_id_is_new_so_it_does_not_replace_an_earlier_model():
    ids = {ET.parse(path).getroot().find("bpmn:process", NS).get("id") for path in (DAY9_BPMN, DAY12_BPMN)}
    assert _process().get("id") == "order-processing"
    assert "order-processing" not in ids


def test_the_application_runs_four_execution_threads_and_sets_the_inventory_worker():
    assert _yaml_value("camunda", "client", "execution-threads") == "4"
    override = ("camunda", "client", "worker", "override", _constant("JOB_TYPE"))
    assert _seconds(_yaml_value(*override, "timeout")) == 30
    assert int(_yaml_value(*override, "max-jobs-active")) == 16


def test_the_payment_worker_obeys_the_sizing_rule_of_the_docs():
    # max-jobs-active < execution threads x (job timeout / worst-case handler duration), the 8.10 "Writing good
    # workers" rule. The payment call is bounded by payment.api.timeout.
    threads = int(_yaml_value("camunda", "client", "execution-threads"))
    override = ("camunda", "client", "worker", "override", "process-payment")
    timeout = _seconds(_yaml_value(*override, "timeout"))
    held = int(_yaml_value(*override, "max-jobs-active"))
    handler = _seconds(_yaml_value("payment", "api", "timeout"))
    assert held < threads * (timeout / handler)
    assert math.ceil(threads * timeout / handler) - 1 == 23, "the doc and the Java test quote 23"


def test_the_stock_seed_is_a_list_of_skus_with_quantities():
    seed = _yaml_value("inventory", "seed")
    entries = dict(entry.split("=") for entry in seed.split(","))
    assert entries and all(re.fullmatch(r"[A-Za-z0-9._-]{1,64}", sku) for sku in entries)
    assert all(quantity.isdigit() for quantity in entries.values())


def test_the_example_order_of_the_doc_only_uses_skus_in_the_seed():
    skus = set(dict(entry.split("=") for entry in _yaml_value("inventory", "seed").split(",")))
    text = DOC.read_text(encoding="utf-8")
    used = set(re.findall(r'"sku": "([A-Za-z0-9._-]+)"', text))
    assert used and used <= skus


def test_env_example_documents_the_new_settings_commented_out_and_without_secrets():
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    assert "# CAMUNDA_CLIENT_EXECUTIONTHREADS=4" in lines
    assert "# INVENTORY_SEED=BOLT-10=100,NUT-20=100,WASHER-30=50" in lines
    assert not [line for line in lines if re.match(r"(CAMUNDA_CLIENT_EXECUTIONTHREADS|INVENTORY_SEED)=", line)]


def test_the_inventory_keeps_one_lock_around_check_and_take():
    # The tests of the Java side race real threads. This guards the shape they rely on.
    text = INVENTORY.read_text(encoding="utf-8")
    assert "public synchronized Reservation reserve(" in text


def test_doc_covers_the_required_parts():
    text = DOC.read_text(encoding="utf-8")
    for needed in ("## What I built", "## How to run it", "## What I learned", "## Questions answered", "## Sources",
                   "## Not covered or not verified", "Verification, plainly", "8.10.13",
                   _constant("JOB_TYPE"), _constant("STATUS_VARIABLE"), "execution-threads", "max-jobs-active",
                   "at least once", "idempotent", "virtual threads", "backpressure", "RESOURCE_EXHAUSTED"):
        assert needed in text, needed


def test_snapshot_is_a_copy_of_the_cumulative_project_plus_this_days_files():
    assert (SNAPSHOT / "README.md").read_text(encoding="utf-8").startswith("# Day 13")
    extras = {
        Path(DOC.name): DOC,
        Path(BPMN.name): BPMN,
        Path(DAY9_BPMN.name): DAY9_BPMN,
        Path(DAY12_BPMN.name): DAY12_BPMN,
        Path(STUB.name): STUB,
    }
    original = {p.relative_to(JAVA) for p in JAVA.rglob("*") if p.is_file() and "target" not in p.parts}
    copied = {p.relative_to(SNAPSHOT) for p in SNAPSHOT.rglob("*")
              if p.is_file() and not {"target", "__pycache__"} & set(p.parts)}
    assert copied - original == {Path("README.md"), *extras}
    assert original <= copied
    for relative in original:
        assert (JAVA / relative).read_bytes() == (SNAPSHOT / relative).read_bytes(), relative
    for copy, source in extras.items():
        assert (SNAPSHOT / copy).read_bytes() == source.read_bytes(), copy
