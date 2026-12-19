"""Day 6: the conditional routing model, its mappings and FEEL expressions, its diagram, the docs and the Day-6 snapshot.

Every expression in the model is run through the stand-in in tools/feel_subset.py. It is NOT Camunda's engine
(feel-scala), so these tests check my reading of the 8.10 docs, not the engine's behaviour. Two assumptions are baked
in and not verified: the gateway stops at the first condition that is true, and a condition that is null raises an
incident (the incidents page says "a condition doesn't return true or false" does).
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from feel_subset import Scope, apply_input_mappings, complete_job, evaluate, parse
from validate_bpmn import validate_bpmn

BPMN = Path("bpmn/day06_conditional_routing.bpmn")
DOC = Path("docs/day06_conditional_routing.md")
NOTES = Path("docs/day06_feel_notes.md")
PREVIEW = Path("docs/diagrams/day06_conditional_routing.png")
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
CREDIT, CLASSIFY, ROUTE = "Task_CheckCreditScore", "Task_ClassifyRisk", "Gateway_Route"
DECLINE, SENIOR, STANDARD, APPROVE = (
    "Task_SendDeclineNotice", "Task_SeniorReview", "Task_UnderwriterReview", "Task_SendApprovalNotice",
)


class Incident(Exception):
    """A condition was neither true nor false (null), which the incidents page says raises an incident."""


def _kind(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _by_name(name: str) -> ET.Element:
    return next(el for el in NODES.values() if el.get("name") == name)


def _leaving(node_id: str) -> list[ET.Element]:
    """Outgoing flows in BPMN XML order, the order the docs say conditions are evaluated in."""
    return [f for f in PROCESS.findall("bpmn:sequenceFlow", NS) if f.get("sourceRef") == node_id]


def _condition(flow: ET.Element) -> str | None:
    cond = flow.find("bpmn:conditionExpression", NS)
    return None if cond is None else cond.text.strip()


def _mappings(node_id: str, kind: str) -> list[tuple[str, str]]:
    io = NODES[node_id].find("bpmn:extensionElements/zeebe:ioMapping", NS)
    return [] if io is None else [(m.get("source"), m.get("target")) for m in io.findall(f"zeebe:{kind}", NS)]


def _script() -> ET.Element:
    return NODES[CLASSIFY].find("bpmn:extensionElements/zeebe:script", NS)


def _flows_by_target() -> dict[str, ET.Element]:
    return {f.get("targetRef"): f for f in _leaving(ROUTE)}


# ---- structure ---------------------------------------------------------------------------------


def test_model_passes_the_structural_validator():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []


def test_process_is_executable_with_a_stable_id():
    assert PROCESS.get("id") == "conditional-routing"
    assert PROCESS.get("isExecutable") == "true"


def test_element_counts():
    counts: dict[str, int] = {}
    for el in NODES.values():
        counts[_kind(el)] = counts.get(_kind(el), 0) + 1
    assert counts == {
        "startEvent": 1, "serviceTask": 3, "scriptTask": 1, "userTask": 2, "exclusiveGateway": 1, "endEvent": 4,
    }
    assert len(FLOWS) == 11


def test_main_path_is_start_credit_classify_route():
    order = ["StartEvent_ApplicationReceived", CREDIT, CLASSIFY, ROUTE]
    for a, b in zip(order, order[1:]):
        assert [f.get("targetRef") for f in _leaving(a)] == [b]


def test_service_tasks_have_distinct_job_types():
    types = {
        node_id: NODES[node_id].find("bpmn:extensionElements/zeebe:taskDefinition", NS).get("type")
        for node_id in (CREDIT, DECLINE, APPROVE)
    }
    assert types == {CREDIT: "check-credit-score", DECLINE: "send-decline-notice", APPROVE: "send-approval-notice"}


def test_the_two_reviews_are_camunda_user_tasks_for_different_groups():
    groups = {}
    for node_id in (SENIOR, STANDARD):
        ext = NODES[node_id].find("bpmn:extensionElements", NS)
        assert ext.find("zeebe:userTask", NS) is not None, node_id
        groups[node_id] = ext.find("zeebe:assignmentDefinition", NS).get("candidateGroups")
    assert groups == {SENIOR: "senior-underwriters", STANDARD: "underwriters"}


def test_each_route_ends_in_its_own_outcome():
    ends = {"Declined", "Senior review done", "Review done", "Approved automatically"}
    assert {el.get("name") for el in NODES.values() if _kind(el) == "endEvent"} == ends


# ---- every expression parses in the stand-in -----------------------------------------------------


def _all_expressions() -> list[str]:
    found = [c.text.strip() for c in PROCESS.iter(f"{{{NS['bpmn']}}}conditionExpression")]
    found.append(_script().get("expression"))
    for node_id in NODES:
        found += [s for s, _ in _mappings(node_id, "input") + _mappings(node_id, "output") if s]
    return found


def test_every_expression_in_the_model_is_feel_and_parses_in_the_stand_in():
    expressions = _all_expressions()
    # 3 conditions, 1 script, 3 + 2 credit check mappings, 3 decline notice mappings, 2 approval notice mappings
    assert len(expressions) == 3 + 1 + 5 + 3 + 2
    for expression in expressions:
        assert expression.startswith("="), expression
        parse(expression[1:])


# ---- the mappings --------------------------------------------------------------------------------


def test_credit_check_inputs_flatten_what_the_worker_needs_into_local_variables():
    assert _mappings(CREDIT, "input") == [
        ("=application.applicantName", "applicant"),
        ("=application.loanAmount", "amount"),
        ("=applicationId", "reference"),
    ]


def test_credit_check_outputs_merge_only_the_score_and_the_bureau():
    assert _mappings(CREDIT, "output") == [
        ("=creditReport.score", "creditScore"),
        ("=creditReport.bureau", "creditBureau"),
    ]


def test_decline_notice_builds_a_salutation_from_an_earlier_mapping_target():
    local = apply_input_mappings(Scope({"application": {"applicantName": "Ada"}}), _mappings(DECLINE, "input"))
    assert local.variables == {"applicant": "Ada", "salutation": "Dear Ada,", "reason": "credit risk too high"}
    targets = [t for _, t in _mappings(DECLINE, "input")]
    assert targets.index("salutation") > targets.index("applicant")  # the order is what makes it work


def test_approval_notice_gets_the_applicant_and_the_amount():
    process = Scope({"application": {"applicantName": "Ada", "loanAmount": 8000}})
    local = apply_input_mappings(process, _mappings(APPROVE, "input"))
    assert local.variables == {"applicant": "Ada", "amount": 8000}


def test_mapping_targets_never_reuse_the_name_of_a_process_variable_the_model_reads():
    """A local variable blocks later writes of the same name (Variables page), so locals get their own names."""
    reads = {"application", "applicationId", "creditScore", "creditBureau", "riskBand"}
    for node_id in (CREDIT, DECLINE, APPROVE):
        assert not {t.split(".")[0] for _, t in _mappings(node_id, "input")} & reads, node_id


# ---- risk classification -------------------------------------------------------------------------


def classify(variables: dict) -> object:
    return evaluate(_script().get("expression"), variables)


def test_the_script_task_writes_its_result_to_risk_band():
    assert _script().get("resultVariable") == "riskBand"


@pytest.mark.parametrize("variables, band", [
    ({"creditScore": 800}, "low"), ({"creditScore": 700}, "low"), ({"creditScore": 699}, "medium"),
    ({"creditScore": 500}, "medium"), ({"creditScore": 499}, "high"), ({"creditScore": 0}, "high"),
    ({"creditScore": 720.5}, "low"),
    ({}, "unknown"), ({"creditScore": None}, "unknown"), ({"creditScore": "720"}, "unknown"),
    ({"creditScore": True}, "unknown"),
])
def test_risk_band_by_score_with_a_missing_or_wrong_typed_score_never_falling_into_high(variables, band):
    assert classify(variables) == band


# ---- the routing gateway -------------------------------------------------------------------------


def route(variables: dict) -> str:
    """Take the first flow whose condition is true, in XML order; otherwise the default flow."""
    gateway = NODES[ROUTE]
    for flow in _leaving(ROUTE):
        if flow.get("id") == gateway.get("default"):
            continue
        outcome = evaluate(_condition(flow), variables)
        if outcome is True:
            return flow.get("targetRef")
        if outcome is not False:
            raise Incident(flow.get("id"))
    return FLOWS[gateway.get("default")].get("targetRef")


def decide(score, application) -> str:
    variables = {"application": application}
    if score is not ...:
        variables["creditScore"] = score
    variables["riskBand"] = classify(variables)
    return route(variables)


def test_the_gateway_has_three_conditions_in_priority_order_and_the_default_is_the_standard_review():
    gateway = NODES[ROUTE]
    flows = _leaving(ROUTE)
    assert [f.get("targetRef") for f in flows if _condition(f)] == [DECLINE, SENIOR, APPROVE]
    default = FLOWS[gateway.get("default")]
    assert default.get("targetRef") == STANDARD
    assert _condition(default) is None


@pytest.mark.parametrize("score, application, expected", [
    (450, {"loanAmount": 5000, "employmentType": "employed"}, DECLINE),
    (499, {"loanAmount": 100, "employmentType": "employed"}, DECLINE),
    (450, {}, DECLINE),  # a decline does not wait for the rest of the data
    (720, {"loanAmount": 8000, "employmentType": "employed"}, APPROVE),
    (720, {"loanAmount": 10000, "employmentType": "employed"}, APPROVE),
    (720, {"loanAmount": 10001, "employmentType": "employed"}, STANDARD),
    (720, {"loanAmount": 25000, "employmentType": "employed"}, STANDARD),
    (720, {"loanAmount": 25001, "employmentType": "employed"}, SENIOR),
    (720, {"loanAmount": 8000, "employmentType": "self-employed"}, SENIOR),  # beats the auto-approve rule
    (720, {"loanAmount": 8000}, APPROVE),  # no employment type is not "self-employed"
    (600, {"loanAmount": 5000, "employmentType": "employed"}, STANDARD),
    (600, {"loanAmount": 30000, "employmentType": "employed"}, SENIOR),
    (600, {"loanAmount": 5000, "employmentType": "self-employed"}, SENIOR),
    (..., {"loanAmount": 5000, "employmentType": "employed"}, SENIOR),  # no score at all
    (None, {"loanAmount": 5000, "employmentType": "employed"}, SENIOR),
    (720, {"employmentType": "employed"}, SENIOR),  # no loan amount
    (720, {"loanAmount": None, "employmentType": "employed"}, SENIOR),
    (600, {}, SENIOR),
])
def test_routing_table(score, application, expected):
    assert decide(score, application) == expected


def test_no_condition_is_ever_null_for_a_missing_or_null_input():
    """Each condition on its own gives true or false for every band and for a missing, null or numeric amount."""
    amounts = [{}, {"loanAmount": None}, {"loanAmount": 0}, {"loanAmount": 10000}, {"loanAmount": 25001}]
    employment = [{}, {"employmentType": None}, {"employmentType": "employed"}, {"employmentType": "self-employed"}]
    conditions = [_condition(f) for f in _leaving(ROUTE) if _condition(f)]
    assert len(conditions) == 3
    for band in ("low", "medium", "high", "unknown"):
        for a in amounts:
            for e in employment:
                variables = {"riskBand": band, "application": {**a, **e}}
                for condition in conditions:
                    assert evaluate(condition, variables) in (True, False), (condition, variables)


def test_an_amount_of_the_wrong_type_ends_in_an_incident_instead_of_a_silent_route():
    application = {"loanAmount": "8000", "employmentType": "employed"}
    for score in (600, 720):
        with pytest.raises(Incident):
            decide(score, application)
    assert decide(450, application) == DECLINE  # decided before the bad amount is looked at


def test_senior_review_is_checked_before_auto_approve_on_purpose():
    """The senior review rule is checked before auto-approve on purpose: a self-employed low-risk small loan must not skip it."""
    variables = {"riskBand": "low", "application": {"loanAmount": 5000, "employmentType": "self-employed"}}
    senior, auto = (_condition(f) for f in _leaving(ROUTE) if f.get("targetRef") in (SENIOR, APPROVE))
    assert evaluate(senior, variables) is True
    assert evaluate(auto, variables) is True  # both are true, so only the XML order decides
    assert route(variables) == SENIOR


# ---- one instance, start to finish ----------------------------------------------------------------


def test_walk_one_application_through_mappings_script_and_gateway():
    process = Scope({
        "applicationId": "A-1001",
        "application": {"applicantName": "Ada", "loanAmount": 8000, "employmentType": "employed"},
    })
    task = apply_input_mappings(process, _mappings(CREDIT, "input"))
    assert task.variables == {"applicant": "Ada", "amount": 8000, "reference": "A-1001"}
    report = {"score": 720, "bureau": "ExampleBureau", "reportDate": "2026-12-03"}
    complete_job(task, {"creditReport": report}, _mappings(CREDIT, "output"))
    assert process.variables.keys() == {"applicationId", "application", "creditScore", "creditBureau"}
    process.propagate("riskBand", classify(process.visible()))  # script task result, no output mapping
    assert process.variables["riskBand"] == "low"
    assert route(process.visible()) == APPROVE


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


def test_shapes_do_not_overlap():
    items = list(_boxes().items())
    for i, (a, (ax1, ay1, ax2, ay2)) in enumerate(items):
        for b, (bx1, by1, bx2, by2) in items[i + 1:]:
            assert ax2 <= bx1 or bx2 <= ax1 or ay2 <= by1 or by2 <= ay1, f"{a} overlaps {b}"


def test_labels_do_not_cover_shapes():
    boxes = _boxes()
    for label in ROOT.iterfind(".//bpmndi:BPMNLabel", NS):
        lx1, ly1, lx2, ly2 = _bounds(label)
        for name, (bx1, by1, bx2, by2) in boxes.items():
            assert lx2 <= bx1 or bx2 <= lx1 or ly2 <= by1 or by2 <= ly1, f"a label covers {name}"


def test_gateway_branches_read_top_to_bottom_in_the_order_the_conditions_are_evaluated():
    boxes = _boxes()
    order = [f.get("targetRef") for f in _leaving(ROUTE) if _condition(f)]
    ys = [boxes[t][1] for t in order]
    assert ys == sorted(ys)
    assert boxes[STANDARD][1] > boxes[order[1]][1] and boxes[STANDARD][1] < boxes[order[2]][1]


# ---- docs, preview, snapshot ---------------------------------------------------------------------


def test_doc_names_every_node_job_type_mapping_and_condition():
    text = DOC.read_text(encoding="utf-8")
    for node in NODES.values():
        assert node.get("name") in text, node.get("name")
    for needle in (
        "conditional-routing", "check-credit-score", "send-decline-notice", "send-approval-notice",
        "candidateGroups", "creditReport", "creditScore", "creditBureau", "riskBand", "salutation",
        "is defined(application.loanAmount)", 'riskBand = "high"', "25000", "10000", "zeebe:script",
        "resultVariable", "ioMapping", "default flow", "incident",
    ):
        assert needle in text, needle
    assert "## Sources" in text and "docs.camunda.io" in text


def test_doc_says_what_was_not_verified():
    text = DOC.read_text(encoding="utf-8")
    assert "## What was checked and what was not" in text
    assert "Not verified" in text and "Camunda Modeler itself" in text and "feel-scala" in text


def test_feel_notes_cover_the_topics_of_the_day():
    text = NOTES.read_text(encoding="utf-8")
    for heading in (
        "## Expressions and static values", "## Variables and scopes", "## Input and output mappings",
        "## FEEL data types", "## Null and three-valued logic", "## Conditions", "## Sources",
    ):
        assert heading in text, heading
    for needle in ("`null`", "instance of", "is defined", "get or else", "if ", "backtick", "docs.camunda.io"):
        assert needle in text, needle


def test_preview_image_is_a_png_and_the_doc_embeds_it():
    assert PREVIEW.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert f"diagrams/{PREVIEW.name}" in DOC.read_text(encoding="utf-8")


def test_day_6_snapshot_matches_the_cumulative_files():
    snapshot = Path("Day-6")
    pairs = [
        (BPMN, snapshot / BPMN.name),
        (DOC, snapshot / DOC.name),
        (NOTES, snapshot / NOTES.name),
        (PREVIEW, snapshot / "diagrams" / PREVIEW.name),
    ]
    for original, copy in pairs:
        assert copy.read_bytes() == original.read_bytes(), copy
    assert (snapshot / "README.md").is_file()


def test_day_6_snapshot_keeps_its_own_feel_stand_in_and_it_still_agrees():
    """The stand-in grew on day 23 (lists, contexts, filters, count), so the snapshot's copy and test file are no
    longer byte-identical to tools/ and tests/. The old copy must still load and answer the day 6 slice the same way."""
    from snapshot_helpers import assert_old_stand_in_still_agrees

    snapshot = Path("Day-6")
    assert_old_stand_in_still_agrees(snapshot)
    assert "from feel_subset import" in (snapshot / "tests" / "test_feel_subset.py").read_text(encoding="utf-8")
