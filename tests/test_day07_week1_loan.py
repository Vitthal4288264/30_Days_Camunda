"""Day 7: the week 1 loan approval model, its expressions and diagram, the docs and the Day-7 snapshot.

Expressions are run through the stand-in in tools/feel_subset.py. It is NOT Camunda's engine (feel-scala), and
nothing here talks to a cluster, so these tests check the model against my reading of the 8.10 docs. Assumed and not
verified: a gateway takes the first condition that is true, and a condition that is null raises an incident.
"""

import json
import re
import shlex
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import camunda_ops
from feel_subset import Scope, apply_input_mappings, complete_job, evaluate, parse
from validate_bpmn import ISO_DURATION, validate_bpmn

BPMN = Path("bpmn/day07_loan_approval_week1.bpmn")
DOC = Path("docs/day07_deploy_and_troubleshoot.md")
RUNBOOK = Path("docs/day07_troubleshooting_runbook.md")
PREVIEW = Path("docs/diagrams/day07_loan_approval_week1.png")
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
CREDIT, IDENTITY, CLASSIFY, ROUTE = "Task_CheckCreditScore", "Task_VerifyIdentity", "Task_ClassifyRisk", "Gateway_Route"
REVIEW, SENIOR, APPROVED = "Task_UnderwriterReview", "Task_SeniorReview", "Gateway_Approved"
OFFER, DISBURSE = "Task_SendOffer", "Task_Disburse"
REMINDER, DEADLINE, PAYOUT = "Boundary_ReviewReminder", "Boundary_ReviewDeadline", "Boundary_PayoutRejected"
AUTO, REJECT = "Gateway_OfferMerge", "EndEvent_RejectedByChecks"


class Incident(Exception):
    """No single answer at a gateway: a null condition, or nothing true and no default flow."""


def _kind(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _leaving(node_id: str) -> list[ET.Element]:
    return [f for f in PROCESS.findall("bpmn:sequenceFlow", NS) if f.get("sourceRef") == node_id]


def _targets(node_id: str) -> list[str]:
    return [f.get("targetRef") for f in _leaving(node_id)]


def _condition(flow: ET.Element) -> str | None:
    cond = flow.find("bpmn:conditionExpression", NS)
    return None if cond is None else cond.text.strip()


def _ext(node_id: str, name: str) -> ET.Element | None:
    return NODES[node_id].find(f"bpmn:extensionElements/zeebe:{name}", NS)


def _mappings(node_id: str, kind: str) -> list[tuple[str, str]]:
    io = _ext(node_id, "ioMapping")
    return [] if io is None else [(m.get("source"), m.get("target")) for m in io.findall(f"zeebe:{kind}", NS)]


def _timer(node_id: str) -> tuple[str, str]:
    definition = NODES[node_id].find("bpmn:timerEventDefinition", NS)
    (value,) = list(definition)
    return _kind(value), value.text.strip()


def _job_types() -> dict[str, tuple[str, str]]:
    found = {}
    for node_id in NODES:
        task = _ext(node_id, "taskDefinition")
        if task is not None:
            found[node_id] = (task.get("type"), task.get("retries"))
    return found


def gateway(node_id: str, variables: dict) -> str:
    """Target of the first flow whose condition is true, in XML order, else the default flow."""
    default = NODES[node_id].get("default")
    for flow in _leaving(node_id):
        if flow.get("id") == default:
            continue
        outcome = evaluate(_condition(flow), variables)
        if outcome is True:
            return flow.get("targetRef")
        if outcome is not False:
            raise Incident(f"{flow.get('id')} is neither true nor false")
    if default is None:
        raise Incident("no condition is true and there is no default flow")
    return FLOWS[default].get("targetRef")


# ---- structure ---------------------------------------------------------------------------------


def test_model_passes_the_structural_validator():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []


def test_process_is_executable_with_the_id_the_script_starts():
    assert PROCESS.get("id") == camunda_ops.PROCESS_ID == "loan-approval-week1"
    assert PROCESS.get("isExecutable") == "true"
    assert BPMN.name == camunda_ops.MODEL_NAME


def test_element_counts():
    counts: dict[str, int] = {}
    for el in NODES.values():
        counts[_kind(el)] = counts.get(_kind(el), 0) + 1
    assert counts == {
        "startEvent": 1, "endEvent": 7, "serviceTask": 5, "scriptTask": 1, "userTask": 2,
        "parallelGateway": 2, "exclusiveGateway": 4, "eventBasedGateway": 1,
        "intermediateCatchEvent": 3, "boundaryEvent": 3,
    }
    assert len(NODES) == 29 and len(FLOWS) == 28


def test_incoming_and_outgoing_references_agree_with_the_sequence_flows():
    for node_id, node in NODES.items():
        incoming = {el.text for el in node.findall("bpmn:incoming", NS)}
        outgoing = {el.text for el in node.findall("bpmn:outgoing", NS)}
        assert incoming == {i for i, f in FLOWS.items() if f.get("targetRef") == node_id}, node_id
        assert outgoing == {i for i, f in FLOWS.items() if f.get("sourceRef") == node_id}, node_id


def test_every_node_can_be_reached_from_the_start():
    attached: dict[str, list[str]] = {}
    for node_id, node in NODES.items():
        if _kind(node) == "boundaryEvent":
            attached.setdefault(node.get("attachedToRef"), []).append(node_id)
    seen, todo = set(), ["StartEvent_ApplicationReceived"]
    while todo:
        node_id = todo.pop()
        if node_id not in seen:
            seen.add(node_id)
            todo += _targets(node_id) + attached.get(node_id, [])
    assert seen == set(NODES)


def test_both_checks_run_in_parallel_and_are_joined_before_classifying():
    assert _kind(NODES["Gateway_ChecksSplit"]) == _kind(NODES["Gateway_ChecksJoin"]) == "parallelGateway"
    assert _targets("Gateway_ChecksSplit") == [CREDIT, IDENTITY]
    assert _targets(CREDIT) == _targets(IDENTITY) == ["Gateway_ChecksJoin"]
    assert _targets("Gateway_ChecksJoin") == [CLASSIFY]
    assert _targets(CLASSIFY) == [ROUTE]


def test_job_types_and_retries():
    assert _job_types() == {
        CREDIT: ("check-credit-score", "3"),
        IDENTITY: ("verify-identity", "3"),
        "Task_RemindUnderwriter": ("remind-underwriter", "3"),
        OFFER: ("send-loan-offer", "3"),
        DISBURSE: ("disburse-loan", "5"),
    }


def test_reviews_are_camunda_user_tasks():
    for node_id, group in ((REVIEW, "underwriters"), (SENIOR, "senior-underwriters")):
        assert _ext(node_id, "userTask") is not None
        assert _ext(node_id, "assignmentDefinition").get("candidateGroups") == group


def test_mappings():
    assert _mappings(CREDIT, "input") == [
        ("=application.applicantName", "applicant"), ("=application.loanAmount", "amount"),
        ("=applicationId", "reference")]
    assert _mappings(CREDIT, "output") == [("=creditReport.score", "creditScore"), ("=creditReport.bureau", "creditBureau")]
    assert _mappings(IDENTITY, "input") == [("=application.applicantName", "applicant")]
    assert _mappings(IDENTITY, "output") == [("=identity.verified", "identityVerified")]
    assert _mappings(OFFER, "input") == [
        ("=application.applicantName", "applicant"), ("=application.loanAmount", "amount"),
        ('=get or else(offerValidity, "P14D")', "validFor")]
    assert _mappings(DISBURSE, "input") == [("=applicationId", "reference"), ("=application.loanAmount", "amount")]
    assert _mappings(DISBURSE, "output") == [("=payout.transactionId", "payoutReference")]


def test_the_two_parallel_checks_write_different_variables():
    credit = {t for _, t in _mappings(CREDIT, "output")}
    identity = {t for _, t in _mappings(IDENTITY, "output")}
    assert credit and identity and not credit & identity


def test_every_expression_parses_in_the_stand_in():
    expressions = [c.text.strip() for c in PROCESS.iter(f"{{{NS['bpmn']}}}conditionExpression")]
    expressions.append(_ext(CLASSIFY, "script").get("expression"))
    expressions += [_timer(n)[1] for n in (REMINDER, DEADLINE, "Catch_OfferExpired")]
    for node_id in NODES:
        expressions += [s for s, _ in _mappings(node_id, "input") + _mappings(node_id, "output")]
    expressions += [s.get("correlationKey") for s in ROOT.iterfind(".//zeebe:subscription", NS)]
    # 4 conditions, 1 script, 3 timers, 7 input + 4 output mappings (3+1+1+3+2 and 2+1+1), 2 correlation keys
    assert len(expressions) == 4 + 1 + 3 + 10 + 4 + 2
    for expression in expressions:
        assert expression.startswith("="), expression
        parse(expression[1:])


# ---- routing -------------------------------------------------------------------------------------


def classify(variables: dict) -> object:
    script = _ext(CLASSIFY, "script")
    assert script.get("resultVariable") == "riskBand"
    return evaluate(script.get("expression"), variables)


def route(score, verified, application) -> str:
    variables = {"application": application}
    if score is not ...:
        variables["creditScore"] = score
    if verified is not ...:
        variables["identityVerified"] = verified
    variables["riskBand"] = classify(variables)
    return gateway(ROUTE, variables)


def test_the_routing_gateway_checks_reject_then_auto_and_defaults_to_a_person():
    assert _targets(ROUTE) == [REJECT, AUTO, REVIEW]
    assert FLOWS[NODES[ROUTE].get("default")].get("targetRef") == REVIEW


@pytest.mark.parametrize("score, verified, application, expected", [
    (450, True, {"loanAmount": 500, "employmentType": "employed"}, REJECT),
    (800, False, {"loanAmount": 500, "employmentType": "employed"}, REJECT),
    (450, ..., {}, REJECT),
    (720, True, {"loanAmount": 8000, "employmentType": "employed"}, AUTO),
    (700, True, {"loanAmount": 10000}, AUTO),
    (720, True, {"loanAmount": 10001, "employmentType": "employed"}, REVIEW),
    (720, True, {"loanAmount": 18000, "employmentType": "employed"}, REVIEW),
    (720, True, {"loanAmount": 8000, "employmentType": "self-employed"}, REVIEW),
    (699, True, {"loanAmount": 500, "employmentType": "employed"}, REVIEW),
    (500, True, {"loanAmount": 500, "employmentType": "employed"}, REVIEW),
    (..., True, {"loanAmount": 500, "employmentType": "employed"}, REVIEW),
    (None, True, {"loanAmount": 500}, REVIEW),
    (720, ..., {"loanAmount": 500}, REVIEW),
    (720, None, {"loanAmount": 500}, REVIEW),
    (720, True, {}, REVIEW),
    (720, True, {"loanAmount": None}, REVIEW),
])
def test_routing_table(score, verified, application, expected):
    assert route(score, verified, application) == expected


def test_missing_or_null_inputs_never_make_a_routing_condition_null():
    conditions = [_condition(f) for f in _leaving(ROUTE) if _condition(f)]
    for band in ("low", "medium", "high", "unknown"):
        for verified in ({}, {"identityVerified": None}, {"identityVerified": True}, {"identityVerified": False}):
            for application in ({}, {"loanAmount": None}, {"loanAmount": 100}, {"loanAmount": 99999}):
                variables = {"riskBand": band, "application": application, **verified}
                for condition in conditions:
                    assert evaluate(condition, variables) in (True, False), (condition, variables)


@pytest.mark.parametrize("score, verified, application", [
    (720, "true", {"loanAmount": 500}),
    (720, True, {"loanAmount": "500"}),
])
def test_wrong_typed_input_stops_at_the_routing_gateway(score, verified, application):
    with pytest.raises(Incident):
        route(score, verified, application)


# ---- the approval gateway -------------------------------------------------------------------------


def test_both_reviews_lead_to_the_same_approval_gateway():
    assert _targets(REVIEW) == _targets(SENIOR) == ["Gateway_ReviewMerge"]
    assert _targets("Gateway_ReviewMerge") == [APPROVED]


def test_the_approval_gateway_has_no_default_on_purpose():
    assert NODES[APPROVED].get("default") is None
    assert [_condition(f) for f in _leaving(APPROVED)] == ["= approved = true", "= approved = false"]


def test_a_boolean_decision_goes_one_of_two_ways():
    assert gateway(APPROVED, {"approved": True}) == AUTO
    assert gateway(APPROVED, {"approved": False}) == "EndEvent_RejectedByUnderwriter"


@pytest.mark.parametrize("variables", [{}, {"approved": None}, {"approved": "yes"}, {"approved": "true"}, {"approved": 1}])
def test_a_missing_or_non_boolean_decision_is_an_incident_and_never_a_silent_rejection(variables):
    with pytest.raises(Incident):
        gateway(APPROVED, variables)


# ---- timers, boundary events, messages --------------------------------------------------------------


def test_the_reminder_does_not_interrupt_and_the_deadline_does():
    for node_id in (REMINDER, DEADLINE):
        assert NODES[node_id].get("attachedToRef") == REVIEW
    assert NODES[REMINDER].get("cancelActivity") == "false"
    assert NODES[DEADLINE].get("cancelActivity", "true") == "true"
    assert _targets(REMINDER) == ["Task_RemindUnderwriter"]
    assert _targets(DEADLINE) == [SENIOR]


@pytest.mark.parametrize("node_id, kind, variable, default, override", [
    (REMINDER, "timeCycle", "reviewReminderCycle", "R3/P1D", "R2/PT1M"),
    (DEADLINE, "timeDuration", "reviewDeadline", "P5D", "PT5M"),
    ("Catch_OfferExpired", "timeDuration", "offerValidity", "P14D", "PT10M"),
])
def test_timers_have_a_default_that_a_start_variable_can_shorten(node_id, kind, variable, default, override):
    found_kind, expression = _timer(node_id)
    assert found_kind == kind
    assert evaluate(expression, {}) == default
    assert evaluate(expression, {variable: None}) == default
    assert evaluate(expression, {variable: override}) == override
    assert ISO_DURATION.match(default.split("/")[-1])


def _seconds(duration: str) -> int:
    match = ISO_DURATION.match(duration)
    assert match, duration
    date, _, time = duration[1:].partition("T")
    total = sum(int(n) * {"W": 604800, "D": 86400}[u] for n, u in re.findall(r"(\d+)([WD])", date))
    return total + sum(int(n) * {"H": 3600, "M": 60, "S": 1}[u] for n, u in re.findall(r"(\d+)([HMS])", time))


def _all_reminders_before_deadline(variables: dict) -> bool:
    """Assumes the first reminder fires one interval after the task starts (not verified)."""
    repeats, interval = evaluate(_timer(REMINDER)[1], variables).split("/")
    return int(repeats[1:]) * _seconds(interval) < _seconds(evaluate(_timer(DEADLINE)[1], variables))


def test_all_reminders_fall_before_the_deadline_with_defaults_and_with_the_sample_values():
    assert _all_reminders_before_deadline({})
    assert _all_reminders_before_deadline(_sample_start())


def test_the_offer_task_tells_the_worker_the_same_validity_the_timer_uses():
    assert dict((t, s) for s, t in _mappings(OFFER, "input"))["validFor"] == _timer("Catch_OfferExpired")[1]


def test_the_offer_waits_for_acceptance_refusal_or_expiry():
    assert _targets(OFFER) == ["Gateway_Response"]
    assert _targets("Gateway_Response") == ["Catch_Accepted", "Catch_Declined", "Catch_OfferExpired"]


@pytest.mark.parametrize("node_id, name", [("Catch_Accepted", "loan-offer-accepted"), ("Catch_Declined", "loan-offer-declined")])
def test_messages_are_correlated_on_the_application_id(node_id, name):
    ref = NODES[node_id].find("bpmn:messageEventDefinition", NS).get("messageRef")
    (message,) = [m for m in ROOT.findall("bpmn:message", NS) if m.get("id") == ref]
    assert message.get("name") == name
    key = message.find("bpmn:extensionElements/zeebe:subscription", NS).get("correlationKey")
    assert evaluate(key, {"applicationId": "A-7001"}) == "A-7001"


def test_a_rejected_payout_is_caught_as_a_business_error():
    boundary = NODES[PAYOUT]
    assert boundary.get("attachedToRef") == DISBURSE
    ref = boundary.find("bpmn:errorEventDefinition", NS).get("errorRef")
    (error,) = [e for e in ROOT.findall("bpmn:error", NS) if e.get("id") == ref]
    assert error.get("errorCode") == "PAYOUT_REJECTED"
    assert _targets(PAYOUT) == ["EndEvent_PayoutRejected"]


# ---- one instance with the doc's own sample data -----------------------------------------------------


def _json_blocks(path: Path) -> list[dict]:
    return [json.loads(b) for b in re.findall(r"```json\n(.*?)```", path.read_text(encoding="utf-8"), re.S)]


def _sample_start() -> dict:
    return next(b for b in _json_blocks(DOC) if "applicationId" in b)


def _sample_result(name: str) -> dict:
    return next(b for b in _json_blocks(DOC) if name in b)


def test_walk_the_sample_application_from_start_to_payout():
    process = Scope(_sample_start())
    for node_id, result in ((CREDIT, "creditReport"), (IDENTITY, "identity")):
        task = apply_input_mappings(process, _mappings(node_id, "input"))
        complete_job(task, _sample_result(result), _mappings(node_id, "output"))
    assert process.variables["creditScore"] == 720 and process.variables["identityVerified"] is True
    process.propagate("riskBand", classify(process.visible()))
    assert gateway(ROUTE, process.visible()) == REVIEW  # 18000 is above the automatic limit
    complete_job(apply_input_mappings(process, []), {"approved": True})
    assert gateway(APPROVED, process.visible()) == AUTO
    offer = apply_input_mappings(process, _mappings(OFFER, "input"))
    assert offer.variables == {"applicant": "Ada", "amount": 18000, "validFor": "PT10M"}
    payout = apply_input_mappings(process, _mappings(DISBURSE, "input"))
    assert payout.variables == {"reference": "A-7001", "amount": 18000}
    complete_job(payout, _sample_result("payout"), _mappings(DISBURSE, "output"))
    assert process.variables["payoutReference"] == "T-1"


# ---- diagram -------------------------------------------------------------------------------------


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


def _apart(a, b) -> bool:
    return a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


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


def test_boundary_events_sit_on_the_border_of_their_task():
    boxes = _boxes()
    for node_id in (REMINDER, DEADLINE, PAYOUT):
        x1, y1, x2, y2 = boxes[node_id]
        assert _on_border(((x1 + x2) / 2, (y1 + y2) / 2), boxes[NODES[node_id].get("attachedToRef")]), node_id


def test_shapes_do_not_overlap_apart_from_boundary_events_on_their_task():
    hosts = {frozenset((i, n.get("attachedToRef"))) for i, n in NODES.items() if _kind(n) == "boundaryEvent"}
    items = list(_boxes().items())
    for i, (a, box_a) in enumerate(items):
        for b, box_b in items[i + 1:]:
            if frozenset((a, b)) not in hosts:
                assert _apart(box_a, box_b), f"{a} overlaps {b}"


def test_labels_do_not_cover_shapes():
    boxes = _boxes()
    for label in ROOT.iterfind(".//bpmndi:BPMNLabel", NS):
        for name, box in boxes.items():
            assert _apart(_bounds(label), box), f"a label covers {name}"


# ---- docs, preview, snapshot ---------------------------------------------------------------------


def test_doc_names_every_named_node_job_type_message_and_timer():
    text = DOC.read_text(encoding="utf-8")
    for node in NODES.values():
        if node.get("name"):
            assert node.get("name") in text, node.get("name")
    needles = [t for t, _ in _job_types().values()] + [
        "loan-approval-week1", "loan-offer-accepted", "loan-offer-declined", "PAYOUT_REJECTED",
        "reviewReminderCycle", "reviewDeadline", "offerValidity", "R3/P1D", "P5D", "P14D", "timeToLive",
        "approved", "identityVerified", "riskBand", "payoutReference", "10000", "8.10",
    ]
    for needle in needles:
        assert needle in text, needle


def test_runbook_covers_the_failures_of_this_model():
    text = RUNBOOK.read_text(encoding="utf-8")
    for needle in (
        "JOB_NO_RETRIES", "UNHANDLED_ERROR_EVENT", "disburse-loan", "approved", "reviewDeadline", "correlation",
        "Operate", "Retry", "set-variables", "resolve", "cancel", "retries", "worker",
    ):
        assert needle in text, needle


def _documented_commands() -> list[list[str]]:
    commands = []
    for path in (DOC, RUNBOOK):
        for block in re.findall(r"```bash\n(.*?)```", path.read_text(encoding="utf-8"), re.S):
            for line in block.replace("\\\n", " ").splitlines():
                if line.startswith("python tools/camunda_ops.py "):
                    commands.append(shlex.split(line, comments=True)[2:])
    return commands


def test_every_documented_command_line_is_accepted_by_the_script():
    commands = _documented_commands()
    assert len(commands) >= 20
    parser = camunda_ops.build_parser()
    for argv in commands:
        args = parser.parse_args(argv)  # exits, and so fails the test, on anything the script does not accept
        text = getattr(args, "variables", "{}")
        if not text.startswith("@"):
            camunda_ops.json_object(text)


def test_every_subcommand_of_the_script_is_documented():
    (sub,) = [a for a in camunda_ops.build_parser()._actions if a.dest == "command"]
    assert set(sub.choices) == {argv[0] for argv in _documented_commands()}


@pytest.mark.parametrize("path", [DOC, RUNBOOK])
def test_docs_cite_sources_and_say_what_was_not_verified(path):
    text = path.read_text(encoding="utf-8")
    assert "## Sources" in text and "docs.camunda.io" in text
    assert "Not verified" in text and "live cluster" in text


def test_preview_image_is_a_png_and_the_doc_embeds_it():
    assert PREVIEW.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert f"diagrams/{PREVIEW.name}" in DOC.read_text(encoding="utf-8")


def test_day_7_snapshot_matches_the_cumulative_files():
    snapshot = Path("Day-7")
    pairs = [
        (BPMN, snapshot / BPMN.name),
        (DOC, snapshot / DOC.name),
        (RUNBOOK, snapshot / RUNBOOK.name),
        (PREVIEW, snapshot / "diagrams" / PREVIEW.name),
        (Path(".env.example"), snapshot / ".env.example"),
    ]
    pairs += [(Path("tools") / n, snapshot / n) for n in ("camunda_ops.py",)]
    pairs += [(Path("tests") / n, snapshot / "tests" / n) for n in ("test_camunda_ops.py",)]
    for original, copy in pairs:
        assert copy.read_bytes() == original.read_bytes(), copy
    assert (snapshot / "README.md").is_file() and (snapshot / "pytest.ini").is_file()


def test_day_7_snapshot_keeps_its_own_feel_stand_in_and_it_still_agrees():
    """Same as day 6: the stand-in grew on day 23, so the snapshot keeps the copy it had."""
    from snapshot_helpers import assert_old_stand_in_still_agrees

    snapshot = Path("Day-7")
    assert_old_stand_in_still_agrees(snapshot)
    assert "from feel_subset import" in (snapshot / "tests" / "test_feel_subset.py").read_text(encoding="utf-8")


def test_day_7_snapshot_keeps_its_own_validator_and_it_still_agrees_on_the_day_7_model():
    """The validator grew after day 7 (day 22 added call activity and subprocess rules, day 23 multi-instance rules), so the snapshot's copy is no
    longer byte-identical to tools/validate_bpmn.py. A snapshot is the work as of its day: what must hold is that the
    old copy still runs and gives the same verdict on the day 7 model as the current one."""
    import importlib.util

    from validate_bpmn import validate_bpmn as current

    spec = importlib.util.spec_from_file_location("day7_validate_bpmn", Path("Day-7") / "validate_bpmn.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    source = BPMN.read_text(encoding="utf-8")
    assert old.validate_bpmn(source) == current(source) == []
