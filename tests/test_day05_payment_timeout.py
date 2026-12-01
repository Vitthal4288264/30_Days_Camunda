"""Day 5: the payment timeout model, its boundary events, its timers, its diagram, the doc and the Day-5 snapshot.

The timeline tests read the timer values out of the model and run them through a small stand-in. It is NOT the
Camunda engine, so it checks my reading of the model, not the engine's behaviour. One assumption is baked in and
is not verified against the docs: the first firing of a repeating timer is one interval after the wait starts.
"""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from validate_bpmn import validate_bpmn

BPMN = Path("bpmn/day05_payment_timeout.bpmn")
DOC = Path("docs/day05_payment_timeout.md")
PREVIEW = Path("docs/diagrams/day05_payment_timeout.png")
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "dc": "http://www.omg.org/spec/DD/20100524/DC",
    "di": "http://www.omg.org/spec/DD/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}
ROOT = ET.parse(BPMN).getroot()
PROCESS = ROOT.find("bpmn:process", NS)
NODES = {
    el.get("id"): el
    for el in PROCESS
    if el.tag.rsplit("}", 1)[-1] not in ("sequenceFlow", "extensionElements")
}
FLOWS = {f.get("id"): f for f in PROCESS.findall("bpmn:sequenceFlow", NS)}
WAIT, VERIFY = "Task_WaitForPayment", "Task_VerifyPayment"


def _kind(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _by_name(name: str) -> ET.Element:
    return next(el for el in NODES.values() if el.get("name") == name)


def _leaving(node_id: str) -> list[ET.Element]:
    return [f for f in FLOWS.values() if f.get("sourceRef") == node_id]


def _entering(node_id: str) -> list[ET.Element]:
    return [f for f in FLOWS.values() if f.get("targetRef") == node_id]


def _boundary(name: str) -> ET.Element:
    el = _by_name(name)
    assert _kind(el) == "boundaryEvent", name
    return el


def _definition(event: ET.Element) -> ET.Element:
    (definition,) = [c for c in event if _kind(c).endswith("EventDefinition")]
    return definition


def _is_interrupting(event: ET.Element) -> bool:
    return event.get("cancelActivity") != "false"


def _reachable_ends(node_id: str) -> set[str]:
    """Names of the end events reachable by following sequence flows from a node."""
    seen, stack, ends = set(), [node_id], set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        if _kind(NODES[current]) == "endEvent":
            ends.add(NODES[current].get("name"))
        stack += [f.get("targetRef") for f in _leaving(current)]
    return ends


# ---- structure ---------------------------------------------------------------------------------


def test_model_passes_the_structural_validator():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []


def test_process_is_executable_with_a_stable_id():
    assert PROCESS.get("id") == "payment-timeout"
    assert PROCESS.get("isExecutable") == "true"


def test_element_counts():
    kinds = [_kind(el) for el in NODES.values()]
    assert kinds.count("startEvent") == 1 and kinds.count("endEvent") == 5
    assert kinds.count("serviceTask") == 4 and kinds.count("receiveTask") == 1
    assert kinds.count("boundaryEvent") == 4
    assert len(NODES) == 15 and len(FLOWS) == 10


def test_main_path_is_start_request_wait_verify_paid():
    path, current = [], next(i for i, el in NODES.items() if _kind(el) == "startEvent")
    while True:
        path.append(NODES[current].get("name"))
        leaving = [f for f in _leaving(current)]
        if not leaving:
            break
        assert len(leaving) == 1
        current = leaving[0].get("targetRef")
    assert path == ["Order placed", "Request payment", "Wait for payment", "Verify payment", "Order paid"]


def test_service_tasks_have_distinct_job_types():
    tasks = PROCESS.findall("bpmn:serviceTask", NS)
    types = {t.get("name"): t.find("bpmn:extensionElements/zeebe:taskDefinition", NS).get("type") for t in tasks}
    assert types == {
        "Request payment": "request-payment",
        "Verify payment": "verify-payment",
        "Send payment reminder": "send-payment-reminder",
        "Cancel unpaid order": "cancel-order",
    }


def test_the_wait_is_a_receive_task_for_the_payment_message():
    wait = NODES[WAIT]
    assert _kind(wait) == "receiveTask"
    message = next(m for m in ROOT.findall("bpmn:message", NS) if m.get("id") == wait.get("messageRef"))
    assert message.get("name") == "payment-received"


def test_both_messages_correlate_on_the_order_id():
    messages = ROOT.findall("bpmn:message", NS)
    assert sorted(m.get("name") for m in messages) == ["order-cancelled-by-customer", "payment-received"]
    for message in messages:
        assert message.find("bpmn:extensionElements/zeebe:subscription", NS).get("correlationKey") == "= orderId"


# ---- boundary events ---------------------------------------------------------------------------


def test_three_boundary_events_on_the_wait_and_one_on_the_verification():
    hosts = sorted((e.get("attachedToRef"), e.get("name")) for e in NODES.values() if _kind(e) == "boundaryEvent")
    assert hosts == sorted([
        (WAIT, "Every 10 min, twice"), (WAIT, "30 min pass"), (WAIT, "Customer cancels"),
        (VERIFY, "Payment rejected"),
    ])


def test_boundary_events_have_no_incoming_flow_and_exactly_one_outgoing_flow():
    for event in (e for e in NODES.values() if _kind(e) == "boundaryEvent"):
        assert not _entering(event.get("id")), event.get("id")
        assert len(_leaving(event.get("id"))) == 1, event.get("id")


def test_timeout_is_interrupting_and_reminder_is_not():
    assert _is_interrupting(_boundary("30 min pass"))
    assert not _is_interrupting(_boundary("Every 10 min, twice"))
    assert _is_interrupting(_boundary("Customer cancels"))


def test_timeout_is_a_30_minute_duration_and_reminder_a_cycle_of_two_10_minute_intervals():
    timeout, reminder = _definition(_boundary("30 min pass")), _definition(_boundary("Every 10 min, twice"))
    assert _kind(timeout) == _kind(reminder) == "timerEventDefinition"
    assert timeout.find("bpmn:timeDuration", NS).text == "PT30M"
    assert reminder.find("bpmn:timeCycle", NS).text == "R2/PT10M"
    assert timeout.find("bpmn:timeCycle", NS) is None and reminder.find("bpmn:timeDuration", NS) is None


def test_customer_cancel_is_a_message_boundary_event_for_the_cancel_message():
    definition = _definition(_boundary("Customer cancels"))
    assert _kind(definition) == "messageEventDefinition"
    message = next(m for m in ROOT.findall("bpmn:message", NS) if m.get("id") == definition.get("messageRef"))
    assert message.get("name") == "order-cancelled-by-customer"


def test_payment_rejected_is_an_interrupting_error_boundary_event_with_a_static_error_code():
    event = _boundary("Payment rejected")
    assert _is_interrupting(event) and _kind(_definition(event)) == "errorEventDefinition"
    error = next(e for e in ROOT.findall("bpmn:error", NS) if e.get("id") == _definition(event).get("errorRef"))
    assert error.get("errorCode") == "PAYMENT_REJECTED"
    assert not error.get("errorCode").startswith("=")  # catch events need a static code, not an expression


def test_each_boundary_branch_ends_in_its_own_outcome():
    expected = {
        "30 min pass": {"Cancelled: payment timed out"},
        "Every 10 min, twice": {"Reminder sent"},
        "Customer cancels": {"Cancelled by customer"},
        "Payment rejected": {"Closed: payment rejected"},
    }
    for name, ends in expected.items():
        assert _reachable_ends(_boundary(name).get("id")) == ends, name
    # following sequence flows from the wait only reaches the happy end: a boundary event is not entered by a flow,
    # it hangs on its activity, so the rejection path is reached through Verify payment's boundary event instead
    assert _reachable_ends(NODES[WAIT].get("id")) == {"Order paid"}
    assert _boundary("Payment rejected").get("attachedToRef") == VERIFY


def test_the_reminder_branch_never_rejoins_the_main_path():
    reminder_ends = _reachable_ends(_boundary("Every 10 min, twice").get("id"))
    main_ends = _reachable_ends(NODES[WAIT].get("id"))
    assert not (reminder_ends & main_ends)


# ---- timeline stand-in -------------------------------------------------------------------------

_DURATION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def minutes(duration: str) -> float:
    days, hours, mins, secs = (int(g) if g else 0 for g in _DURATION.match(duration).groups())
    return days * 1440 + hours * 60 + mins + secs / 60


def _timers() -> tuple[float, list[float]]:
    timeout = minutes(_definition(_boundary("30 min pass")).find("bpmn:timeDuration", NS).text)
    cycle = _definition(_boundary("Every 10 min, twice")).find("bpmn:timeCycle", NS).text
    repeats, interval = re.match(r"^R(\d+)/(.+)$", cycle).groups()
    step = minutes(interval)
    return timeout, [step * i for i in range(1, int(repeats) + 1)]  # first firing one interval in: assumed


def timeline(paid_at: float | None = None, cancelled_at: float | None = None) -> list[str]:
    """What happens while waiting, given when (in minutes) the payment or the cancel message arrives, if ever."""
    timeout, reminders = _timers()
    interrupts = [(timeout, "Cancelled: payment timed out")]
    if cancelled_at is not None:
        interrupts.append((cancelled_at, "Cancelled by customer"))
    if paid_at is not None:
        interrupts.append((paid_at, "payment"))
    when, outcome = min(interrupts)
    log = [f"reminder at {t:g} min" for t in reminders if t < when]
    return log + [outcome]


def test_every_reminder_falls_before_the_timeout():
    timeout, reminders = _timers()
    assert timeout == 30 and reminders == [10, 20]
    assert all(t < timeout for t in reminders), "a reminder after the timeout could never be sent"


@pytest.mark.parametrize(
    "paid_at, cancelled_at, expected",
    [
        (5, None, ["payment"]),
        (15, None, ["reminder at 10 min", "payment"]),
        (25, None, ["reminder at 10 min", "reminder at 20 min", "payment"]),
        (None, None, ["reminder at 10 min", "reminder at 20 min", "Cancelled: payment timed out"]),
        (45, None, ["reminder at 10 min", "reminder at 20 min", "Cancelled: payment timed out"]),
        (None, 12, ["reminder at 10 min", "Cancelled by customer"]),
        (40, 8, ["Cancelled by customer"]),
    ],
)
def test_timeline(paid_at, cancelled_at, expected):
    assert timeline(paid_at, cancelled_at) == expected


# ---- diagram -----------------------------------------------------------------------------------


def _bounds(el: ET.Element) -> tuple[float, float, float, float]:
    b = el.find("dc:Bounds", NS)
    x, y, w, h = (float(b.get(k)) for k in ("x", "y", "width", "height"))
    return x, y, x + w, y + h


def _boxes() -> dict[str, tuple[float, float, float, float]]:
    return {s.get("bpmnElement"): _bounds(s) for s in ROOT.iterfind(".//bpmndi:BPMNShape", NS)}


def _on_border(point, box, tol: float = 1.0) -> bool:
    x, y = point
    x1, y1, x2, y2 = box
    inside = x1 - tol <= x <= x2 + tol and y1 - tol <= y <= y2 + tol
    well_inside = x1 + tol < x < x2 - tol and y1 + tol < y < y2 - tol
    return inside and not well_inside


def test_diagram_has_a_shape_for_every_node_and_an_edge_for_every_flow():
    assert {s.get("bpmnElement") for s in ROOT.iterfind(".//bpmndi:BPMNShape", NS)} == set(NODES)
    assert {e.get("bpmnElement") for e in ROOT.iterfind(".//bpmndi:BPMNEdge", NS)} == set(FLOWS)


def test_edges_run_from_the_border_of_the_source_to_the_border_of_the_target_without_diagonals():
    boxes = _boxes()
    for edge in ROOT.iterfind(".//bpmndi:BPMNEdge", NS):
        flow = FLOWS[edge.get("bpmnElement")]
        points = [(float(w.get("x")), float(w.get("y"))) for w in edge.findall("di:waypoint", NS)]
        assert len(points) >= 2, flow.get("id")
        assert _on_border(points[0], boxes[flow.get("sourceRef")]), f"{flow.get('id')} start"
        assert _on_border(points[-1], boxes[flow.get("targetRef")]), f"{flow.get('id')} end"
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            assert x1 == x2 or y1 == y2, f"{flow.get('id')} has a diagonal segment"


def test_shapes_do_not_overlap_except_a_boundary_event_on_its_host():
    items = list(_boxes().items())
    for i, (a, (ax1, ay1, ax2, ay2)) in enumerate(items):
        for b, (bx1, by1, bx2, by2) in items[i + 1:]:
            pair = {a, b}
            if any(_kind(NODES[x]) == "boundaryEvent" and NODES[x].get("attachedToRef") in pair for x in pair):
                continue
            assert ax2 <= bx1 or bx2 <= ax1 or ay2 <= by1 or by2 <= ay1, f"{a} overlaps {b}"


def test_boundary_events_are_centred_on_the_edge_of_their_host():
    boxes = _boxes()
    for event in (e for e in NODES.values() if _kind(e) == "boundaryEvent"):
        ex1, ey1, ex2, ey2 = boxes[event.get("id")]
        cx, cy = (ex1 + ex2) / 2, (ey1 + ey2) / 2
        hx1, hy1, hx2, hy2 = boxes[event.get("attachedToRef")]
        assert hx1 <= cx <= hx2, event.get("id")
        assert cy in (hy1, hy2), f"{event.get('id')} is not centred on the top or bottom edge of its host"


def test_boundary_events_do_not_overlap_each_other_or_other_tasks():
    boxes = _boxes()
    events = [e.get("id") for e in NODES.values() if _kind(e) == "boundaryEvent"]
    for i, a in enumerate(events):
        for b in events[i + 1:]:
            (ax1, ay1, ax2, ay2), (bx1, by1, bx2, by2) = boxes[a], boxes[b]
            assert ax2 <= bx1 or bx2 <= ax1 or ay2 <= by1 or by2 <= ay1, f"{a} overlaps {b}"


def test_labels_do_not_cover_shapes():
    boxes = _boxes()
    for label in ROOT.iterfind(".//bpmndi:BPMNLabel", NS):
        lx1, ly1, lx2, ly2 = _bounds(label)
        for name, (bx1, by1, bx2, by2) in boxes.items():
            assert lx2 <= bx1 or bx2 <= lx1 or ly2 <= by1 or by2 <= ly1, f"a label covers {name}"


def test_only_the_reminder_is_a_non_interrupting_boundary_event():
    flagged = [e.get("name") for e in NODES.values() if _kind(e) == "boundaryEvent" and not _is_interrupting(e)]
    assert flagged == ["Every 10 min, twice"]


# ---- doc, preview, snapshot ----------------------------------------------------------------------


def test_doc_names_every_node_job_type_message_timer_and_error():
    text = DOC.read_text(encoding="utf-8")
    for node in NODES.values():
        assert node.get("name") in text, node.get("name")
    for needle in (
        "payment-timeout", "request-payment", "verify-payment", "send-payment-reminder", "cancel-order",
        "payment-received", "order-cancelled-by-customer", "= orderId", "PT30M", "R2/PT10M", "PAYMENT_REJECTED",
        'cancelActivity="false"', "timeToLive", "receive task",
    ):
        assert needle in text, needle
    for kind in ("Message", "Timer", "Signal", "Error", "Escalation", "Boundary event"):
        assert f"**{kind}**" in text, kind
    assert "## Sources" in text and "docs.camunda.io" in text


def test_doc_says_what_was_not_verified():
    text = DOC.read_text(encoding="utf-8")
    assert "## What was checked and what was not" in text
    assert "Not verified" in text and "Camunda Modeler itself" in text


def test_preview_image_is_a_png_and_the_doc_embeds_it():
    assert PREVIEW.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert f"diagrams/{PREVIEW.name}" in DOC.read_text(encoding="utf-8")


def test_day_5_snapshot_matches_the_cumulative_files():
    snapshot = Path("Day-5")
    pairs = [
        (BPMN, snapshot / BPMN.name),
        (DOC, snapshot / DOC.name),
        (PREVIEW, snapshot / "diagrams" / PREVIEW.name),
    ]
    for original, copy in pairs:
        assert copy.read_bytes() == original.read_bytes(), copy
    assert (snapshot / "README.md").is_file()
