"""Day 24: the payment confirmation model, the new message rules of the validator, the publish-message script, and a
stand-in walk through message correlation.

The walk is NOT the Camunda engine and the broker in it is NOT Camunda's message buffer. They follow the model's own
settings (message names, correlation key expressions, output mappings, the timer, the gateway condition) and the
rules of the 8.10 messages page and message events page as I read them: a subscription holds a message name and a
correlation key evaluated when the catch event is entered; a published message is correlated to a matching open
subscription, or buffered for its time to live, or discarded; a buffered message is offered to a new subscription
first published first; a message is correlated once per process; a message with the same name, key and id as one that
is still buffered is rejected; with an output mapping only the mapped message variables are merged. Things the pages
do not say are marked "my reading" below and the walk makes one choice for them:

- a message that was correlated stays in the buffer until its time to live is over (the page says only "already
  buffered"); the broker has a switch for the other reading, and the tests that depend on it run both ways;
- which of two buffered messages a gateway takes when both match one of its subscriptions (not tested);
- an expression that gives no string or number as the correlation key is an incident.

This file is copied into Day-24/tests with the MODELS line pointing at that folder, so keep it free of other repo-only
paths.
"""

import json
import re
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import publish_payment_message as pub
from camunda_ops import OpsError
from feel_subset import Scope, apply_input_mappings, complete_job, evaluate
from validate_bpmn import main, validate_bpmn

MODELS = Path(__file__).resolve().parents[1]
MODEL = MODELS / "day24_payment_confirmation.bpmn"
DAY5 = MODELS / "day05_payment_timeout.bpmn"
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "dc": "http://www.omg.org/spec/DD/20100524/DC",
    "di": "http://www.omg.org/spec/DD/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}
START = pub.start_variables("ORD-1001", "PAY-1001-1", "99.90", "EUR")
HOUR_MS = 3_600_000


def _local(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _root(path: Path = MODEL) -> ET.Element:
    return ET.parse(path).getroot()


def _process(path: Path = MODEL) -> ET.Element:
    return _root(path).find("bpmn:process", NS)


def _nodes(path: Path = MODEL) -> dict[str, ET.Element]:
    return {el.get("id"): el for el in _process(path) if _local(el) != "sequenceFlow"}


def _mappings(el: ET.Element, kind: str) -> list[tuple[str, str]]:
    io = el.find("bpmn:extensionElements/zeebe:ioMapping", NS)
    return [(m.get("source"), m.get("target")) for m in (io.findall(f"zeebe:{kind}", NS) if io is not None else [])]


def _job_type(el: ET.Element) -> str:
    return el.find("bpmn:extensionElements/zeebe:taskDefinition", NS).get("type")


def _messages(path: Path = MODEL) -> dict[str, tuple[str, str | None]]:
    """message id -> (name, correlation key expression)"""
    found = {}
    for message in _root(path).findall("bpmn:message", NS):
        subscription = message.find("bpmn:extensionElements/zeebe:subscription", NS)
        found[message.get("id")] = (message.get("name"), subscription.get("correlationKey") if subscription is not None else None)
    return found


def _event(name: str) -> ET.Element:
    """The intermediate catch event that waits for the message with this name."""
    messages = _messages()
    for el in _nodes().values():
        definition = el.find("bpmn:messageEventDefinition", NS)
        if definition is not None and messages[definition.get("messageRef")][0] == name:
            return el
    raise AssertionError(name)


# ---------------------------------------------------------------------------------------------------------------
# the new validator rules, each with a small broken model
# ---------------------------------------------------------------------------------------------------------------

DECLARATIONS = (
    'xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:zeebe="http://camunda.org/schema/zeebe/1.0" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
)


def catch_model(key: str = "= orderId") -> str:
    return f"""<bpmn:definitions {DECLARATIONS}>
  <bpmn:message id="msg" name="money-collected"><bpmn:extensionElements><zeebe:subscription correlationKey="{key}"/></bpmn:extensionElements></bpmn:message>
  <bpmn:process id="p" isExecutable="true">
    <bpmn:startEvent id="s"/>
    <bpmn:intermediateCatchEvent id="c"><bpmn:messageEventDefinition messageRef="msg"/></bpmn:intermediateCatchEvent>
    <bpmn:endEvent id="e"/>
    <bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="c"/><bpmn:sequenceFlow id="f2" sourceRef="c" targetRef="e"/>
  </bpmn:process>
</bpmn:definitions>"""


def start_events_model(names: list[str | None], refs: list[str] | None = None) -> str:
    """One process with a message start event per name (None: a message without a name)."""
    messages = "".join(
        f'<bpmn:message id="m{i}"' + (f' name="{n}"' if n is not None else "") + "/>" for i, n in enumerate(names)
    )
    refs = refs or [f"m{i}" for i in range(len(names))]
    starts = "".join(
        f'<bpmn:startEvent id="s{i}"><bpmn:messageEventDefinition messageRef="{r}"/></bpmn:startEvent>'
        f'<bpmn:sequenceFlow id="f{i}" sourceRef="s{i}" targetRef="e"/>' for i, r in enumerate(refs)
    )
    return f'<bpmn:definitions {DECLARATIONS}>{messages}<bpmn:process id="p" isExecutable="true">{starts}<bpmn:endEvent id="e"/></bpmn:process></bpmn:definitions>'


def test_the_catch_event_of_the_message_events_page_passes():
    assert validate_bpmn(catch_model("= orderId")) == []


@pytest.mark.parametrize("key", ["= orderId", "=orderId", "= paymentId + &quot;-1&quot;", "  = orderId"])
def test_a_correlation_key_expression_passes(key):
    assert validate_bpmn(catch_model(key)) == []


@pytest.mark.parametrize("key", ["orderId", "order-123", "123"])
def test_a_correlation_key_without_the_equals_sign_is_refused(key):
    problems = validate_bpmn(catch_model(key))
    assert len(problems) == 1 and "does not start with '='" in problems[0] and "fixed text" in problems[0]


def test_a_missing_correlation_key_is_still_reported_once_and_not_as_a_fixed_text():
    problems = validate_bpmn(catch_model("").replace('correlationKey=""', ""))
    assert len(problems) == 1 and "has no zeebe:subscription correlationKey" in problems[0]


def test_message_start_events_need_a_correlation_key_free_message_and_unique_names():
    assert validate_bpmn(start_events_model(["order-placed"])) == []
    assert validate_bpmn(start_events_model(["order-placed", "order-changed"])) == []
    problems = validate_bpmn(start_events_model(["order-placed", "order-placed"]))
    assert len(problems) == 1 and "two message start events named 'order-placed'" in problems[0]


def test_a_message_start_event_needs_a_known_message_with_a_name():
    unknown = validate_bpmn(start_events_model(["a"], refs=["nope"]))
    assert len(unknown) == 1 and "unknown message 'nope'" in unknown[0]
    nameless = validate_bpmn(start_events_model([None]))
    assert len(nameless) == 1 and "has no name" in nameless[0]


def test_the_xml_examples_of_the_message_events_page_pass_together():
    """Start, intermediate catch and boundary event, written as the page shows them and joined by flows."""
    source = f"""<bpmn:definitions {DECLARATIONS}>
  <bpmn:message id="Message_0z0aft4" name="order-placed" />
  <bpmn:message id="Message_1iz5qtq" name="money-collected">
    <bpmn:extensionElements><zeebe:subscription correlationKey="= orderId" /></bpmn:extensionElements>
  </bpmn:message>
  <bpmn:process id="p" isExecutable="true">
    <bpmn:startEvent id="order-placed" name="Order placed"><bpmn:messageEventDefinition messageRef="Message_0z0aft4" /></bpmn:startEvent>
    <bpmn:serviceTask id="collect-money"><bpmn:extensionElements><zeebe:taskDefinition type="collect-money" /></bpmn:extensionElements></bpmn:serviceTask>
    <bpmn:intermediateCatchEvent id="money-collected" name="Money collected"><bpmn:messageEventDefinition messageRef="Message_1iz5qtq" /></bpmn:intermediateCatchEvent>
    <bpmn:boundaryEvent id="order-canceled" name="Order Canceled" attachedToRef="collect-money"><bpmn:messageEventDefinition messageRef="Message_1iz5qtq" /></bpmn:boundaryEvent>
    <bpmn:endEvent id="e1"/><bpmn:endEvent id="e2"/>
    <bpmn:sequenceFlow id="f1" sourceRef="order-placed" targetRef="collect-money"/>
    <bpmn:sequenceFlow id="f2" sourceRef="collect-money" targetRef="money-collected"/>
    <bpmn:sequenceFlow id="f3" sourceRef="money-collected" targetRef="e1"/>
    <bpmn:sequenceFlow id="f4" sourceRef="order-canceled" targetRef="e2"/>
  </bpmn:process>
</bpmn:definitions>"""
    assert validate_bpmn(source) == []


# ---------------------------------------------------------------------------------------------------------------
# the model
# ---------------------------------------------------------------------------------------------------------------


def test_the_model_passes_the_structural_validator(capsys):
    assert validate_bpmn(MODEL.read_text(encoding="utf-8")) == []
    assert main([str(MODEL)]) == 0
    assert capsys.readouterr().out.startswith("OK")


def test_the_process_id_is_the_one_the_script_starts():
    assert _process().get("id") == pub.PROCESS_ID == "payment-confirmation"


def test_two_messages_with_the_names_the_script_publishes_and_one_key_per_payment_attempt():
    names = {name: key for name, key in _messages().values()}
    assert names == {pub.CONFIRMED: "= paymentId", pub.FAILED: "= paymentId"}


def test_message_names_do_not_collide_with_the_day_5_model():
    """The same name and key reach every process that waits for them (the messages page), so names stay apart."""
    day5 = {name for name, _ in _messages(DAY5).values()}
    assert day5 and not day5 & {name for name, _ in _messages().values()}


def test_one_event_based_gateway_waits_for_two_messages_and_a_timer():
    nodes = _nodes()
    gateways = [e for e in nodes.values() if _local(e) == "eventBasedGateway"]
    assert len(gateways) == 1
    flows = [f for f in _process().findall("bpmn:sequenceFlow", NS) if f.get("sourceRef") == gateways[0].get("id")]
    kinds = sorted(_local(nodes[f.get("targetRef")].find("*[@id]", NS)) for f in flows)
    assert kinds == ["messageEventDefinition", "messageEventDefinition", "timerEventDefinition"]
    assert all(_local(nodes[f.get("targetRef")]) == "intermediateCatchEvent" for f in flows)


def test_the_timer_closes_the_window_after_thirty_minutes():
    timer = next(e for e in _nodes().values() if e.find("bpmn:timerEventDefinition", NS) is not None)
    assert timer.find("bpmn:timerEventDefinition/bpmn:timeDuration", NS).text == "PT30M"
    assert seconds("PT30M") == 1800


def test_each_message_event_merges_only_the_variables_it_maps():
    """With no output mapping the whole message payload is merged into the process instance (the page), and a payload
    must not be able to replace the order's own variables."""
    protected = {"orderId", "paymentId", "amount", "currency", "cancelReason"}
    expected = {
        pub.CONFIRMED: {"providerReference", "paidAmount", "paidCurrency"},
        pub.FAILED: {"providerReference", "failureReason"},
    }
    for name, targets in expected.items():
        mappings = _mappings(_event(name), "output")
        assert {t for _, t in mappings} == targets
        assert all(s == f"= {t}" for s, t in mappings)
        assert not {t for _, t in mappings} & protected


def test_what_the_script_publishes_is_what_the_model_maps():
    confirmed = pub.message_request(pub.CONFIRMED, "PAY-1", "PSP-1", amount="1", currency="EUR")[1]
    failed = pub.message_request(pub.FAILED, "PAY-1", "PSP-1", reason="CARD_DECLINED")[1]
    for body in (confirmed, failed):
        sources = {s.removeprefix("= ") for s, _ in _mappings(_event(body["name"]), "output")}
        assert set(body["variables"]) == sources, body["name"]


def test_the_variables_the_script_starts_are_the_ones_the_model_reads():
    assert set(START) == {"orderId", "paymentId", "amount", "currency"}
    condition = next(c for c in _process().iter(f"{{{NS['bpmn']}}}conditionExpression")).text
    read = set(re.findall(r"[A-Za-z_]\w*", condition)) - {"and", "or"}
    mapped = {t for name in (pub.CONFIRMED, pub.FAILED) for _, t in _mappings(_event(name), "output")}
    assert read <= set(START) | mapped
    key = next(iter(_messages().values()))[1]
    assert key.removeprefix("= ") in START


def test_the_gateway_checks_amount_and_currency_and_has_a_default_flow():
    gateway = _nodes()["Gateway_PaidInFull"]
    flows = {f.get("id"): f for f in _process().findall("bpmn:sequenceFlow", NS) if f.get("sourceRef") == gateway.get("id")}
    assert len(flows) == 2 and gateway.get("default") in flows
    condition = next(f for f in flows.values() if f.get("id") != gateway.get("default"))
    assert condition.find("bpmn:conditionExpression", NS).text == "= paidAmount = amount and paidCurrency = currency"


def test_job_types_and_the_two_cancellations():
    jobs = {el.get("id"): _job_type(el) for el in _nodes().values() if _local(el) == "serviceTask"}
    assert set(jobs.values()) == {"request-payment", "cancel-order", "mark-order-paid", "publish-order-paid", "flag-payment-mismatch"}
    day5 = {_job_type(el) for el in _nodes(DAY5).values() if _local(el) == "serviceTask"}
    assert {"request-payment", "cancel-order"} <= day5  # the same job types as the day 5 model, so the same workers
    reasons = {_mappings(el, "input")[0][0] for el in _nodes().values() if _local(el) == "serviceTask" and _job_type(el) == "cancel-order"}
    assert reasons == {'= "PAYMENT_FAILED"', '= "PAYMENT_TIMEOUT"'}


def test_end_events_have_distinct_names_so_history_shows_how_a_payment_ended():
    names = [e.get("name") for e in _nodes().values() if _local(e) == "endEvent"]
    assert len(names) == len(set(names)) == 4 and all(names)


def test_every_node_and_flow_has_diagram_information():
    root = _root()
    shaped = {s.get("bpmnElement") for s in root.iter(f"{{{NS['bpmndi']}}}BPMNShape")}
    edged = {e.get("bpmnElement") for e in root.iter(f"{{{NS['bpmndi']}}}BPMNEdge")}
    process = root.find("bpmn:process", NS)
    assert {el.get("id") for el in process if _local(el) != "sequenceFlow"} == shaped
    assert {el.get("id") for el in process if _local(el) == "sequenceFlow"} == edged
    for shape in root.iter(f"{{{NS['bpmndi']}}}BPMNShape"):
        bounds = shape.find("dc:Bounds", NS)
        assert float(bounds.get("width")) > 0 and float(bounds.get("height")) > 0
    for edge in root.iter(f"{{{NS['bpmndi']}}}BPMNEdge"):
        assert len(edge.findall("di:waypoint", NS)) >= 2


# ---------------------------------------------------------------------------------------------------------------
# the script
# ---------------------------------------------------------------------------------------------------------------


class FakeClient:
    """Stands in for camunda_ops.Client: records the calls and answers or raises what it was given."""

    def __init__(self, answer=None, error: Exception | None = None):
        self.calls, self.answer, self.error = [], answer, error

    def call(self, method, path, payload=None, **kwargs):
        self.calls.append((method, path, payload))
        if self.error:
            raise self.error
        return self.answer


class NoNetwork:
    def call(self, *args, **kwargs):
        raise AssertionError("a dry run must not send anything")


CONFIRM = ["confirmed", "PAY-1001-1", "--provider-reference", "PSP-8841", "--amount", "99.90", "--currency", "EUR"]
FAIL = ["failed", "PAY-1001-1", "--provider-reference", "PSP-8841", "--reason", "CARD_DECLINED"]


def test_a_confirmation_is_published_with_a_buffer_time_and_a_message_id():
    path, body = pub.message_request(pub.CONFIRMED, "PAY-1001-1", "PSP-8841", amount="99.90", currency="EUR")
    assert path == "/messages/publication"
    assert body == {
        "name": "payment-confirmed", "correlationKey": "PAY-1001-1",
        "variables": {"providerReference": "PSP-8841", "paidAmount": 99.9, "paidCurrency": "EUR"},
        "timeToLive": HOUR_MS, "messageId": "payment-confirmed:PSP-8841",
    }


def test_a_failure_is_published_the_same_way():
    path, body = pub.message_request(pub.FAILED, "PAY-1001-1", "PSP-8841", reason="CARD_DECLINED")
    assert path == "/messages/publication"
    assert body["name"] == "payment-failed" and body["messageId"] == "payment-failed:PSP-8841"
    assert body["variables"] == {"providerReference": "PSP-8841", "failureReason": "CARD_DECLINED"}


def test_ttl_and_message_id_can_be_chosen():
    _, body = pub.message_request(pub.CONFIRMED, "K", "R1", amount="5", currency="EUR", ttl_ms=0, message_id="event-77")
    assert body["timeToLive"] == 0 and body["messageId"] == "event-77"


def test_correlate_sends_no_time_to_live_and_no_message_id():
    path, body = pub.message_request(pub.CONFIRMED, "K", "R1", amount="5", currency="EUR", correlate=True)
    assert path == "/messages/correlation" and set(body) == {"name", "correlationKey", "variables"}


@pytest.mark.parametrize("extra", [{"ttl_ms": 0}, {"message_id": "x"}])
def test_correlate_refuses_the_options_the_docs_do_not_list_for_it(extra):
    with pytest.raises(OpsError, match="does not buffer"):
        pub.message_request(pub.CONFIRMED, "K", "R1", amount="5", currency="EUR", correlate=True, **extra)


@pytest.mark.parametrize("text", ["", " PAY-1", "PAY-1 ", "x" * 257])
def test_a_bad_payment_id_is_refused(text):
    with pytest.raises(OpsError):
        pub.payment_id(text)


def test_the_longest_allowed_payment_id_passes():
    assert pub.payment_id("x" * 256) == "x" * 256


@pytest.mark.parametrize("text, number", [("99.90", 99.9), ("100", 100), ("0.05", 0.05), ("1E+3", 1000), ("1499.50", 1499.5)])
def test_amounts_become_json_numbers_without_rounding(text, number):
    value = pub.amount_number(text)
    assert value == number and type(value) is type(number)


@pytest.mark.parametrize("text", ["", "abc", "0", "-5", "NaN", "Infinity", "1e15", "0.1000000000000000055511151231257827"])
def test_impossible_amounts_are_refused(text):
    with pytest.raises(OpsError):
        pub.amount_number(text)


@pytest.mark.parametrize("kwargs", [
    {"currency": "eur"}, {"currency": "EURO"}, {"currency": ""}, {"provider_reference": "has space"},
    {"provider_reference": ""}, {"ttl_ms": -1}, {"ttl_ms": 8 * 24 * HOUR_MS}, {"message_id": "has space"},
])
def test_other_bad_inputs_are_refused(kwargs):
    arguments = {"amount": "5", "currency": "EUR", "provider_reference": "R1", **kwargs}
    reference = arguments.pop("provider_reference")
    with pytest.raises(OpsError):
        pub.message_request(pub.CONFIRMED, "K", reference, **arguments)


def test_a_confirmation_needs_an_amount_and_a_failure_needs_a_reason():
    with pytest.raises(OpsError, match="--amount"):
        pub.message_request(pub.CONFIRMED, "K", "R1")
    with pytest.raises(OpsError, match="--reason"):
        pub.message_request(pub.FAILED, "K", "R1")
    with pytest.raises(OpsError, match="unknown message"):
        pub.message_request("payment-received", "K", "R1")


def test_start_variables_are_checked():
    assert pub.start_variables("ORD-1", "PAY-1", "10", "EUR") == {"orderId": "ORD-1", "paymentId": "PAY-1", "amount": 10, "currency": "EUR"}
    for bad in (("bad id", "PAY-1", "10", "EUR"), ("O", "", "10", "EUR"), ("O", "P", "0", "EUR"), ("O", "P", "10", "eur")):
        with pytest.raises(OpsError):
            pub.start_variables(*bad)


def test_a_dry_run_shows_the_request_and_sends_nothing(capsys):
    assert pub.main([*CONFIRM, "--dry-run"], env={}, client=NoNetwork()) == 0
    out = capsys.readouterr().out
    assert out.startswith("dry run, nothing sent. Would POST http://localhost:8080/v2/messages/publication")
    assert json.loads(out.split("with:\n", 1)[1])["correlationKey"] == "PAY-1001-1"


def test_a_dry_run_uses_the_url_from_the_environment(capsys):
    pub.main([*FAIL, "--dry-run"], env={"CAMUNDA_REST_URL": "https://cluster.example.test/v2"}, client=NoNetwork())
    assert "POST https://cluster.example.test/v2/messages/publication" in capsys.readouterr().out


def test_a_zero_time_to_live_warns_that_nothing_is_buffered(capsys):
    pub.main([*CONFIRM, "--ttl-ms", "0", "--dry-run"], env={}, client=NoNetwork())
    assert "time to live 0 buffers nothing" in capsys.readouterr().err


def test_sending_makes_exactly_one_post_and_prints_the_answer(capsys):
    client = FakeClient({"tenantId": "<default>", "messageKey": "2251799813683467"})
    assert pub.main(CONFIRM, env={}, client=client) == 0
    assert [(m, p) for m, p, _ in client.calls] == [("POST", "/messages/publication")]
    assert json.loads(capsys.readouterr().out)["messageKey"] == "2251799813683467"


def test_start_posts_the_process_id_and_the_variables():
    client = FakeClient({"processInstanceKey": "1"})
    assert pub.main(["start", "PAY-1001-1", "--order-id", "ORD-1001", "--amount", "99.90", "--currency", "EUR"], env={}, client=client) == 0
    assert client.calls == [("POST", "/process-instances", {"processDefinitionId": "payment-confirmation", "variables": START})]


def test_correlate_answers_with_exit_code_2_when_nothing_was_waiting(capsys):
    client = FakeClient(error=OpsError("POST http://x/v2/messages/correlation -> HTTP 404 Not Found: no subscription"))
    assert pub.main([*CONFIRM, "--correlate"], env={}, client=client) == 2
    assert "not correlated" in capsys.readouterr().err


def test_a_404_from_publish_is_an_ordinary_error(capsys):
    client = FakeClient(error=OpsError("POST http://x/v2/messages/publication -> HTTP 404 Not Found"))
    assert pub.main(CONFIRM, env={}, client=client) == 1
    assert "error:" in capsys.readouterr().err


def test_other_errors_exit_with_1_and_say_what_happened(capsys):
    assert pub.main(CONFIRM, env={}, client=FakeClient(error=OpsError("cannot reach http://x: refused"))) == 1
    assert "cannot reach" in capsys.readouterr().err
    assert pub.main(["confirmed", "", "--provider-reference", "R", "--amount", "5", "--currency", "EUR"], env={}, client=NoNetwork()) == 1


class FakeCluster:
    """A loopback HTTP server that records requests. It is not Camunda: it shows what the real client sends."""

    def __init__(self):
        self.requests: list[dict] = []
        cluster = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                cluster.requests.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(self.rfile.read(length))})
                body = b'{"tenantId": "<default>", "messageKey": "1"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v2"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()


def test_the_real_client_sends_one_json_post_to_the_publication_path():
    cluster = FakeCluster()
    try:
        assert pub.main(CONFIRM, env={"CAMUNDA_REST_URL": cluster.url}) == 0
    finally:
        cluster.server.shutdown()
        cluster.server.server_close()
    (request,) = cluster.requests
    assert request["path"] == "/v2/messages/publication"
    assert request["headers"]["Content-Type"] == "application/json" and "Authorization" not in request["headers"]
    assert request["body"] == pub.message_request(pub.CONFIRMED, "PAY-1001-1", "PSP-8841", amount="99.90", currency="EUR")[1]


# ---------------------------------------------------------------------------------------------------------------
# a stand-in for message correlation, and a walk through the model
# ---------------------------------------------------------------------------------------------------------------


class Incident(Exception):
    pass


def seconds(duration: str) -> int:
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration)
    assert match and any(match.groups()), duration
    hours, minutes, secs = (int(g or 0) for g in match.groups())
    return hours * 3600 + minutes * 60 + secs


@dataclass
class Subscription:
    walk: "Walk"
    event_id: str
    name: str
    key: object


class Broker:
    """Message subscriptions, a buffer with a time to live, message ids, and timers, on a clock counted in seconds."""

    def __init__(self, keep_after_correlation: bool = True):
        self.now = 0.0
        self.buffer: list[dict] = []
        self.subscriptions: list[Subscription] = []
        self.timers: list[tuple[float, "Walk", str]] = []
        self.keep = keep_after_correlation

    def _purge(self) -> None:
        self.buffer = [m for m in self.buffer if m["expires"] > self.now]

    def publish(self, name, key, variables=None, *, ttl_ms=0, message_id=None) -> str:
        """REJECTED, CORRELATED, BUFFERED or DISCARDED."""
        self._purge()
        if message_id is not None and any((m["name"], m["key"], m["id"]) == (name, key, message_id) for m in self.buffer):
            return "REJECTED"
        message = {"name": name, "key": key, "id": message_id, "variables": dict(variables or {}),
                   "expires": self.now + ttl_ms / 1000, "processes": set()}
        delivered = False
        for sub in list(self.subscriptions):
            if sub not in self.subscriptions or (sub.name, sub.key) != (name, key) or sub.walk.process_id in message["processes"]:
                continue
            message["processes"].add(sub.walk.process_id)  # correlated once per process
            sub.walk.on_message(sub.event_id, message["variables"])
            delivered = True
        if ttl_ms > 0 and (self.keep or not delivered):
            self.buffer.append(message)
        return "CORRELATED" if delivered else "BUFFERED" if ttl_ms > 0 else "DISCARDED"

    def subscribe(self, sub: Subscription) -> None:
        self._purge()
        self.subscriptions.append(sub)
        for message in list(self.buffer):  # first published first
            if (message["name"], message["key"]) == (sub.name, sub.key) and sub.walk.process_id not in message["processes"]:
                message["processes"].add(sub.walk.process_id)
                sub.walk.on_message(sub.event_id, message["variables"])
                return

    def close(self, walk: "Walk") -> None:
        self.subscriptions = [s for s in self.subscriptions if s.walk is not walk]
        self.timers = [t for t in self.timers if t[1] is not walk]

    def advance(self, secs: float) -> None:
        target = self.now + secs
        while True:
            due = sorted((t for t in self.timers if t[0] <= target), key=lambda t: t[0])
            if not due:
                break
            at, walk, event_id = due[0]
            self.timers.remove(due[0])
            self.now = at
            self._purge()
            walk.on_timer(event_id)
        self.now = target
        self._purge()


class Walk:
    """One process instance of the model, run the way the pages describe it. Jobs wait until the test completes them."""

    def __init__(self, broker: Broker, variables: dict, *, output_mappings: bool = True):
        self.process = _process()
        self.nodes = _nodes()
        self.flows = self.process.findall("bpmn:sequenceFlow", NS)
        self.messages = _messages()
        self.process_id = self.process.get("id")
        self.broker, self.use_mappings = broker, output_mappings
        self.scope = Scope(dict(variables))
        self.visited: list[str] = []
        self.jobs: list[tuple[str, dict]] = []
        self.pending = None
        self.waiting = False
        self.end: str | None = None
        self._enter(next(i for i, n in self.nodes.items() if _local(n) == "startEvent"))

    def _out(self, node_id: str) -> list[ET.Element]:
        return [f for f in self.flows if f.get("sourceRef") == node_id]

    def _next(self, node_id: str) -> str:
        (flow,) = self._out(node_id)
        return flow.get("targetRef")

    def _enter(self, node_id: str) -> None:
        while True:
            node = self.nodes[node_id]
            kind = _local(node)
            self.visited.append(node_id)
            if kind == "startEvent":
                node_id = self._next(node_id)
            elif kind == "serviceTask":
                self.pending = (node_id, _job_type(node), apply_input_mappings(self.scope, _mappings(node, "input")))
                return
            elif kind == "eventBasedGateway":
                self._wait(node_id)
                return
            elif kind == "exclusiveGateway":
                node_id = self._decide(node)
            elif kind == "endEvent":
                self.end = node.get("name")
                return
            else:
                raise AssertionError(kind)

    def _decide(self, gateway: ET.Element) -> str:
        for flow in self._out(gateway.get("id")):
            condition = flow.find("bpmn:conditionExpression", NS)
            if condition is not None and evaluate(condition.text.strip(), self.scope.visible()) is True:
                return flow.get("targetRef")
        return next(f.get("targetRef") for f in self._out(gateway.get("id")) if f.get("id") == gateway.get("default"))

    def _wait(self, gateway_id: str) -> None:
        """Entering the gateway opens one subscription or timer per outgoing flow; the key is evaluated now and never again."""
        self.waiting = True
        subscriptions = []
        for flow in self._out(gateway_id):
            event_id = flow.get("targetRef")
            event = self.nodes[event_id]
            definition = event.find("bpmn:messageEventDefinition", NS)
            if definition is not None:
                name, expression = self.messages[definition.get("messageRef")]
                key = evaluate(expression, self.scope.visible())
                if isinstance(key, bool) or not isinstance(key, (str, int, float)):
                    raise Incident(f"the correlation key of '{name}' did not give a string or a number: {key!r}")
                subscriptions.append(Subscription(self, event_id, name, key))
            else:
                duration = event.find("bpmn:timerEventDefinition/bpmn:timeDuration", NS).text
                self.broker.timers.append((self.broker.now + seconds(duration), self, event_id))
        for sub in subscriptions:
            if not self.waiting:
                break  # an earlier subscription already took a buffered message
            self.broker.subscribe(sub)

    def on_message(self, event_id: str, variables: dict) -> None:
        if not self.waiting:
            return
        self.waiting = False
        self.broker.close(self)
        self.visited.append(event_id)
        mappings = _mappings(self.nodes[event_id], "output") if self.use_mappings else None
        complete_job(self.scope.child(), dict(variables), mappings or None)  # same merge rules as a job result
        self._enter(self._next(event_id))

    def on_timer(self, event_id: str) -> None:
        if not self.waiting:
            return
        self.waiting = False
        self.broker.close(self)
        self.visited.append(event_id)
        self._enter(self._next(event_id))

    def finish_job(self, result: dict | None = None) -> None:
        node_id, job_type, scope = self.pending
        self.jobs.append((job_type, dict(scope.variables)))
        complete_job(scope, result or {}, _mappings(self.nodes[node_id], "output") or None)
        self.pending = None
        self._enter(self._next(node_id))

    def finish_all_jobs(self) -> None:
        while self.pending:
            self.finish_job()

    @property
    def variables(self) -> dict:
        return self.scope.variables


def publish(broker: Broker, body: dict) -> str:
    return broker.publish(body["name"], body["correlationKey"], body["variables"], ttl_ms=body.get("timeToLive", 0), message_id=body.get("messageId"))


def confirmed(payment="PAY-1001-1", amount="99.90", currency="EUR", reference="PSP-8841", **request) -> dict:
    return pub.message_request(pub.CONFIRMED, payment, reference, amount=amount, currency=currency, **request)[1]


def failed(payment="PAY-1001-1", reference="PSP-8841", **request) -> dict:
    return pub.message_request(pub.FAILED, payment, reference, reason="CARD_DECLINED", **request)[1]


def waiting_at_the_gateway(broker: Broker, variables: dict = START, **kwargs) -> Walk:
    walk = Walk(broker, variables, **kwargs)
    assert walk.pending[1] == "request-payment"
    walk.finish_job()
    assert walk.waiting
    return walk


def test_the_instance_waits_at_the_gateway_with_two_subscriptions_and_a_timer():
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    assert sorted((s.name, s.key) for s in broker.subscriptions) == [("payment-confirmed", "PAY-1001-1"), ("payment-failed", "PAY-1001-1")]
    assert [t[0] for t in broker.timers] == [1800]


def test_a_confirmation_for_the_right_amount_ends_in_order_paid():
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    assert publish(broker, confirmed(ttl_ms=0)) == "CORRELATED"
    walk.finish_all_jobs()
    assert walk.end == "Order paid"
    assert [job for job, _ in walk.jobs] == ["request-payment", "mark-order-paid", "publish-order-paid"]
    assert walk.variables["providerReference"] == "PSP-8841" and walk.variables["paidAmount"] == 99.9
    assert not broker.subscriptions and not broker.timers  # the other subscriptions and the timer are gone


@pytest.mark.parametrize("amount, currency", [("99.89", "EUR"), ("100", "EUR"), ("99.90", "USD")])
def test_a_confirmation_for_another_amount_or_currency_is_flagged_not_paid(amount, currency):
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    publish(broker, confirmed(amount=amount, currency=currency))
    walk.finish_all_jobs()
    assert walk.end == "Flagged: paid amount differs"
    assert [job for job, _ in walk.jobs] == ["request-payment", "flag-payment-mismatch"]


def test_a_failure_cancels_the_order_with_the_reason_in_a_local_variable():
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    assert publish(broker, failed()) == "CORRELATED"
    walk.finish_all_jobs()
    assert walk.end == "Cancelled: payment failed"
    assert walk.jobs[-1] == ("cancel-order", {"cancelReason": "PAYMENT_FAILED"})
    assert "cancelReason" not in walk.variables  # local to the task, never in the process instance
    assert walk.variables["failureReason"] == "CARD_DECLINED"


def test_the_timer_wins_when_nothing_arrives_in_thirty_minutes():
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    broker.advance(1799)
    assert walk.waiting
    broker.advance(1)
    walk.finish_all_jobs()
    assert walk.end == "Cancelled: payment timed out"
    assert walk.jobs[-1] == ("cancel-order", {"cancelReason": "PAYMENT_TIMEOUT"})
    assert not broker.subscriptions


def test_the_first_event_wins_and_the_others_can_no_longer_happen():
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    publish(broker, failed())
    assert publish(broker, confirmed(ttl_ms=0)) == "DISCARDED"  # nobody is subscribed any more
    broker.advance(3600)
    walk.finish_all_jobs()
    assert walk.end == "Cancelled: payment failed"


def test_a_message_that_arrives_before_the_gateway_is_found_in_the_buffer():
    """The provider can answer while request-payment is still running: with a time to live the answer is kept."""
    broker = Broker()
    walk = Walk(broker, START)
    assert walk.pending[1] == "request-payment" and not broker.subscriptions
    assert publish(broker, confirmed()) == "BUFFERED"
    walk.finish_job()
    assert walk.waiting is False  # the subscription took the buffered message at once
    walk.finish_all_jobs()
    assert walk.end == "Order paid" and not broker.timers


def test_with_a_time_to_live_of_zero_that_early_answer_is_lost_and_a_paid_order_is_cancelled():
    broker = Broker()
    walk = Walk(broker, START)
    assert publish(broker, confirmed(ttl_ms=0)) == "DISCARDED"
    walk.finish_job()
    broker.advance(1800)
    walk.finish_all_jobs()
    assert walk.end == "Cancelled: payment timed out"


def test_a_buffered_message_expires_after_its_time_to_live():
    broker = Broker()
    walk = Walk(broker, START)
    assert publish(broker, confirmed(ttl_ms=60_000)) == "BUFFERED"
    broker.advance(61)
    walk.finish_job()
    assert walk.waiting  # the message is gone
    assert not broker.buffer


def test_a_confirmation_after_the_timeout_finds_nobody_and_the_order_stays_cancelled():
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    broker.advance(1800)
    walk.finish_all_jobs()
    broker.advance(900)
    assert publish(broker, confirmed()) == "BUFFERED"  # accepted by the cluster, correlated to nothing
    broker.advance(HOUR_MS / 1000)
    assert walk.end == "Cancelled: payment timed out" and not broker.buffer
    assert walk.visited.count("Task_MarkPaid") == 0  # money arrived for an order that was already cancelled


def test_a_confirmation_for_another_payment_is_not_correlated():
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    assert publish(broker, confirmed(payment="PAY-2002-1", ttl_ms=0)) == "DISCARDED"
    assert walk.waiting


def test_two_instances_each_get_only_their_own_confirmation():
    broker = Broker()
    first = waiting_at_the_gateway(broker)
    second = waiting_at_the_gateway(broker, pub.start_variables("ORD-2002", "PAY-2002-1", "10", "EUR"))
    publish(broker, confirmed(payment="PAY-2002-1", amount="10"))
    assert first.waiting and not second.waiting
    second.finish_all_jobs()
    assert second.end == "Order paid" and first.waiting


@pytest.mark.parametrize("keep", [True, False])
def test_a_repeated_delivery_never_changes_the_outcome(keep):
    """With a message id the second delivery is rejected while the first is buffered (my reading: a correlated message
    stays buffered). Without a message id it is accepted but cannot be correlated again to the same process."""
    broker = Broker(keep_after_correlation=keep)
    walk = waiting_at_the_gateway(broker)
    assert publish(broker, confirmed()) == "CORRELATED"
    repeat = publish(broker, confirmed())
    assert repeat == ("REJECTED" if keep else "BUFFERED")
    walk.finish_all_jobs()
    assert walk.end == "Order paid" and walk.jobs.count(("mark-order-paid", {})) == 1


@pytest.mark.parametrize("keep", [True, False])
def test_without_a_message_id_a_repeat_is_accepted_but_not_correlated_again(keep):
    broker = Broker(keep_after_correlation=keep)
    walk = waiting_at_the_gateway(broker)
    body = confirmed()
    body.pop("messageId")
    assert publish(broker, body) == "CORRELATED"
    assert publish(broker, body) == "BUFFERED"
    walk.finish_all_jobs()
    assert [job for job, _ in walk.jobs].count("mark-order-paid") == 1


def test_the_message_id_is_the_providers_reference_so_a_redelivered_webhook_is_the_same_message():
    assert confirmed()["messageId"] == confirmed()["messageId"] == "payment-confirmed:PSP-8841"
    assert confirmed(reference="PSP-9999")["messageId"] != confirmed()["messageId"]
    assert failed()["messageId"] != confirmed()["messageId"]


EXTRA = {"amount": 1, "orderId": "SOMEONE-ELSE", "currency": "USD"}


def test_extra_variables_in_a_message_cannot_replace_the_orders_own_variables():
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    body = confirmed(amount="1")
    body["variables"] |= EXTRA
    publish(broker, body)
    assert walk.variables["amount"] == 99.9 and walk.variables["orderId"] == "ORD-1001" and walk.variables["currency"] == "EUR"
    walk.finish_all_jobs()
    assert walk.end == "Flagged: paid amount differs"


def test_without_the_output_mapping_the_same_message_makes_a_wrong_payment_look_right():
    """The page: by default all message variables are merged into the process instance."""
    broker = Broker()
    walk = waiting_at_the_gateway(broker, output_mappings=False)
    body = confirmed(amount="1")
    body["variables"] |= {"amount": 1, "currency": "EUR"}
    publish(broker, body)
    assert walk.variables["amount"] == 1  # the order's amount was replaced by the message
    walk.finish_all_jobs()
    assert walk.end == "Order paid"


@pytest.mark.parametrize("key", [None, True, ["PAY-1"], {"id": "PAY-1"}])
def test_a_correlation_key_that_is_not_a_string_or_a_number_is_an_incident(key):
    broker = Broker()
    walk = Walk(broker, {**START, "paymentId": key})
    with pytest.raises(Incident):
        walk.finish_job()


def test_a_missing_payment_id_is_an_incident():
    walk = Walk(Broker(), {k: v for k, v in START.items() if k != "paymentId"})
    with pytest.raises(Incident):
        walk.finish_job()


@pytest.mark.parametrize("key", ["PAY-1", 1001])
def test_a_string_or_a_number_is_accepted_as_the_key(key):
    walk = Walk(Broker(), {**START, "paymentId": key})
    walk.finish_job()
    assert walk.waiting


def test_the_key_is_read_once_when_the_gateway_is_entered_and_not_again():
    """The messages page: a subscription is not updated when the variable changes afterwards."""
    broker = Broker()
    walk = waiting_at_the_gateway(broker)
    walk.variables["paymentId"] = "PAY-CHANGED"
    assert publish(broker, confirmed(payment="PAY-CHANGED", ttl_ms=0)) == "DISCARDED"
    assert publish(broker, confirmed()) == "CORRELATED"
