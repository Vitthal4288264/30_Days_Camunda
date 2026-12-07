"""Day 11: the payment worker's fit with its model and settings, the local payment stub, the doc and the Day-11 snapshot.

The Java, YAML and pom files are only read as text here, to check that the pieces agree with each other. The stub is
run for real on a free local port.
"""

import json
import re
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from payment_stub import FIELDS, PaymentStub
from validate_bpmn import default_files, validate_bpmn

JAVA = Path("java")
PACKAGE = Path("src/main/java/io/github/vitthal4288264/camunda30")
JOBS = JAVA / PACKAGE / "spring/PaymentJobs.java"
REQUEST = JAVA / PACKAGE / "payment/PaymentRequest.java"
RESPONSE = JAVA / PACKAGE / "payment/PaymentResponse.java"
YAML = JAVA / "src/main/resources/application.yaml"
POM = JAVA / "pom.xml"
ENV_EXAMPLE = JAVA / ".env.example"
BPMN = Path("bpmn/day11_order_payment.bpmn")
DAY9_BPMN = Path("bpmn/day09_customer_validation.bpmn")
DOC = Path("docs/day11_payment_api.md")
PREVIEW = Path("docs/diagrams/day11_order_payment.png")
STUB = Path("tools/payment_stub.py")
SNAPSHOT = Path("Day-11")
NS = {
    "m": "http://maven.apache.org/POM/4.0.0",
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}
PAYMENT = {"orderId": "A-1001", "customerId": "C-1001", "amount": 1499.5, "currency": "INR"}


def _constant(name: str) -> str:
    match = re.search(rf'public static final String {name} = "([^"]+)";', JOBS.read_text(encoding="utf-8"))
    assert match, f"no constant {name} in {JOBS}"
    return match.group(1)


def _components(path: Path, record: str) -> list[str]:
    match = re.search(rf"public record {record}\(([^)]*)\)", path.read_text(encoding="utf-8"))
    assert match, f"no record {record} in {path}"
    return [part.split()[-1] for part in match.group(1).split(",")]


def _process() -> ET.Element:
    return ET.parse(BPMN).getroot().find("bpmn:process", NS)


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


def _seconds(duration: str) -> int:
    match = re.fullmatch(r"PT(\d+)S", duration)
    assert match, duration
    return int(match.group(1))


def test_model_passes_the_validator_and_is_checked_by_default():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []
    assert {BPMN, SNAPSHOT / BPMN.name} <= set(default_files())


def test_service_task_job_type_is_the_one_the_worker_subscribes_to():
    tasks = _process().findall("bpmn:serviceTask", NS)
    assert len(tasks) == 1
    definition = tasks[0].find("bpmn:extensionElements/zeebe:taskDefinition", NS)
    assert definition.get("type") == _constant("JOB_TYPE") == "process-payment"
    assert definition.get("retries") == "3"


def test_gateway_reads_the_variable_and_value_the_worker_writes():
    assert "APPROVED," in RESPONSE.read_text(encoding="utf-8")
    process = _process()
    gateway = process.find("bpmn:exclusiveGateway", NS)
    flows = {f.get("id"): f for f in process.findall("bpmn:sequenceFlow", NS)}
    leaving = [f for f in flows.values() if f.get("sourceRef") == gateway.get("id")]
    conditions = {f.get("targetRef"): f.findtext("bpmn:conditionExpression", namespaces=NS) for f in leaving}
    assert conditions == {
        "EndEvent_Paid": f'= {_constant("STATUS_VARIABLE")} = "APPROVED"',
        "EndEvent_Declined": None,
    }
    assert flows[gateway.get("default")].get("targetRef") == "EndEvent_Declined"


def test_every_element_has_diagram_information():
    root = ET.parse(BPMN).getroot()
    drawn = {el.get("bpmnElement") for tag in ("BPMNShape", "BPMNEdge") for el in root.iter(f"{{{NS['bpmndi']}}}{tag}")}
    assert {el.get("id") for el in _process() if el.get("id")} == drawn


def test_queued_jobs_can_all_be_started_before_the_job_timeout():
    override = ("camunda", "client", "worker", "override", _constant("JOB_TYPE"))
    job_timeout = _seconds(_yaml_value(*override, "timeout"))
    held = int(_yaml_value(*override, "max-jobs-active"))
    call_timeout = _seconds(_yaml_value("payment", "api", "timeout"))
    assert held * call_timeout < job_timeout


def test_settings_point_at_the_stub_and_hold_no_token():
    assert _yaml_value("payment", "api", "base-url") == "http://localhost:8089"
    assert not re.search(r"^\s*token\s*:", YAML.read_text(encoding="utf-8"), re.M)
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    payment = [line for line in lines if "PAYMENT_API_" in line and "=" in line]
    assert {line.split("=")[0] for line in payment} == {
        "# PAYMENT_API_BASEURL", "# PAYMENT_API_TIMEOUT", "# PAYMENT_API_TOKEN"}
    assert "# PAYMENT_API_TOKEN=" in lines, "the example must not carry a token value"


def test_pom_declares_the_jackson_version_the_camunda_client_uses():
    root = ET.parse(POM).getroot()
    assert root.findtext("m:properties/m:jackson.version", namespaces=NS) == "2.22.4"
    deps = {d.findtext("m:artifactId", namespaces=NS): d for d in root.findall("m:dependencies/m:dependency", NS)}
    assert deps["jackson-databind"].findtext("m:version", namespaces=NS) == "${jackson.version}"


def test_stub_and_java_records_agree_on_the_json_field_names():
    assert _components(REQUEST, "PaymentRequest") == list(FIELDS)
    assert _components(RESPONSE, "PaymentResponse") == ["paymentId", "status", "declineReason"]


@pytest.fixture
def stub(request):
    server = PaymentStub(0, getattr(request, "param", None))
    server.RequestHandlerClass.log_message = lambda *args: None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def _post(server, body, key="order-A-1001", path="/payments", headers=None):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    sent = {"Content-Type": "application/json", **(headers or {})}
    if key:
        sent["Idempotency-Key"] = key
    call = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", data=data, headers=sent)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    try:
        with opener.open(call, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def test_stub_charges_once_per_key(stub):
    status, first = _post(stub, PAYMENT)
    assert (status, first) == (201, {"paymentId": "pay-1", "status": "APPROVED"})
    assert _post(stub, PAYMENT) == (200, first)
    assert len(stub.payments) == 1


def test_stub_refuses_a_key_reused_for_a_different_charge(stub):
    _post(stub, PAYMENT)
    status, _ = _post(stub, {**PAYMENT, "amount": 1})
    assert status == 409


def test_stub_declines_over_the_limit(stub):
    assert _post(stub, {**PAYMENT, "amount": 10000}, key="a")[1]["status"] == "APPROVED"
    status, answer = _post(stub, {**PAYMENT, "amount": 10000.01}, key="b")
    assert status == 201
    assert answer["status"] == "DECLINED"
    assert answer["declineReason"]


@pytest.mark.parametrize("body", [
    b"not json", [], {**PAYMENT, "amount": 0}, {**PAYMENT, "amount": "5"}, {**PAYMENT, "amount": True},
    {**PAYMENT, "orderId": ""}, {**PAYMENT, "extra": 1}, {"orderId": "A-1001"},
])
def test_stub_rejects_a_bad_body(stub, body):
    assert _post(stub, body)[0] == 400
    assert stub.payments == {}


def test_stub_needs_the_key_and_the_right_path(stub):
    assert _post(stub, PAYMENT, key=None)[0] == 400
    assert _post(stub, PAYMENT, path="/other")[0] == 404


@pytest.mark.parametrize("stub", ["local-test-token"], indirect=True)
def test_stub_checks_the_bearer_token_when_one_is_set(stub):
    assert _post(stub, PAYMENT)[0] == 401
    assert _post(stub, PAYMENT, headers={"Authorization": "Bearer wrong"})[0] == 401
    assert _post(stub, PAYMENT, headers={"Authorization": "Bearer local-test-token"})[0] == 201


def test_doc_covers_the_required_parts():
    text = DOC.read_text(encoding="utf-8")
    for needed in ("## What I built", "## What I learned", "## Questions answered", "## Sources",
                   "## Not covered or not verified", "Verification, plainly", _constant("JOB_TYPE"),
                   _constant("STATUS_VARIABLE"), "Idempotency-Key", "8.10.13", "2.22.4", "payment_stub.py"):
        assert needed in text, needed


def test_snapshot_is_a_copy_of_the_cumulative_project_plus_this_days_files():
    assert (SNAPSHOT / "README.md").read_text(encoding="utf-8").startswith("# Day 11")
    extras = {
        Path(DOC.name): DOC,
        Path(BPMN.name): BPMN,
        Path(DAY9_BPMN.name): DAY9_BPMN,
        Path(STUB.name): STUB,
        Path("diagrams") / PREVIEW.name: PREVIEW,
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
    assert PREVIEW.read_bytes().startswith(b"\x89PNG")
