"""Day 12: payment failure handling. The model, worker and settings agree, the stub can misbehave, and the doc and the
Day-12 snapshot are in place.

The Java and YAML files are only read as text here. The stub is run for real on a free local port.
"""

import json
import re
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path

import pytest

from payment_stub import PaymentStub
from validate_bpmn import default_files, validate_bpmn

JAVA = Path("java")
PACKAGE = Path("src/main/java/io/github/vitthal4288264/camunda30")
JOBS = JAVA / PACKAGE / "spring/PaymentJobs.java"
POLICY = JAVA / PACKAGE / "payment/PaymentFailurePolicy.java"
YAML = JAVA / "src/main/resources/application.yaml"
BPMN = Path("bpmn/day12_payment_failures.bpmn")
DAY9_BPMN = Path("bpmn/day09_customer_validation.bpmn")
DOC = Path("docs/day12_payment_failures.md")
STUB = Path("tools/payment_stub.py")
SNAPSHOT = Path("Day-12")
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}
PAYMENT = {"orderId": "A-1001", "customerId": "C-1001", "amount": 1499.5, "currency": "INR"}


def _constant(name: str) -> str:
    match = re.search(rf'public static final String {name} = "([^"]+)";', JOBS.read_text(encoding="utf-8"))
    assert match, f"no constant {name} in {JOBS}"
    return match.group(1)


def _root() -> ET.Element:
    return ET.parse(BPMN).getroot()


def _process() -> ET.Element:
    return _root().find("bpmn:process", NS)


def test_model_passes_the_validator_and_is_checked_by_default():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []
    assert {BPMN, SNAPSHOT / BPMN.name} <= set(default_files())


def test_the_boundary_event_catches_the_error_code_the_worker_throws():
    boundary = _process().find("bpmn:boundaryEvent", NS)
    assert boundary.get("attachedToRef") == "Task_ChargePayment"
    assert boundary.get("cancelActivity") != "false", "error boundary events must interrupt"
    ref = boundary.find("bpmn:errorEventDefinition", NS).get("errorRef")
    errors = {e.get("id"): e.get("errorCode") for e in _root().findall("bpmn:error", NS)}
    assert errors[ref] == _constant("PAYMENT_REJECTED_ERROR") == "PAYMENT_REJECTED"


def test_the_boundary_event_maps_the_variable_the_worker_sends_with_the_error():
    name = _constant("FAILURE_VARIABLE")
    output = _process().find("bpmn:boundaryEvent/bpmn:extensionElements/zeebe:ioMapping/zeebe:output", NS)
    assert (output.get("source"), output.get("target")) == (f"= {name}", name)


def test_the_error_path_ends_apart_from_paid_and_declined():
    flows = {f.get("sourceRef"): f.get("targetRef") for f in _process().findall("bpmn:sequenceFlow", NS)}
    assert flows["BoundaryEvent_PaymentRejected"] == "EndEvent_Rejected"
    ends = {e.get("id") for e in _process().findall("bpmn:endEvent", NS)}
    assert ends == {"EndEvent_Paid", "EndEvent_Declined", "EndEvent_Rejected"}


def test_job_type_and_retries_fit_the_worker_and_its_back_off():
    definition = _process().find("bpmn:serviceTask/bpmn:extensionElements/zeebe:taskDefinition", NS)
    assert definition.get("type") == _constant("JOB_TYPE")
    # Three attempts: the two waits of the policy lie between them.
    assert definition.get("retries") == "3"
    policy = POLICY.read_text(encoding="utf-8")
    assert "FIRST_BACKOFF = Duration.ofSeconds(10);" in policy
    assert "LAST_BACKOFF = Duration.ofSeconds(60);" in policy


def test_every_element_has_diagram_information():
    root = _root()
    drawn = {el.get("bpmnElement") for tag in ("BPMNShape", "BPMNEdge") for el in root.iter(f"{{{NS['bpmndi']}}}{tag}")}
    assert {el.get("id") for el in _process() if el.get("id")} == drawn


def test_unplanned_failures_of_the_payment_worker_have_a_back_off():
    text = YAML.read_text(encoding="utf-8")
    block = text[text.index("        process-payment:"):text.index("payment:\n  api:")]
    assert re.search(r"^          retry-backoff: PT10S$", block, re.M)


@contextmanager
def _stub(**switches):
    server = PaymentStub(0, **switches)
    server.RequestHandlerClass.log_message = lambda *args: None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _post(server, body=PAYMENT, key="order-A-1001", timeout=10):
    call = urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}/payments", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Idempotency-Key": key})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    try:
        with opener.open(call, timeout=timeout) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def test_stub_fails_the_first_requests_of_each_key_and_charges_nothing_for_them():
    with _stub(fail_first=2) as stub:
        assert [_post(stub)[0] for _ in range(2)] == [503, 503]
        assert stub.payments == {}
        assert _post(stub)[0] == 201
        assert _post(stub)[0] == 200
        assert _post(stub, key="order-A-1002")[0] == 503


def test_stub_can_charge_and_then_be_too_slow_to_say_so():
    with _stub(delay_first=2.0) as stub:
        with pytest.raises((TimeoutError, urllib.error.URLError)):
            _post(stub, timeout=0.5)
        assert len(stub.payments) == 1, "the charge happened although the caller gave up"
        status, answer = _post(stub, timeout=1)  # the retry is not delayed
        assert (status, answer["paymentId"]) == (200, "pay-1")
        assert len(stub.payments) == 1


@pytest.mark.parametrize("arguments", [["--fail-first", "-1"], ["--delay-first", "-1"], ["--delay-first", "nan"]])
def test_stub_refuses_nonsense_switches(arguments, monkeypatch, capsys):
    import payment_stub

    monkeypatch.setattr("sys.argv", ["payment_stub.py", "--port", "0", *arguments])
    with pytest.raises(SystemExit) as stopped:
        payment_stub.main()
    assert stopped.value.code == 2


def test_doc_covers_the_required_parts():
    text = DOC.read_text(encoding="utf-8")
    for needed in ("## What I built", "## How to run it", "## What I learned", "## Questions answered", "## Sources",
                   "## Not covered or not verified", "Verification, plainly", "8.10.13",
                   _constant("PAYMENT_REJECTED_ERROR"), _constant("FAILURE_VARIABLE"), "retry-backoff",
                   "--fail-first", "--delay-first"):
        assert needed in text, needed


def test_snapshot_is_a_copy_of_the_cumulative_project_plus_this_days_files():
    assert (SNAPSHOT / "README.md").read_text(encoding="utf-8").startswith("# Day 12")
    extras = {
        Path(DOC.name): DOC,
        Path(BPMN.name): BPMN,
        Path(DAY9_BPMN.name): DAY9_BPMN,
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
