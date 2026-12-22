"""Day 26: the order cancellation and refund models, the new compensation and escalation rules of the validator, the
cancel-order script, and a stand-in walk through compensation.

The walk is NOT the Camunda engine. It follows the models' own settings (error codes, associations, job types,
mappings, gateway conditions) and the rules of the 8.10 pages on compensation events, the compensation handler,
error events, escalation events, event subprocesses and call activities, as I read them:

- a compensation throw event invokes the handlers of all COMPLETED activities of its scope, nested completed
  embedded subprocesses included; handlers of active or terminated activities are not invoked;
- inside an event subprocess it broadcasts in the outer scope of the event subprocess;
- an interrupting event subprocess terminates the active activities of its scope;
- an error travels from the throwing element up through the scopes (and call activities) to the first matching
  catch event, and an uncaught one is an incident;
- an escalation is caught by a boundary event on an enclosing activity, and the throwing path continues;
- a call activity as compensation handler starts a child instance with the variables its input mappings give it.

Things the pages do not say are marked "my reading". The walk runs handlers one after the other (the page says
"all at once without any specific order"), so the tests compare the SET of handlers that ran, never their order.

This file is copied into Day-26/tests with the MODELS line pointing at that folder, so keep it free of other
repo-only paths.
"""

import json
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import cancel_order as co
from camunda_ops import OpsError
from feel_subset import evaluate
from validate_bpmn import main, validate_bpmn

MODELS = Path(__file__).resolve().parents[1]
ORDER = MODELS / "day26_order_cancellation.bpmn"
REFUND = MODELS / "day26_payment_refund.bpmn"
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}
BPMN = NS["bpmn"]
START = {"orderId": "ORD-1001", "paymentId": "PAY-1001-1", "amount": 99.9, "currency": "EUR"}


def _local(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _root(path: Path = ORDER) -> ET.Element:
    return ET.parse(path).getroot()


def _process(path: Path = ORDER) -> ET.Element:
    return _root(path).find("bpmn:process", NS)


def _by_id(path: Path = ORDER) -> dict[str, ET.Element]:
    return {el.get("id"): el for el in _root(path).iter() if el.get("id")}


def _job_type(el: ET.Element) -> str:
    return el.find("bpmn:extensionElements/zeebe:taskDefinition", NS).get("type")


def _codes(path: Path, kind: str) -> dict[str, str]:
    attribute = "errorCode" if kind == "error" else "escalationCode"
    return {e.get("id"): e.get(attribute) for e in _root(path).findall(f"bpmn:{kind}", NS)}


# ---------------------------------------------------------------------------------------------------------------
# the validator: compensation and escalation rules, with small broken models
# ---------------------------------------------------------------------------------------------------------------


def model(body: str) -> str:
    return f'<bpmn:definitions xmlns:bpmn="{BPMN}"><bpmn:process id="p" isExecutable="true">{body}</bpmn:process></bpmn:definitions>'


COMP = (
    '<bpmn:boundaryEvent id="comp" attachedToRef="a"><bpmn:compensateEventDefinition/></bpmn:boundaryEvent>'
    '<bpmn:serviceTask id="undo" isForCompensation="true"/>'
    '<bpmn:association id="assoc" associationDirection="One" sourceRef="comp" targetRef="undo"/>'
)
FLOW = (
    '<bpmn:startEvent id="s"/><bpmn:serviceTask id="a"/>{throw}<bpmn:endEvent id="e"/>'
    '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="a"/>'
    '<bpmn:sequenceFlow id="f2" sourceRef="a" targetRef="t"/><bpmn:sequenceFlow id="f3" sourceRef="t" targetRef="e"/>'
)
THROW = '<bpmn:intermediateThrowEvent id="t"><bpmn:compensateEventDefinition{ref}/></bpmn:intermediateThrowEvent>'


def compensating(extra: str = "", ref: str = "", comp: str = COMP) -> str:
    return model(FLOW.format(throw=THROW.format(ref=ref)) + comp + extra)


def test_a_compensation_boundary_event_with_its_handler_and_a_broadcast_passes():
    assert validate_bpmn(compensating()) == []


def test_the_xml_examples_of_the_compensation_pages_pass_together():
    """The throw event with an activityRef (events page) and the marked service task (handler page)."""
    xml = (
        '<bpmn:startEvent id="s"/><bpmn:serviceTask id="Task_A"/>'
        '<bpmn:intermediateThrowEvent id="CompensationThrowEvent">'
        '<bpmn:incoming>f2</bpmn:incoming><bpmn:outgoing>f3</bpmn:outgoing>'
        '<bpmn:compensateEventDefinition id="CompensateEventDefinition_1afu1vn" activityRef="Task_A" />'
        '</bpmn:intermediateThrowEvent><bpmn:endEvent id="e"/>'
        '<bpmn:boundaryEvent id="comp" attachedToRef="Task_A"><bpmn:compensateEventDefinition/></bpmn:boundaryEvent>'
        '<bpmn:serviceTask id="undo-A" name="undo A" isForCompensation="true">'
        '<bpmn:extensionElements><zeebe:taskDefinition xmlns:zeebe="http://camunda.org/schema/zeebe/1.0" type="undo-A" />'
        "</bpmn:extensionElements></bpmn:serviceTask>"
        '<bpmn:association id="assoc" associationDirection="One" sourceRef="comp" targetRef="undo-A"/>'
        '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="Task_A"/>'
        '<bpmn:sequenceFlow id="f2" sourceRef="Task_A" targetRef="CompensationThrowEvent"/>'
        '<bpmn:sequenceFlow id="f3" sourceRef="CompensationThrowEvent" targetRef="e"/>'
    )
    assert validate_bpmn(model(xml)) == []


@pytest.mark.parametrize("comp, needle", [
    (COMP.replace('<bpmn:association id="assoc" associationDirection="One" sourceRef="comp" targetRef="undo"/>', ""),
     "needs exactly one association to its handler, it has 0"),
    (COMP + '<bpmn:serviceTask id="undo2" isForCompensation="true"/>'
     '<bpmn:association id="assoc2" associationDirection="One" sourceRef="comp" targetRef="undo2"/>',
     "needs exactly one association to its handler, it has 2"),
    (COMP.replace('<bpmn:serviceTask id="undo" isForCompensation="true"/>', '<bpmn:serviceTask id="undo"/>'),
     "must end at an activity with isForCompensation"),
    (COMP.replace('targetRef="undo"/>', 'targetRef="nowhere"/>'), "must end at an activity with isForCompensation"),
])
def test_a_boundary_event_must_point_at_exactly_one_marked_handler(comp, needle):
    problems = validate_bpmn(compensating(comp=comp))
    assert any(needle in p for p in problems), problems


def test_a_marked_activity_nobody_points_at_is_reported():
    problems = validate_bpmn(compensating(extra='<bpmn:serviceTask id="orphan" isForCompensation="true"/>'))
    assert any("handler 'orphan' must be the target of exactly one association" in p for p in problems), problems


def test_a_handler_cannot_have_two_boundary_events_pointing_at_it():
    twin = ('<bpmn:serviceTask id="b"/><bpmn:boundaryEvent id="comp2" attachedToRef="b"><bpmn:compensateEventDefinition/></bpmn:boundaryEvent>'
            '<bpmn:association id="assoc2" associationDirection="One" sourceRef="comp2" targetRef="undo"/>'
            '<bpmn:sequenceFlow id="f4" sourceRef="a" targetRef="b"/>')
    problems = validate_bpmn(compensating(extra=twin))
    assert any("handler 'undo' must be the target of exactly one association" in p and "of 2" in p for p in problems), problems


def test_a_handler_must_not_be_part_of_the_normal_flow():
    problems = validate_bpmn(compensating(extra='<bpmn:sequenceFlow id="f4" sourceRef="undo" targetRef="e"/>'))
    assert any("handler 'undo' must not have sequence flows" in p for p in problems), problems


def test_a_compensation_boundary_event_must_not_have_an_outgoing_flow():
    problems = validate_bpmn(compensating(extra='<bpmn:sequenceFlow id="f4" sourceRef="comp" targetRef="e"/>'))
    assert any("'comp' must not have an outgoing sequence flow" in p for p in problems), problems


def test_an_activity_has_one_compensation_boundary_event():
    second = ('<bpmn:boundaryEvent id="comp2" attachedToRef="a"><bpmn:compensateEventDefinition/></bpmn:boundaryEvent>'
              '<bpmn:serviceTask id="undo2" isForCompensation="true"/>'
              '<bpmn:association id="assoc2" associationDirection="One" sourceRef="comp2" targetRef="undo2"/>')
    problems = validate_bpmn(compensating(extra=second))
    assert any("activity 'a' has 2 compensation boundary events" in p for p in problems), problems


def test_only_activities_can_be_handlers():
    problems = validate_bpmn(compensating(extra='<bpmn:exclusiveGateway id="g" isForCompensation="true"/>'))
    assert any("'g' has isForCompensation but is not an activity" in p for p in problems), problems


def test_a_compensation_throw_event_is_part_of_the_flow():
    """A compensation boundary event has no outgoing flow, a throw event must have one. This used to pass."""
    body = FLOW.format(throw=THROW.format(ref="")).replace('<bpmn:sequenceFlow id="f3" sourceRef="t" targetRef="e"/>', "")
    problems = validate_bpmn(model(body + COMP))
    assert any("'t' (intermediateThrowEvent) has no outgoing flow" in p for p in problems), problems


def test_a_compensation_end_event_needs_nothing_after_it():
    body = ('<bpmn:startEvent id="s"/><bpmn:serviceTask id="a"/><bpmn:endEvent id="e"><bpmn:compensateEventDefinition/></bpmn:endEvent>'
            '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="a"/><bpmn:sequenceFlow id="f2" sourceRef="a" targetRef="e"/>')
    assert validate_bpmn(model(body + COMP)) == []


@pytest.mark.parametrize("ref, needle", [
    (' activityRef="a"', None),
    (' activityRef="ghost"', "refers to unknown activity 'ghost'"),
    (' activityRef="other"', "which has no compensation boundary event"),
])
def test_activity_ref_must_name_a_compensable_activity(ref, needle):
    # `other` is wired into the flow so that the only thing that can be wrong is the reference
    other = ('<bpmn:serviceTask id="other"/><bpmn:sequenceFlow id="f4" sourceRef="a" targetRef="other"/>'
             '<bpmn:sequenceFlow id="f5" sourceRef="other" targetRef="e"/>')
    problems = validate_bpmn(compensating(extra=other, ref=ref))
    if needle is None:
        assert problems == []
    else:
        assert any(needle in p for p in problems), problems


def test_activity_ref_must_be_in_the_same_scope_as_the_throw_event():
    body = (
        '<bpmn:startEvent id="s"/><bpmn:subProcess id="sub"><bpmn:startEvent id="ss"/><bpmn:serviceTask id="a"/>'
        '<bpmn:endEvent id="se"/><bpmn:sequenceFlow id="g1" sourceRef="ss" targetRef="a"/>'
        '<bpmn:sequenceFlow id="g2" sourceRef="a" targetRef="se"/>'
        '<bpmn:boundaryEvent id="comp" attachedToRef="a"><bpmn:compensateEventDefinition/></bpmn:boundaryEvent>'
        '<bpmn:serviceTask id="undo" isForCompensation="true"/>'
        '<bpmn:association id="assoc" associationDirection="One" sourceRef="comp" targetRef="undo"/></bpmn:subProcess>'
        '<bpmn:intermediateThrowEvent id="t"><bpmn:compensateEventDefinition activityRef="a"/></bpmn:intermediateThrowEvent>'
        '<bpmn:endEvent id="e"/><bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="sub"/>'
        '<bpmn:sequenceFlow id="f2" sourceRef="sub" targetRef="t"/><bpmn:sequenceFlow id="f3" sourceRef="t" targetRef="e"/>'
    )
    problems = validate_bpmn(model(body))
    assert any("'t' refers to 'a', which is not in the same scope" in p for p in problems), problems
    # without the activityRef the broadcast reaches into the completed embedded subprocess, as the events page says
    assert validate_bpmn(model(body.replace(' activityRef="a"', ""))) == []


def test_a_broadcast_into_a_scope_with_nothing_to_undo_is_reported():
    body = (
        '<bpmn:startEvent id="s"/><bpmn:serviceTask id="a"/><bpmn:intermediateThrowEvent id="t">'
        "<bpmn:compensateEventDefinition/></bpmn:intermediateThrowEvent><bpmn:endEvent id="'"e"'"/>"
        '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="a"/><bpmn:sequenceFlow id="f2" sourceRef="a" targetRef="t"/>'
        '<bpmn:sequenceFlow id="f3" sourceRef="t" targetRef="e"/>'
    )
    problems = validate_bpmn(model(body))
    assert any("'t' broadcasts in a scope with no compensation boundary event" in p for p in problems), problems


def test_a_throw_event_in_an_event_subprocess_broadcasts_in_the_scope_around_it():
    """The events page: an event subprocess can broadcast 'within the outer scope of the event subprocess'."""
    body = (
        '<bpmn:startEvent id="s"/><bpmn:serviceTask id="a"/><bpmn:endEvent id="e"/>'
        '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="a"/><bpmn:sequenceFlow id="f2" sourceRef="a" targetRef="e"/>'
        '<bpmn:subProcess id="ev" triggeredByEvent="true"><bpmn:startEvent id="es"><bpmn:signalEventDefinition signalRef="sig"/></bpmn:startEvent>'
        '<bpmn:intermediateThrowEvent id="t"><bpmn:compensateEventDefinition/></bpmn:intermediateThrowEvent><bpmn:endEvent id="ee"/>'
        '<bpmn:sequenceFlow id="g1" sourceRef="es" targetRef="t"/><bpmn:sequenceFlow id="g2" sourceRef="t" targetRef="ee"/></bpmn:subProcess>'
    )
    xml = f'<bpmn:definitions xmlns:bpmn="{BPMN}"><bpmn:signal id="sig" name="stop"/><bpmn:process id="p" isExecutable="true">{body}{COMP}</bpmn:process></bpmn:definitions>'
    assert validate_bpmn(xml) == []
    nothing = xml.replace(COMP, "")
    assert any("'t' broadcasts in a scope with no compensation boundary event" in p for p in validate_bpmn(nothing))


ESCALATION = (
    '<bpmn:definitions xmlns:bpmn="{ns}"><bpmn:escalation id="esc" name="Late" escalationCode="LATE"/>'
    '<bpmn:process id="p" isExecutable="true"><bpmn:startEvent id="s"/>'
    '<bpmn:subProcess id="sub"><bpmn:startEvent id="ss"/><bpmn:intermediateThrowEvent id="t"><bpmn:escalationEventDefinition escalationRef="esc"/>'
    '</bpmn:intermediateThrowEvent><bpmn:endEvent id="se"/><bpmn:sequenceFlow id="g1" sourceRef="ss" targetRef="t"/>'
    '<bpmn:sequenceFlow id="g2" sourceRef="t" targetRef="se"/></bpmn:subProcess><bpmn:endEvent id="e"/>'
    '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="sub"/><bpmn:sequenceFlow id="f2" sourceRef="sub" targetRef="e"/>'
    "{catch}</bpmn:process></bpmn:definitions>"
)
CATCH = ('<bpmn:boundaryEvent id="b" cancelActivity="false" attachedToRef="sub"><bpmn:escalationEventDefinition escalationRef="{ref}"/>'
         '</bpmn:boundaryEvent><bpmn:endEvent id="be"/><bpmn:sequenceFlow id="f3" sourceRef="b" targetRef="be"/>')


def escalation(catch: str) -> str:
    return ESCALATION.format(ns=BPMN, catch=catch)


def test_an_escalation_that_is_caught_passes():
    assert validate_bpmn(escalation(CATCH.format(ref="esc"))) == []


def test_an_escalation_nobody_catches_is_reported_because_the_engine_stays_silent():
    problems = validate_bpmn(escalation(""))
    assert any("escalation 'LATE' thrown by 't' is not caught anywhere in process 'p'" in p for p in problems), problems


def test_a_misspelt_escalation_code_is_reported():
    other = '<bpmn:escalation id="esc2" name="Lat" escalationCode="LAT"/>'
    xml = escalation(CATCH.format(ref="esc2")).replace("<bpmn:process", other + "<bpmn:process", 1)
    problems = validate_bpmn(xml)
    assert any("escalation 'LATE'" in p for p in problems), problems


def test_a_catch_all_and_an_event_subprocess_start_event_both_catch():
    catch_all = CATCH.replace(' escalationRef="{ref}"', "").format()
    assert validate_bpmn(escalation(catch_all)) == []
    sub = ('<bpmn:subProcess id="ev" triggeredByEvent="true"><bpmn:startEvent id="es"><bpmn:escalationEventDefinition escalationRef="esc"/>'
           '</bpmn:startEvent><bpmn:endEvent id="ee"/><bpmn:sequenceFlow id="h1" sourceRef="es" targetRef="ee"/></bpmn:subProcess>')
    assert validate_bpmn(escalation(sub)) == []


def test_a_throw_event_whose_code_is_an_expression_is_not_checked():
    xml = escalation("").replace('escalationCode="LATE"', 'escalationCode="=escalationCode"')
    assert validate_bpmn(xml) == []


def test_the_escalation_examples_of_the_8_10_page_pass_together():
    """Throw with an expression code, boundary catch event with a static code, boundary catch-all."""
    body = (
        '<bpmn:startEvent id="s"/><bpmn:subProcess id="Activity_1q7i1lv"><bpmn:startEvent id="ss"/>'
        '<bpmn:intermediateThrowEvent id="StartEvent_1"><bpmn:escalationEventDefinition id="EscalationEventDefinition_0sdm9od" escalationRef="Escalation_2alpsjo" />'
        '</bpmn:intermediateThrowEvent><bpmn:endEvent id="se"/><bpmn:sequenceFlow id="g1" sourceRef="ss" targetRef="StartEvent_1"/>'
        '<bpmn:sequenceFlow id="g2" sourceRef="StartEvent_1" targetRef="se"/></bpmn:subProcess><bpmn:endEvent id="e"/>'
        '<bpmn:boundaryEvent id="Event_1wpcmdz" cancelActivity="false" attachedToRef="Activity_1q7i1lv">'
        '<bpmn:escalationEventDefinition id="EscalationEventDefinition_1fpge5i" escalationRef="Escalation_catch" /></bpmn:boundaryEvent>'
        '<bpmn:endEvent id="be"/><bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="Activity_1q7i1lv"/>'
        '<bpmn:sequenceFlow id="f2" sourceRef="Activity_1q7i1lv" targetRef="e"/><bpmn:sequenceFlow id="f3" sourceRef="Event_1wpcmdz" targetRef="be"/>'
    )
    xml = (f'<bpmn:definitions xmlns:bpmn="{BPMN}"><bpmn:escalation id="Escalation_2alpsjo" name="Escalation_2alpsjo" escalationCode="=escalationCode" />'
           f'<bpmn:escalation id="Escalation_catch" name="c" escalationCode="escalationCode" />'
           f'<bpmn:process id="p" isExecutable="true">{body}</bpmn:process></bpmn:definitions>')
    assert validate_bpmn(xml) == []


# ---------------------------------------------------------------------------------------------------------------
# the models
# ---------------------------------------------------------------------------------------------------------------


def test_both_models_pass_the_structural_validator(capsys):
    assert main([str(ORDER), str(REFUND)]) == 0
    out = capsys.readouterr().out
    assert out.count("OK") == 2 and "FAIL" not in out


def test_the_process_ids_are_the_ones_the_script_starts_and_the_call_activity_calls():
    assert _process(ORDER).get("id") == co.ORDER_PROCESS == "order-with-cancellation"
    assert _process(REFUND).get("id") == co.REFUND_PROCESS == "payment-refund"
    call = _by_id()["Call_RefundPayment"]
    assert call.find("bpmn:extensionElements/zeebe:calledElement", NS).get("processId") == _process(REFUND).get("id")


def test_every_compensation_boundary_event_has_one_handler_and_the_handlers_are_wired_by_association_only():
    by_id = _by_id()
    pairs = {}
    for boundary in (e for e in by_id.values() if _local(e) == "boundaryEvent" and e.find("bpmn:compensateEventDefinition", NS) is not None):
        (assoc,) = [a for a in by_id.values() if _local(a) == "association" and a.get("sourceRef") == boundary.get("id")]
        pairs[boundary.get("attachedToRef")] = assoc.get("targetRef")
    assert pairs == {"Task_ReserveInventory": "Task_ReleaseInventory", "Task_ChargePayment": "Call_RefundPayment"}
    for handler in pairs.values():
        assert by_id[handler].get("isForCompensation") == "true"
        assert not [f for f in by_id.values() if _local(f) == "sequenceFlow" and handler in (f.get("sourceRef"), f.get("targetRef"))]
    # the steps that have nothing to undo have no handler
    assert "Task_PackOrder" not in pairs and "Task_HandOverToCarrier" not in pairs


def test_the_handlers_are_the_undo_of_their_steps():
    by_id = _by_id()
    assert _job_type(by_id["Task_ReserveInventory"]) == "reserve-inventory"
    assert _job_type(by_id["Task_ReleaseInventory"]) == "release-inventory"
    refund = by_id["Call_RefundPayment"].find("bpmn:extensionElements/zeebe:calledElement", NS)
    assert refund.get("bindingType") == "deployment"


def test_the_charge_step_uses_the_job_type_and_error_code_of_the_day_14_order_model():
    day14 = _by_id(MODELS / "day14_order_fulfillment.bpmn")
    assert _job_type(_by_id()["Task_ChargePayment"]) == _job_type(day14["Task_ChargePayment"]) == "process-payment"
    assert _job_type(_by_id()["Task_ReserveInventory"]) == _job_type(day14["Task_ReserveInventory"])
    day14_error = day14["Error_PaymentRejected"].get("errorCode")
    assert _codes(ORDER, "error")["Error_PaymentRejected"] == day14_error == "PAYMENT_REJECTED"


def test_the_call_activity_hands_over_exactly_what_the_refund_process_reads_and_takes_nothing_back():
    call = _by_id()["Call_RefundPayment"]
    called = call.find("bpmn:extensionElements/zeebe:calledElement", NS)
    assert called.get("propagateAllParentVariables") == "false" and called.get("propagateAllChildVariables") == "false"
    inputs = {m.get("target"): m.get("source") for m in call.findall("bpmn:extensionElements/zeebe:ioMapping/zeebe:input", NS)}
    assert inputs == {"paymentId": "= paymentId", "orderId": "= orderId", "refundAmount": "= amount", "currency": "= currency"}
    assert not call.findall("bpmn:extensionElements/zeebe:ioMapping/zeebe:output", NS)
    # the script's `refund` command starts the same process with the same four variables
    _, body = co.refund_request("PAY-1", "ORD-1", "10", "EUR")
    assert set(body["variables"]) == set(inputs)
    # and the refund process reads the amount under that name
    condition = _by_id(REFUND)["Flow_AboveLimit"].find("bpmn:conditionExpression", NS).text
    assert "refundAmount" in condition


def test_the_order_start_variables_are_the_ones_the_model_reads():
    _, body = co.start_request("ORD-1001", "PAY-1001-1", "99.90", "EUR")
    assert body == {"processDefinitionId": "order-with-cancellation", "variables": START}
    text = ET.tostring(_root(), encoding="unicode")
    for name in START:
        assert name in text


def test_the_cancel_message_is_the_one_the_script_correlates_and_is_keyed_on_the_order():
    messages = {m.get("id"): m for m in _root().findall("bpmn:message", NS)}
    (message,) = messages.values()
    assert message.get("name") == co.CANCEL_MESSAGE == "order-cancel-requested"
    assert message.find("bpmn:extensionElements/zeebe:subscription", NS).get("correlationKey") == "= orderId"
    day5 = {m.get("name") for m in _root(MODELS / "day05_payment_timeout.bpmn").findall("bpmn:message", NS)}
    assert message.get("name") not in day5  # a message is correlated once per process, but names are shared knowledge


def test_the_cancel_window_is_the_subprocess_and_the_event_subprocess_is_interrupting():
    by_id = _by_id()
    event_sub = by_id["EventSubProcess_CustomerCancels"]
    assert event_sub.get("triggeredByEvent") == "true"
    assert by_id["StartEvent_CancelRequested"].get("isInterrupting") == "true"
    parents = {c: p for p in by_id["SubProcess_PrepareOrder"].iter() for c in p}
    assert parents[event_sub].get("id") == "SubProcess_PrepareOrder"  # the same scope as the steps it may have to undo
    # the hand-over is outside it: once the order is prepared nobody is listening for a cancel request
    assert "Task_HandOverToCarrier" not in {e.get("id") for e in by_id["SubProcess_PrepareOrder"].iter()}
    assert "Task_HandOverToCarrier" in {c.get("id") for c in _process(ORDER)}


def test_errors_are_thrown_after_compensation_and_caught_by_the_subprocess():
    by_id = _by_id()
    thrown = {e.get("id"): by_id[e.find("bpmn:errorEventDefinition", NS).get("errorRef")].get("errorCode")
              for e in by_id.values() if _local(e) == "endEvent" and e.find("bpmn:errorEventDefinition", NS) is not None}
    assert thrown == {"EndEvent_ThrowOrderRejected": "ORDER_REJECTED", "EndEvent_ThrowOrderCancelled": "ORDER_CANCELLED"}
    caught = {e.get("id"): by_id[e.find("bpmn:errorEventDefinition", NS).get("errorRef")].get("errorCode")
              for e in by_id.values() if _local(e) == "boundaryEvent" and e.get("attachedToRef") == "SubProcess_PrepareOrder"}
    assert sorted(caught.values()) == sorted(thrown.values())
    flows = {(f.get("sourceRef"), f.get("targetRef")) for f in by_id.values() if _local(f) == "sequenceFlow"}
    assert ("BoundaryEvent_PaymentRejected", "Throw_UndoAfterRejection") in flows
    assert ("Throw_UndoAfterRejection", "EndEvent_ThrowOrderRejected") in flows
    assert ("Throw_UndoAfterCancel", "EndEvent_ThrowOrderCancelled") in flows
    assert ("BoundaryEvent_ShipmentFailed", "Throw_UndoAfterShipmentFailure") in flows


def test_the_refund_process_uses_an_escalation_for_large_refunds_and_a_user_task_for_a_refused_one():
    by_id = _by_id(REFUND)
    assert _codes(REFUND, "escalation") == {"Escalation_LargeRefund": "LARGE_REFUND"}
    assert _codes(REFUND, "error") == {"Error_RefundRejected": "REFUND_REJECTED"}
    boundary = by_id["BoundaryEvent_LargeRefund"]
    assert boundary.get("cancelActivity") == "false" and boundary.get("attachedToRef") == "SubProcess_IssueRefund"
    condition = next(f for f in by_id.values() if f.get("id") == "Flow_AboveLimit").find("bpmn:conditionExpression", NS).text
    assert condition == "= refundAmount > 500"
    assignment = by_id["UserTask_RefundByHand"].find("bpmn:extensionElements/zeebe:assignmentDefinition", NS)
    assert assignment.get("candidateGroups") == "finance-operations"


def test_job_types_of_the_two_models():
    types = {_job_type(el) for path in (ORDER, REFUND) for el in _root(path).iter() if _local(el) == "serviceTask"}
    assert types == {
        "reserve-inventory", "process-payment", "pack-order", "release-inventory", "record-cancellation",
        "send-cancellation-confirmation", "send-payment-rejection-notice", "ship-order",
        "send-shipment-failure-notice", "issue-refund", "notify-large-refund",
    }


@pytest.mark.parametrize("path", [ORDER, REFUND])
def test_end_events_have_distinct_names_so_history_shows_how_an_instance_ended(path):
    names = [e.get("name") for e in _root(path).iter() if _local(e) == "endEvent"]
    assert all(names) and len(names) == len(set(names))


@pytest.mark.parametrize("path", [ORDER, REFUND])
def test_every_node_flow_and_association_has_diagram_information(path):
    root = _root(path)
    shaped = {s.get("bpmnElement") for s in root.iter(f"{{{NS['bpmndi']}}}BPMNShape")}
    edged = {e.get("bpmnElement") for e in root.iter(f"{{{NS['bpmndi']}}}BPMNEdge")}
    kinds = {"startEvent", "endEvent", "serviceTask", "userTask", "callActivity", "subProcess", "exclusiveGateway",
             "intermediateThrowEvent", "boundaryEvent"}
    nodes = {el.get("id") for el in root.find("bpmn:process", NS).iter() if _local(el) in kinds and el.get("id")}
    assert nodes == shaped
    assert {el.get("id") for el in root.iter() if _local(el) in ("sequenceFlow", "association")} == edged
    for shape in root.iter(f"{{{NS['bpmndi']}}}BPMNShape"):
        bounds = shape.find("{http://www.omg.org/spec/DD/20100524/DC}Bounds")
        assert float(bounds.get("width")) > 0 and float(bounds.get("height")) > 0
    for edge in root.iter(f"{{{NS['bpmndi']}}}BPMNEdge"):
        assert len(edge.findall("{http://www.omg.org/spec/DD/20100524/DI}waypoint")) >= 2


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


def test_cancel_correlates_the_message_with_the_order_id_as_key_and_the_reason_as_a_variable():
    path, body = co.cancel_request("ORD-1001", "CHANGED_MIND")
    assert path == "/messages/correlation"
    assert body == {"name": "order-cancel-requested", "correlationKey": "ORD-1001", "variables": {"cancelReason": "CHANGED_MIND"}}
    assert "timeToLive" not in body and "messageId" not in body  # the docs list neither for the correlation endpoint


def test_the_default_reason_is_a_code_the_worker_can_rely_on():
    assert co.cancel_request("ORD-1")[1]["variables"] == {"cancelReason": "CUSTOMER_REQUEST"}


@pytest.mark.parametrize("order_id", ["", " ", " ORD-1", "ORD-1 ", "ORD 1", "O" * 129])
def test_a_bad_order_id_is_refused(order_id):
    with pytest.raises(OpsError):
        co.cancel_request(order_id)


@pytest.mark.parametrize("reason", ["", "has space", "x" * 65, "über"])
def test_a_bad_reason_is_refused(reason):
    with pytest.raises(OpsError):
        co.cancel_request("ORD-1", reason)


def test_refund_request_writes_the_amount_without_rounding_and_checks_the_currency():
    path, body = co.refund_request("PAY-1001-1", "ORD-1001", "750.50", "EUR")
    assert path == "/process-instances" and body["processDefinitionId"] == "payment-refund"
    assert body["variables"] == {"paymentId": "PAY-1001-1", "orderId": "ORD-1001", "refundAmount": 750.5, "currency": "EUR"}
    for bad in (("PAY-1", "ORD-1", "0", "EUR"), ("PAY-1", "ORD-1", "10", "eur"), ("", "ORD-1", "10", "EUR"),
                ("PAY-1", "ORD-1", "0.1000000000000000055511151231257827", "EUR")):
        with pytest.raises(OpsError):
            co.refund_request(*bad)


def test_terminate_needs_a_numeric_key_and_names_the_cancellation_endpoint():
    assert co.terminate_request("2251799813685249") == ("/process-instances/2251799813685249/cancellation", {})
    for bad in ("", "abc", "12 3", "../1", "1" * 20):
        with pytest.raises(OpsError):
            co.terminate_request(bad)


def test_terminate_refuses_to_run_without_yes_and_says_why(capsys):
    assert co.main(["terminate", "123"], env={}, client=NoNetwork()) == 1
    assert "does not undo anything" in capsys.readouterr().err
    client = FakeClient()
    assert co.main(["terminate", "123", "--yes"], env={}, client=client) == 0
    assert client.calls == [("POST", "/process-instances/123/cancellation", {})]


@pytest.mark.parametrize("argv", [
    ["start", "ORD-1001", "--payment-id", "PAY-1001-1", "--amount", "99.90", "--currency", "EUR"],
    ["cancel", "ORD-1001", "--reason", "CHANGED_MIND"],
    ["refund", "PAY-1001-1", "--order-id", "ORD-1001", "--amount", "99.90", "--currency", "EUR"],
    ["terminate", "123"],
])
def test_a_dry_run_shows_the_request_and_sends_nothing(argv, capsys):
    assert co.main([*argv, "--dry-run"], env={}, client=NoNetwork()) == 0
    out = capsys.readouterr().out
    assert out.startswith("dry run, nothing sent. Would POST http://localhost:8080/v2/")
    json.loads(out.split("with:\n", 1)[1])


def test_start_posts_the_process_id_and_the_four_variables():
    client = FakeClient({"processInstanceKey": "1"})
    assert co.main(["start", "ORD-1001", "--payment-id", "PAY-1001-1", "--amount", "99.90", "--currency", "EUR"], env={}, client=client) == 0
    assert client.calls == [("POST", "/process-instances", {"processDefinitionId": "order-with-cancellation", "variables": START})]


def test_cancel_answers_with_exit_code_2_when_no_order_was_waiting(capsys):
    client = FakeClient(error=OpsError("POST http://x/v2/messages/correlation -> HTTP 404 Not Found: no subscription"))
    assert co.main(["cancel", "ORD-1001"], env={}, client=client) == 2
    assert "not cancelled" in capsys.readouterr().err


def test_a_404_from_another_endpoint_is_an_ordinary_error(capsys):
    client = FakeClient(error=OpsError("POST http://x/v2/process-instances/9/cancellation -> HTTP 404 Not Found"))
    assert co.main(["terminate", "9", "--yes"], env={}, client=client) == 1
    assert "error:" in capsys.readouterr().err


def test_a_cluster_that_cannot_be_reached_exits_with_1(capsys):
    assert co.main(["cancel", "ORD-1"], env={}, client=FakeClient(error=OpsError("cannot reach http://x: refused"))) == 1
    assert "cannot reach" in capsys.readouterr().err


class FakeCluster:
    """A loopback HTTP server that records requests and answers one status. It is not Camunda: it shows what the real
    client sends, and what the script does with an answer."""

    def __init__(self, status=200):
        self.requests: list[dict] = []
        cluster = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                cluster.requests.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(self.rfile.read(length))})
                body = b'{"title": "Not Found", "detail": "no subscription"}' if status == 404 else b'{"messageKey": "1"}'
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v2"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_the_real_client_sends_one_json_post_to_the_correlation_path():
    cluster = FakeCluster()
    try:
        assert co.main(["cancel", "ORD-1001", "--reason", "CHANGED_MIND"], env={"CAMUNDA_REST_URL": cluster.url}) == 0
    finally:
        cluster.close()
    (request,) = cluster.requests
    assert request["path"] == "/v2/messages/correlation"
    assert request["headers"]["Content-Type"] == "application/json" and "Authorization" not in request["headers"]
    assert request["body"] == co.cancel_request("ORD-1001", "CHANGED_MIND")[1]


def test_a_404_from_the_real_client_means_too_late_and_exits_with_2(capsys):
    cluster = FakeCluster(status=404)
    try:
        assert co.main(["cancel", "ORD-1001"], env={"CAMUNDA_REST_URL": cluster.url}) == 2
    finally:
        cluster.close()
    assert "not cancelled" in capsys.readouterr().err and len(cluster.requests) == 1  # asked once, not retried


def test_the_script_reads_its_settings_from_the_environment_and_holds_no_secret():
    import re
    source = Path(co.__file__).read_text(encoding="utf-8")
    assert "from camunda_ops import" in source
    assert not re.search(r"(?i)(password|token|secret)\s*=\s*[\"'][^\"']+[\"']", source)


# ---------------------------------------------------------------------------------------------------------------
# a stand-in walk through the models
# ---------------------------------------------------------------------------------------------------------------


class Incident(Exception):
    pass


class Thrown(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class MessageArrived(Exception):
    pass


class Frame:
    """What a scope has completed: the activities, and the frames of its completed embedded subprocesses."""

    def __init__(self):
        self.completed: list[str] = []
        self.nested: list[Frame] = []


def error(code):
    return ("error", code)


class Walk:
    def __init__(self, jobs=None, message_during=None, message_key="ORD-1001"):
        self.docs = {p.get("id"): p for path in (ORDER, REFUND) for p in _root(path).findall("bpmn:process", NS)}
        self.by_id = {el.get("id"): el for path in (ORDER, REFUND) for el in _root(path).iter() if el.get("id")}
        self.errors = {**_codes(ORDER, "error"), **_codes(REFUND, "error")}
        self.escalations = _codes(REFUND, "escalation")
        self.messages = {m.get("id"): m for path in (ORDER,) for m in _root(path).findall("bpmn:message", NS)}
        self.jobs, self.message_during, self.message_key = jobs or {}, message_during, message_key
        self.log: list[str] = []
        self.calls: list[tuple[str, dict]] = []
        self.uncorrelated: list[str] = []
        self.subscriptions: list[tuple[str, str]] = []
        self.stack: list[ET.Element] = []
        self.process_ends: list[str] = []

    # -- helpers ------------------------------------------------------------------------------------------
    def flows_from(self, node_id):
        return [f for f in self.by_id.values() if _local(f) == "sequenceFlow" and f.get("sourceRef") == node_id]

    def next_node(self, node, variables):
        flows = self.flows_from(node.get("id"))
        if _local(node) == "exclusiveGateway":
            for flow in flows:
                condition = flow.find("bpmn:conditionExpression", NS)
                if condition is not None and evaluate(condition.text.strip(), variables) is True:
                    return self.by_id[flow.get("targetRef")]
            return self.by_id[next(f for f in flows if f.get("id") == node.get("default")).get("targetRef")]
        assert len(flows) == 1, node.get("id")
        return self.by_id[flows[0].get("targetRef")]

    def boundary(self, host, kind, code):
        """The boundary event of `host` with an error or escalation definition that matches the code (or catches all)."""
        for el in self.by_id.values():
            if _local(el) != "boundaryEvent" or el.get("attachedToRef") != host.get("id"):
                continue
            definition = el.find(f"bpmn:{kind}EventDefinition", NS)
            if definition is None:
                continue
            ref = definition.get(f"{kind}Ref")
            catches = (self.errors if kind == "error" else self.escalations).get(ref) if ref else None
            if catches is None or catches == code:
                return el
        return None

    def children(self, scope):
        return [c for c in scope if _local(c) not in ("sequenceFlow", "association", "extensionElements")]

    # -- the walk -----------------------------------------------------------------------------------------
    def run_process(self, process_id, variables, child=False):
        process = self.docs[process_id]
        try:
            end = self.run_scope(process, Frame(), dict(variables), top=True)
        except Thrown as thrown:
            if child:
                raise
            raise Incident(f"unhandled error {thrown.code}") from None
        return end

    def run_scope(self, scope, frame, variables, top=False, start=None):
        self.stack.append(scope)
        subscribed = []
        for sub in self.children(scope):
            if _local(sub) == "subProcess" and sub.get("triggeredByEvent") == "true":
                definition = sub.find("bpmn:startEvent/bpmn:messageEventDefinition", NS)
                if definition is not None:
                    message = self.messages[definition.get("messageRef")]
                    key = message.find("bpmn:extensionElements/zeebe:subscription", NS).get("correlationKey")
                    subscribed.append((sub, (message.get("name"), evaluate(key, variables))))
        self.subscriptions += [s for _, s in subscribed]
        try:
            if start is None:
                start = next(c for c in self.children(scope) if _local(c) == "startEvent")
            try:
                return self.step_until_end(start, scope, frame, variables, top)
            except MessageArrived:
                event_sub = next(sub for sub, _ in subscribed)
                self.log.append(f"terminated:{self.active_job}")  # the interrupting event subprocess ends the active step
                self.subscriptions = [s for s in self.subscriptions if s not in [x for _, x in subscribed]]
                subscribed = []
                first = event_sub.find("bpmn:startEvent", NS)
                # my reading: the variables of the message are visible inside the event subprocess
                return self.run_scope(event_sub, frame, variables, start=self.next_node(first, variables))
        finally:
            for _, s in subscribed:
                self.subscriptions.remove(s)
            self.stack.pop()

    def step_until_end(self, node, scope, frame, variables, top):
        while True:
            kind = _local(node)
            if kind == "startEvent":
                node = self.next_node(node, variables)
            elif kind == "endEvent":
                if node.find("bpmn:errorEventDefinition", NS) is not None:
                    raise Thrown(self.errors[node.find("bpmn:errorEventDefinition", NS).get("errorRef")])
                if node.find("bpmn:compensateEventDefinition", NS) is not None:
                    self.compensate(frame, node.find("bpmn:compensateEventDefinition", NS).get("activityRef"), variables)
                if top:
                    self.process_ends.append(node.get("id"))
                return node.get("id")
            elif kind == "intermediateThrowEvent":
                if node.find("bpmn:compensateEventDefinition", NS) is not None:
                    self.compensate(frame, node.find("bpmn:compensateEventDefinition", NS).get("activityRef"), variables)
                else:
                    self.throw_escalation(node, variables)
                node = self.next_node(node, variables)
            elif kind == "exclusiveGateway":
                node = self.next_node(node, variables)
            elif kind == "subProcess":
                node = self.run_subprocess(node, frame, variables)
            else:
                node = self.run_activity(node, frame, variables)

    def run_activity(self, task, frame, variables):
        kind = _local(task)
        try:
            if kind == "serviceTask":
                self.do_job(task, variables)
            elif kind == "userTask":
                self.log.append("user-task:" + task.find("bpmn:extensionElements/zeebe:assignmentDefinition", NS).get("candidateGroups"))
            elif kind == "callActivity":
                self.call(task, variables)
            else:
                raise AssertionError(f"the walk does not know {kind}")
        except Thrown as thrown:
            caught = self.boundary(task, "error", thrown.code)
            if caught is None:
                raise
            return self.next_node(caught, variables)
        frame.completed.append(task.get("id"))
        return self.next_node(task, variables)

    def run_subprocess(self, sub, frame, variables):
        inner = Frame()
        try:
            self.run_scope(sub, inner, variables)
        except Thrown as thrown:
            caught = self.boundary(sub, "error", thrown.code)
            if caught is None:
                raise
            return self.next_node(caught, variables)  # the subprocess is terminated: its frame is not kept
        frame.nested.append(inner)
        return self.next_node(sub, variables)

    def do_job(self, task, variables, undo=False):
        job_type = task.find("bpmn:extensionElements/zeebe:taskDefinition", NS).get("type")
        self.active_job = job_type
        if self.message_during == job_type:
            wanted = ("order-cancel-requested", self.message_key)
            if wanted in self.subscriptions:
                raise MessageArrived()
            self.uncorrelated.append(f"{wanted[0]} for {wanted[1]} during {job_type}")
        self.log.append(("undo:" if undo else "job:") + job_type)
        outcome = self.jobs.get(job_type)
        if outcome and outcome[0] == "error":
            raise Thrown(outcome[1])

    def call(self, task, variables, undo=False):
        called = task.find("bpmn:extensionElements/zeebe:calledElement", NS)
        mappings = task.findall("bpmn:extensionElements/zeebe:ioMapping/zeebe:input", NS)
        assert called.get("propagateAllParentVariables") == "false"
        child_vars = {m.get("target"): evaluate(m.get("source"), variables) for m in mappings}
        self.calls.append((called.get("processId"), child_vars))
        self.log.append(("undo-call:" if undo else "call:") + called.get("processId"))
        self.run_process(called.get("processId"), child_vars, child=True)  # an error in the child travels to the caller

    def compensate(self, frame, activity_ref, variables):
        for done in list(frame.completed):
            if activity_ref and done != activity_ref:
                continue
            boundary = next((b for b in self.by_id.values() if _local(b) == "boundaryEvent" and b.get("attachedToRef") == done
                             and b.find("bpmn:compensateEventDefinition", NS) is not None), None)
            if boundary is None:
                continue
            assoc = next(a for a in self.by_id.values() if _local(a) == "association" and a.get("sourceRef") == boundary.get("id"))
            handler = self.by_id[assoc.get("targetRef")]
            if _local(handler) == "callActivity":
                self.call(handler, variables, undo=True)
            else:
                self.do_job(handler, variables, undo=True)
        if not activity_ref:
            for nested in frame.nested:
                self.compensate(nested, None, variables)

    def throw_escalation(self, node, variables):
        code = self.escalations[node.find("bpmn:escalationEventDefinition", NS).get("escalationRef")]
        for scope in reversed(self.stack):
            if _local(scope) != "subProcess":
                continue
            caught = self.boundary(scope, "escalation", code)
            if caught is not None:
                self.log.append(f"escalation:{code}")
                assert caught.get("cancelActivity") == "false"  # the throwing path goes on (the escalation page)
                self.run_non_interrupting(caught, variables)
                return
        self.log.append(f"escalation-not-caught:{code}")  # no incident, the process goes on (the escalation page)

    def run_non_interrupting(self, boundary, variables):
        node = self.next_node(boundary, variables)
        while _local(node) != "endEvent":
            assert _local(node) == "serviceTask"
            self.do_job(node, variables)
            node = self.next_node(node, variables)


def walk(process_id="order-with-cancellation", variables=START, **kwargs) -> Walk:
    w = Walk(**kwargs)
    w.outcome = w.run_process(process_id, variables)
    return w


def jobs_run(w: Walk) -> list[str]:
    return [e.removeprefix("job:") for e in w.log if e.startswith("job:")]


def undone(w: Walk) -> set[str]:
    return {e for e in w.log if e.startswith("undo")}


def test_a_normal_order_runs_the_steps_in_order_and_undoes_nothing():
    w = walk()
    assert jobs_run(w) == ["reserve-inventory", "process-payment", "pack-order", "ship-order"]
    assert w.outcome == "EndEvent_OrderShipped" and not undone(w)


def test_a_refused_payment_releases_the_stock_and_nothing_is_refunded():
    w = walk(jobs={"process-payment": error("PAYMENT_REJECTED")})
    assert undone(w) == {"undo:release-inventory"}  # the charge never completed, so it has no handler to run
    assert "undo-call:payment-refund" not in w.log and "pack-order" not in jobs_run(w)
    assert jobs_run(w)[-1] == "send-payment-rejection-notice" and w.outcome == "EndEvent_OrderRejected"


def test_an_error_that_nobody_catches_is_an_incident_not_a_path():
    """PAYMENT_REJECTED is caught on the charge step only. The same code thrown by the reservation has no catcher."""
    with pytest.raises(Incident, match="PAYMENT_REJECTED"):
        walk(jobs={"reserve-inventory": error("PAYMENT_REJECTED")})


def test_a_cancel_while_the_stock_is_being_reserved_has_nothing_to_undo_but_the_active_step_is_terminated():
    w = walk(message_during="reserve-inventory")
    assert "terminated:reserve-inventory" in w.log and not undone(w)
    assert jobs_run(w) == ["record-cancellation", "send-cancellation-confirmation"] and w.outcome == "EndEvent_OrderCancelled"


def test_a_cancel_while_the_payment_is_in_flight_releases_the_stock_and_cannot_refund_what_is_not_completed():
    """The documented gap: a terminated activity is not compensated. If the provider took the money anyway, nothing
    in the model gives it back. The worker has to be idempotent and a reconciliation has to catch it."""
    w = walk(message_during="process-payment")
    assert "terminated:process-payment" in w.log
    assert undone(w) == {"undo:release-inventory"} and not w.calls
    assert w.outcome == "EndEvent_OrderCancelled"


def test_a_cancel_after_the_charge_releases_the_stock_and_refunds_through_the_refund_process():
    w = walk(message_during="pack-order")
    assert undone(w) == {"undo:release-inventory", "undo-call:payment-refund"}
    assert "issue-refund" in jobs_run(w) and "pack-order" not in jobs_run(w) and "ship-order" not in jobs_run(w)
    assert jobs_run(w)[:2] == ["reserve-inventory", "process-payment"] and w.outcome == "EndEvent_OrderCancelled"
    assert w.log.index("job:record-cancellation") < w.log.index("undo:release-inventory")
    assert w.log[-1] == "job:send-cancellation-confirmation"  # told after the refund finished: the throw event waits


def test_the_refund_process_gets_exactly_the_four_variables_the_mapping_names():
    w = walk(message_during="pack-order", variables={**START, "customerEmail": "a@example.test", "secret": "x"})
    ((process_id, child_vars),) = w.calls
    assert process_id == "payment-refund"
    assert child_vars == {"paymentId": "PAY-1001-1", "orderId": "ORD-1001", "refundAmount": 99.9, "currency": "EUR"}


def test_a_cancel_after_the_order_is_prepared_finds_nobody_listening_and_the_order_ships():
    w = walk(message_during="ship-order")
    assert w.uncorrelated == ["order-cancel-requested for ORD-1001 during ship-order"]
    assert w.outcome == "EndEvent_OrderShipped" and not undone(w)


def test_a_cancel_for_another_order_is_not_correlated():
    w = walk(message_during="process-payment", message_key="ORD-9999")
    assert w.uncorrelated and w.outcome == "EndEvent_OrderShipped"


def test_the_subscription_is_closed_when_the_scope_is_left():
    w = walk()
    assert w.subscriptions == []


def test_a_failed_shipment_undoes_the_completed_subprocess_from_the_outside():
    """The compensation throw event is in the process scope and reaches into the completed embedded subprocess."""
    w = walk(jobs={"ship-order": error("SHIPMENT_FAILED")})
    assert undone(w) == {"undo:release-inventory", "undo-call:payment-refund"}
    assert jobs_run(w)[-1] == "send-shipment-failure-notice" and w.outcome == "EndEvent_ShipmentFailed"


def test_an_order_that_was_rejected_or_cancelled_is_not_undone_a_second_time_by_a_later_error():
    """After the subprocess is left through an error it is terminated: its frame is not kept, so nothing can reach it."""
    w = walk(jobs={"process-payment": error("PAYMENT_REJECTED")})
    assert w.outcome == "EndEvent_OrderRejected" and len([e for e in w.log if e.startswith("undo")]) == 1


def refund(amount, jobs=None):
    return walk("payment-refund", {"paymentId": "PAY-1", "orderId": "ORD-1", "refundAmount": amount, "currency": "EUR"}, jobs=jobs)


def test_a_small_refund_is_issued_without_an_escalation():
    w = refund(99.9)
    assert w.log == ["job:issue-refund"] and w.outcome == "EndEvent_RefundDone"


@pytest.mark.parametrize("amount, escalated", [(100, False), (500, False), (500.01, True), (750, True)])
def test_the_finance_limit_is_the_edge_of_the_escalation(amount, escalated):
    w = refund(amount)
    assert (("escalation:LARGE_REFUND" in w.log) is escalated)
    assert ("job:notify-large-refund" in w.log) is escalated
    assert "job:issue-refund" in w.log and w.outcome == "EndEvent_RefundDone"  # the refund goes on either way


def test_a_large_refund_that_the_provider_refuses_goes_to_a_person_and_finance_still_hears_of_it():
    w = refund(750, jobs={"issue-refund": error("REFUND_REJECTED")})
    assert "user-task:finance-operations" in w.log and "job:notify-large-refund" in w.log
    assert w.outcome == "EndEvent_RefundDone"


def test_a_refused_refund_is_not_an_incident():
    w = refund(10, jobs={"issue-refund": error("REFUND_REJECTED")})
    assert w.log == ["job:issue-refund", "user-task:finance-operations"]


def test_an_unknown_error_from_the_refund_process_would_travel_up_to_the_order_model_which_does_not_catch_it():
    """The handler call activity has no boundary event. An error that escapes the child is an incident: the model
    deliberately settles every refund failure inside the child."""
    with pytest.raises(Incident, match="SOMETHING_ELSE"):
        walk(message_during="pack-order", jobs={"issue-refund": error("SOMETHING_ELSE")})


def test_the_walk_is_deterministic():
    assert walk(message_during="pack-order").log == walk(message_during="pack-order").log
