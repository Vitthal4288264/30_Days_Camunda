"""Day 3: the first workflow model, its diagram geometry, the doc and the Day-3 snapshot."""

import xml.etree.ElementTree as ET
from pathlib import Path

from validate_bpmn import default_files, validate_bpmn

BPMN = Path("bpmn/day03_first_workflow.bpmn")
DOC = Path("docs/day03_first_workflow.md")
PREVIEW = Path("docs/diagrams/day03_first_workflow.png")
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "dc": "http://www.omg.org/spec/DD/20100524/DC",
    "di": "http://www.omg.org/spec/DD/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}
EXPECTED_PATH = [
    ("startEvent", "Order received"),
    ("serviceTask", "Check order data"),
    ("userTask", "Review order"),
    ("serviceTask", "Send confirmation"),
    ("endEvent", "Order confirmed"),
]


def _process(path: Path = BPMN) -> ET.Element:
    return ET.parse(path).getroot().find("bpmn:process", NS)


def _local(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _walk(process: ET.Element) -> list[tuple[str, str]]:
    """Follow the single outgoing flow from the start event to the end."""
    nodes = {el.get("id"): el for el in process if _local(el) not in ("sequenceFlow", "extensionElements")}
    next_of = {f.get("sourceRef"): f.get("targetRef") for f in process.findall("bpmn:sequenceFlow", NS)}
    current = next(i for i, el in nodes.items() if _local(el) == "startEvent")
    path = []
    while True:
        el = nodes[current]
        path.append((_local(el), el.get("name")))
        if current not in next_of:
            return path
        current = next_of[current]


def test_model_passes_the_structural_validator():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []


def test_flow_is_start_service_user_service_end():
    assert _walk(_process()) == EXPECTED_PATH


def test_one_none_start_event_and_flows_without_conditions():
    process = _process()
    starts = process.findall("bpmn:startEvent", NS)
    assert len(starts) == 1 and len(starts[0]) == 1  # only <outgoing>: no event definition
    assert process.findall(".//bpmn:conditionExpression", NS) == []


def test_process_is_executable_with_a_stable_id():
    process = _process()
    assert process.get("id") == "order-intake"
    assert process.get("isExecutable") == "true"


def test_service_tasks_have_distinct_job_types_and_the_first_sets_retries():
    tasks = _process().findall("bpmn:serviceTask", NS)
    definitions = [t.find("bpmn:extensionElements/zeebe:taskDefinition", NS) for t in tasks]
    assert all(d is not None for d in definitions)
    assert [d.get("type") for d in definitions] == ["check-order-data", "send-order-confirmation"]
    assert definitions[0].get("retries") == "3"


def test_user_task_is_a_camunda_user_task_with_a_candidate_group():
    task = _process().find("bpmn:userTask", NS)
    ext = task.find("bpmn:extensionElements", NS)
    assert ext.find("zeebe:userTask", NS) is not None  # without it, the job worker variant is used
    assert ext.find("zeebe:assignmentDefinition", NS).get("candidateGroups") == "order-reviewers"


def test_every_service_task_in_every_model_has_a_job_type():
    """Deploying a service task without a task definition type is rejected, so catch it early."""
    for path in default_files():
        for task in ET.parse(path).getroot().iter(f"{{{NS['bpmn']}}}serviceTask"):
            definition = task.find("bpmn:extensionElements/zeebe:taskDefinition", NS)
            assert definition is not None and definition.get("type"), f"{path}: {task.get('id')}"


def _bounds(el: ET.Element) -> tuple[float, float, float, float]:
    b = el.find("dc:Bounds", NS)
    x, y, w, h = (float(b.get(k)) for k in ("x", "y", "width", "height"))
    return x, y, x + w, y + h


def _on_border(point: tuple[float, float], box: tuple[float, float, float, float], tol: float = 1.0) -> bool:
    x, y = point
    x1, y1, x2, y2 = box
    inside = x1 - tol <= x <= x2 + tol and y1 - tol <= y <= y2 + tol
    well_inside = x1 + tol < x < x2 - tol and y1 + tol < y < y2 - tol
    return inside and not well_inside


def test_diagram_has_a_shape_for_every_node_and_an_edge_for_every_flow():
    root = ET.parse(BPMN).getroot()
    process = root.find("bpmn:process", NS)
    shapes = {s.get("bpmnElement") for s in root.iterfind(".//bpmndi:BPMNShape", NS)}
    edges = {e.get("bpmnElement") for e in root.iterfind(".//bpmndi:BPMNEdge", NS)}
    nodes = {el.get("id") for el in process if _local(el) not in ("sequenceFlow", "extensionElements")}
    flows = {f.get("id") for f in process.findall("bpmn:sequenceFlow", NS)}
    assert shapes == nodes
    assert edges == flows


def test_edges_run_from_the_border_of_the_source_to_the_border_of_the_target():
    root = ET.parse(BPMN).getroot()
    boxes = {s.get("bpmnElement"): _bounds(s) for s in root.iterfind(".//bpmndi:BPMNShape", NS)}
    for flow in root.iterfind(".//bpmn:sequenceFlow", NS):
        edge = next(e for e in root.iterfind(".//bpmndi:BPMNEdge", NS) if e.get("bpmnElement") == flow.get("id"))
        points = [(float(w.get("x")), float(w.get("y"))) for w in edge.findall("di:waypoint", NS)]
        assert len(points) >= 2, flow.get("id")
        assert _on_border(points[0], boxes[flow.get("sourceRef")]), f"{flow.get('id')} start"
        assert _on_border(points[-1], boxes[flow.get("targetRef")]), f"{flow.get('id')} end"


def test_shapes_do_not_overlap():
    root = ET.parse(BPMN).getroot()
    boxes = {s.get("bpmnElement"): _bounds(s) for s in root.iterfind(".//bpmndi:BPMNShape", NS)}
    items = list(boxes.items())
    for i, (a, (ax1, ay1, ax2, ay2)) in enumerate(items):
        for b, (bx1, by1, bx2, by2) in items[i + 1:]:
            assert ax2 <= bx1 or bx2 <= ax1 or ay2 <= by1 or by2 <= ay1, f"{a} overlaps {b}"


def test_doc_names_every_element_and_job_type():
    text = DOC.read_text(encoding="utf-8")
    for _, name in EXPECTED_PATH:
        assert name in text, name
    for needle in ("check-order-data", "send-order-confirmation", "order-intake", "zeebe:userTask"):
        assert needle in text, needle
    assert "## Sources" in text and "docs.camunda.io" in text


def test_preview_image_is_a_png_and_the_doc_embeds_it():
    assert PREVIEW.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert f"diagrams/{PREVIEW.name}" in DOC.read_text(encoding="utf-8")


def test_day_3_snapshot_matches_the_cumulative_files():
    snapshot = Path("Day-3")
    pairs = [
        (BPMN, snapshot / BPMN.name),
        (DOC, snapshot / DOC.name),
        (PREVIEW, snapshot / "diagrams" / PREVIEW.name),
    ]
    for original, copy in pairs:
        assert copy.read_bytes() == original.read_bytes(), copy
    assert (snapshot / "README.md").is_file()
