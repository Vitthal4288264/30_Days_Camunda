"""Day 4: the loan approval model, its four gateway types, its routing rules, the doc and the Day-4 snapshot.

The routing tests run the conditions from the model through a tiny stand-in evaluator that understands only
the FEEL subset the model uses (comparisons, and/or, true/false, strings, numbers). It is NOT Camunda's FEEL
engine, so it checks my reading of the rules, not the engine's behaviour.
"""

import ast
import itertools
import operator
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from validate_bpmn import validate_bpmn

BPMN = Path("bpmn/day04_loan_approval.bpmn")
DOC = Path("docs/day04_loan_approval.md")
PREVIEW = Path("docs/diagrams/day04_loan_approval.png")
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


def _kind(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _leaving(node_id: str) -> list[ET.Element]:
    """Outgoing flows in BPMN XML order, which is the order the docs say conditions are evaluated in."""
    return [f for f in PROCESS.findall("bpmn:sequenceFlow", NS) if f.get("sourceRef") == node_id]


def _entering(node_id: str) -> list[ET.Element]:
    return [f for f in FLOWS.values() if f.get("targetRef") == node_id]


def _by_name(name: str) -> ET.Element:
    return next(el for el in NODES.values() if el.get("name") == name)


def _condition(flow: ET.Element) -> str | None:
    cond = flow.find("bpmn:conditionExpression", NS)
    return None if cond is None else cond.text


# ---- stand-in evaluator for the FEEL subset used in the model -------------------------------------

_COMPARE = {
    ast.Eq: operator.eq, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
}


def feel(expression: str, variables: dict) -> bool:
    text = expression.strip()
    assert text.startswith("="), expression
    text = re.sub(r"(?<![<>=!])=(?!=)", "==", text[1:].strip())  # FEEL '=' compares, Python needs '=='
    text = re.sub(r"\btrue\b", "True", text)
    text = re.sub(r"\bfalse\b", "False", text)
    return bool(_eval(ast.parse(text, mode="eval").body, variables))


def _eval(node: ast.AST, variables: dict):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return variables[node.id]  # a missing variable raises: every case below sets all of them
    if isinstance(node, ast.BoolOp):
        results = [_eval(v, variables) for v in node.values]
        return all(results) if isinstance(node.op, ast.And) else any(results)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, variables)
        for op, right_node in zip(node.ops, node.comparators):
            right = _eval(right_node, variables)
            if not _COMPARE[type(op)](left, right):
                return False
            left = right
        return True
    raise AssertionError(f"unsupported expression part: {ast.dump(node)}")


def test_stand_in_evaluator_handles_the_forms_used():
    v = {"a": 5, "ok": True, "kind": "x"}
    assert feel("= a > 3 and ok = true", v) and not feel("= a >= 6 or ok = false", v)
    assert feel('= kind = "x"', v) and feel("= ok", v) and not feel('= kind = "y" or a <= 4', v)


# ---- structure ---------------------------------------------------------------------------------


def test_model_passes_the_structural_validator():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []


def test_process_is_executable_with_a_stable_id():
    assert PROCESS.get("id") == "loan-approval"
    assert PROCESS.get("isExecutable") == "true"


def test_the_model_uses_all_four_gateway_types():
    kinds = [_kind(el) for el in NODES.values()]
    assert kinds.count("parallelGateway") == 2
    assert kinds.count("inclusiveGateway") == 2
    assert kinds.count("exclusiveGateway") == 3
    assert kinds.count("eventBasedGateway") == 1


def test_parallel_gateways_split_into_two_checks_and_join_them():
    split, join = _by_name("Start both checks"), _by_name("Both checks done")
    assert len(_leaving(split.get("id"))) == 2 and len(_entering(split.get("id"))) == 1
    assert len(_entering(join.get("id"))) == 2 and len(_leaving(join.get("id"))) == 1
    assert all(_condition(f) is None for f in _leaving(split.get("id")))
    targets = {NODES[f.get("targetRef")].get("name") for f in _leaving(split.get("id"))}
    assert targets == {"Check credit score", "Verify identity"}


def test_inclusive_split_has_two_conditions_and_a_default_that_goes_straight_to_the_join():
    split, join = _by_name("Extra checks needed?"), _by_name("Extra checks done")
    flows = _leaving(split.get("id"))
    assert len(flows) == 3 and len(_entering(join.get("id"))) == 3
    default = FLOWS[split.get("default")]
    assert _condition(default) is None
    assert default.get("targetRef") == join.get("id")  # "no extra checks" skips both tasks
    assert [f for f in flows if _condition(f) is None] == [default]


def test_every_exclusive_gateway_with_a_split_has_a_default_flow():
    for node in NODES.values():
        if _kind(node) == "exclusiveGateway" and len(_leaving(node.get("id"))) > 1:
            assert node.get("default") in FLOWS, node.get("id")


def test_exclusive_merge_has_two_incoming_flows_and_one_outgoing():
    merge = NODES["Gateway_LoanApproved"]
    assert merge.get("name") is None
    assert len(_entering(merge.get("id"))) == 2 and len(_leaving(merge.get("id"))) == 1


def test_event_based_gateway_waits_for_two_messages_or_a_timer():
    gateway = _by_name("Applicant response?")
    events = [NODES[f.get("targetRef")] for f in _leaving(gateway.get("id"))]
    assert all(_kind(e) == "intermediateCatchEvent" for e in events)
    types = sorted(_kind(d) for e in events for d in e if _kind(d).endswith("EventDefinition"))
    assert types == ["messageEventDefinition", "messageEventDefinition", "timerEventDefinition"]
    timer = ROOT.find(".//bpmn:timerEventDefinition/bpmn:timeDuration", NS)
    assert timer.text == "P14D"


def test_messages_have_distinct_names_and_a_correlation_key_on_the_application_id():
    messages = ROOT.findall("bpmn:message", NS)
    assert sorted(m.get("name") for m in messages) == ["loan-offer-accepted", "loan-offer-declined"]
    for message in messages:
        assert message.find("bpmn:extensionElements/zeebe:subscription", NS).get("correlationKey") == "= applicationId"


def test_each_branch_after_the_event_gateway_ends_in_its_own_outcome():
    names = {
        e.get("name") for e in NODES.values() if _kind(e) == "endEvent"
    }
    assert names == {
        "Rejected by checks", "Rejected by underwriter", "Loan disbursed", "Offer declined", "Offer expired",
    }


def test_service_tasks_have_distinct_job_types():
    tasks = PROCESS.findall("bpmn:serviceTask", NS)
    types = [t.find("bpmn:extensionElements/zeebe:taskDefinition", NS).get("type") for t in tasks]
    assert types == [
        "check-credit-score", "verify-identity", "assess-collateral", "verify-income", "send-loan-offer",
        "disburse-loan",
    ]
    assert len(set(types)) == len(types)


def test_underwriter_review_is_a_camunda_user_task_with_a_candidate_group():
    ext = _by_name("Underwriter review").find("bpmn:extensionElements", NS)
    assert ext.find("zeebe:userTask", NS) is not None
    assert ext.find("zeebe:assignmentDefinition", NS).get("candidateGroups") == "underwriters"


# ---- routing rules -------------------------------------------------------------------------------


def _take(gateway_id: str, variables: dict) -> str:
    """Exclusive gateway: the first flow (in XML order) whose condition holds, else the default flow.

    Returns the id of the node that flow leads to.
    """
    for flow in _leaving(gateway_id):
        condition = _condition(flow)
        if condition is not None and feel(condition, variables):
            return flow.get("targetRef")
    return FLOWS[NODES[gateway_id].get("default")].get("targetRef")


def _risk(score, identity, amount):
    return {"creditScore": score, "identityVerified": identity, "loanAmount": amount}


REVIEW, APPROVED, REJECTED = "Task_UnderwriterReview", "Gateway_LoanApproved", "EndEvent_RejectedByChecks"


@pytest.mark.parametrize(
    "variables, expected",
    [
        (_risk(480, True, 5000), REJECTED),     # score too low
        (_risk(800, False, 5000), REJECTED),    # identity failed
        (_risk(499, True, 5000), REJECTED),
        (_risk(500, True, 5000), REVIEW),       # 500 is not under 500
        (_risk(700, True, 10000), APPROVED),    # both limits are inclusive
        (_risk(700, True, 10001), REVIEW),      # one over the amount limit
        (_risk(699, True, 10000), REVIEW),      # one under the score limit
        (_risk(750, True, 25000), REVIEW),      # good score, large loan
    ],
)
def test_risk_route(variables, expected):
    assert _take("Gateway_RiskRoute", variables) == expected


def test_reject_and_auto_approve_conditions_never_both_hold():
    """Mutually exclusive, so the order of the flows in the XML cannot change the outcome."""
    flows = {f.get("id"): _condition(f) for f in _leaving("Gateway_RiskRoute") if _condition(f)}
    reject, auto = flows["Flow_RouteToRejected"], flows["Flow_RouteToAutoApprove"]
    for score, identity, amount in itertools.product(range(300, 901, 25), (True, False), (1, 9999, 10000, 10001, 50000)):
        v = _risk(score, identity, amount)
        assert not (feel(reject, v) and feel(auto, v)), v


def test_underwriter_decision_routes():
    assert _take("Gateway_UnderwriterDecision", {"approved": True}) == APPROVED
    assert _take("Gateway_UnderwriterDecision", {"approved": False}) == "EndEvent_RejectedByUnderwriter"


@pytest.mark.parametrize(
    "secured, employment, amount, expected",
    [
        (False, "employed", 5000, set()),                                      # default flow
        (True, "employed", 5000, {"Assess collateral"}),
        (False, "self-employed", 5000, {"Verify income"}),
        (False, "employed", 25001, {"Verify income"}),
        (False, "employed", 25000, set()),                                     # not over 25,000
        (True, "self-employed", 30000, {"Assess collateral", "Verify income"}),  # inclusive: both
    ],
)
def test_inclusive_gateway_takes_every_matching_flow(secured, employment, amount, expected):
    variables = {"secured": secured, "employmentType": employment, "loanAmount": amount}
    gateway = _by_name("Extra checks needed?")
    taken = {
        NODES[f.get("targetRef")].get("name")
        for f in _leaving(gateway.get("id"))
        if _condition(f) is not None and feel(_condition(f), variables)
    }
    assert taken == expected
    if not taken:  # nothing matched: the default flow is taken, straight to the join
        assert FLOWS[gateway.get("default")].get("targetRef") == _by_name("Extra checks done").get("id")


# ---- diagram -------------------------------------------------------------------------------------


def _bounds(el: ET.Element) -> tuple[float, float, float, float]:
    b = el.find("dc:Bounds", NS)
    x, y, w, h = (float(b.get(k)) for k in ("x", "y", "width", "height"))
    return x, y, x + w, y + h


def _on_border(point, box, tol: float = 1.0) -> bool:
    x, y = point
    x1, y1, x2, y2 = box
    inside = x1 - tol <= x <= x2 + tol and y1 - tol <= y <= y2 + tol
    well_inside = x1 + tol < x < x2 - tol and y1 + tol < y < y2 - tol
    return inside and not well_inside


def _boxes() -> dict[str, tuple[float, float, float, float]]:
    return {s.get("bpmnElement"): _bounds(s) for s in ROOT.iterfind(".//bpmndi:BPMNShape", NS)}


def test_diagram_has_a_shape_for_every_node_and_an_edge_for_every_flow():
    shapes = {s.get("bpmnElement") for s in ROOT.iterfind(".//bpmndi:BPMNShape", NS)}
    edges = {e.get("bpmnElement") for e in ROOT.iterfind(".//bpmndi:BPMNEdge", NS)}
    assert shapes == set(NODES)
    assert edges == set(FLOWS)


def test_edges_run_from_the_border_of_the_source_to_the_border_of_the_target():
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


def test_exclusive_gateways_show_the_x_marker():
    for shape in ROOT.iterfind(".//bpmndi:BPMNShape", NS):
        if _kind(NODES[shape.get("bpmnElement")]) == "exclusiveGateway":
            assert shape.get("isMarkerVisible") == "true"


# ---- doc, preview, snapshot ----------------------------------------------------------------------


def test_doc_names_every_gateway_job_type_message_and_condition():
    text = DOC.read_text(encoding="utf-8")
    for node in NODES.values():
        if node.get("name"):
            assert node.get("name") in text, node.get("name")
    for needle in (
        "loan-approval", "check-credit-score", "verify-identity", "assess-collateral", "verify-income",
        "send-loan-offer", "disburse-loan", "loan-offer-accepted", "loan-offer-declined", "applicationId", "P14D",
        "= creditScore < 500 or identityVerified = false",
        "= creditScore >= 700 and identityVerified = true and loanAmount <= 10000",
        "= secured", "= approved", "zeebe:userTask",
    ):
        assert needle in text, needle
    assert "## Sources" in text and "docs.camunda.io" in text


def test_preview_image_is_a_png_and_the_doc_embeds_it():
    assert PREVIEW.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert f"diagrams/{PREVIEW.name}" in DOC.read_text(encoding="utf-8")


def test_day_4_snapshot_matches_the_cumulative_files():
    snapshot = Path("Day-4")
    pairs = [
        (BPMN, snapshot / BPMN.name),
        (DOC, snapshot / DOC.name),
        (PREVIEW, snapshot / "diagrams" / PREVIEW.name),
    ]
    for original, copy in pairs:
        assert copy.read_bytes() == original.read_bytes(), copy
    assert (snapshot / "README.md").is_file()
