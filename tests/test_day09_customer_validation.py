"""Day 9: the customer validation model, its fit with the Java worker, the doc and the Day-9 snapshot.

The Java sources are only read as text here, to check that the model and the worker use the same names.
"""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from validate_bpmn import default_files, validate_bpmn

BPMN = Path("bpmn/day09_customer_validation.bpmn")
DOC = Path("docs/day09_customer_validation_worker.md")
PREVIEW = Path("docs/diagrams/day09_customer_validation.png")
SNAPSHOT = Path("Day-9")
WORKER = Path("java/src/main/java/io/github/vitthal4288264/camunda30/worker/CustomerValidationWorker.java")
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}


def _process() -> ET.Element:
    return ET.parse(BPMN).getroot().find("bpmn:process", NS)


def _constant(name: str) -> str:
    match = re.search(rf'public static final String {name} = "([^"]+)";', WORKER.read_text(encoding="utf-8"))
    assert match, f"no constant {name} in {WORKER}"
    return match.group(1)


def test_model_passes_the_validator_and_is_checked_by_default():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []
    assert {BPMN, SNAPSHOT / BPMN.name} <= set(default_files())


def test_service_task_job_type_is_the_one_the_worker_subscribes_to():
    tasks = _process().findall("bpmn:serviceTask", NS)
    assert len(tasks) == 1
    definition = tasks[0].find("bpmn:extensionElements/zeebe:taskDefinition", NS)
    assert definition.get("type") == _constant("JOB_TYPE") == "validate-customer"
    assert definition.get("retries") == "3"


def test_gateway_reads_the_variable_the_worker_writes():
    process = _process()
    gateway = process.find("bpmn:exclusiveGateway", NS)
    flows = {f.get("id"): f for f in process.findall("bpmn:sequenceFlow", NS)}
    leaving = [f for f in flows.values() if f.get("sourceRef") == gateway.get("id")]
    conditions = {f.get("targetRef"): f.findtext("bpmn:conditionExpression", namespaces=NS) for f in leaving}
    assert conditions == {
        "EndEvent_Accepted": f"= {_constant('VALID_VARIABLE')} = true",
        "EndEvent_Rejected": None,
    }
    assert flows[gateway.get("default")].get("targetRef") == "EndEvent_Rejected"


def test_every_element_has_diagram_information():
    root = ET.parse(BPMN).getroot()
    drawn = {el.get("bpmnElement") for tag in ("BPMNShape", "BPMNEdge") for el in root.iter(f"{{{NS['bpmndi']}}}{tag}")}
    elements = {el.get("id") for el in _process() if el.get("id")}
    assert elements == drawn


def test_doc_and_snapshot():
    text = DOC.read_text(encoding="utf-8")
    for needed in (_constant("JOB_TYPE"), _constant("VALID_VARIABLE"), _constant("ERRORS_VARIABLE"),
                   "## What I learned", "## Sources"):
        assert needed in text
    assert PREVIEW.read_bytes().startswith(b"\x89PNG")
    for original, copy in ((BPMN, SNAPSHOT / BPMN.name), (DOC, SNAPSHOT / DOC.name),
                           (PREVIEW, SNAPSHOT / "diagrams" / PREVIEW.name)):
        assert original.read_bytes() == copy.read_bytes(), copy
    for needed in ("README.md", "pom.xml", ".env.example", str(WORKER.relative_to("java"))):
        assert (SNAPSHOT / needed).is_file(), needed
