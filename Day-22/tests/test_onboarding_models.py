"""Day 22: the customer onboarding models, the new validator rules, and a stand-in walk through parent and child.

The walk is NOT the Camunda engine. It follows the model graph, evaluates gateway conditions with the FEEL stand-in
from day 6 and applies call activity mappings the way the 8.10 call activity and variables pages describe them. It
checks that my models fit together (the child's error code is the one the parent catches, the child sees only what is
mapped in, only what is mapped out comes back). It says nothing about how the engine behaves. One step is my reading
and not a sentence from the docs: when an interrupting event subprocess inside an embedded subprocess completes, the
embedded subprocess completes and its outgoing flow is taken.

This file is copied into Day-22/tests with the MODELS line pointing at that folder, so keep it free of repo-only paths.
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from feel_subset import Scope, evaluate
from validate_bpmn import called_process_ids, main, process_ids, validate_bpmn

MODELS = Path(__file__).resolve().parents[1]
ONBOARDING = MODELS / "day22_customer_onboarding.bpmn"
IDENTITY = MODELS / "day22_identity_verification.bpmn"
VALIDATION = MODELS / "day09_customer_validation.bpmn"
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "dc": "http://www.omg.org/spec/DD/20100524/DC",
    "di": "http://www.omg.org/spec/DD/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}


def _local(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _root(path: Path) -> ET.Element:
    return ET.parse(path).getroot()


def _process(path: Path) -> ET.Element:
    return _root(path).find("bpmn:process", NS)


def _by_name(scope: ET.Element, name: str) -> ET.Element:
    return next(el for el in scope.iter() if el.get("name") == name)


def _mappings(el: ET.Element, kind: str) -> list[tuple[str, str]]:
    io = el.find("bpmn:extensionElements/zeebe:ioMapping", NS)
    return [(m.get("source"), m.get("target")) for m in (io.findall(f"zeebe:{kind}", NS) if io is not None else [])]


def _called(call: ET.Element) -> ET.Element:
    return call.find("bpmn:extensionElements/zeebe:calledElement", NS)


def _job_types(scope: ET.Element) -> list[str]:
    return [t.get("type") for t in scope.iterfind(".//zeebe:taskDefinition", NS)]


# ---------------------------------------------------------------------------------------------------------------
# the new validator rules, each with a small broken model
# ---------------------------------------------------------------------------------------------------------------

DECLARATIONS = (
    'xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:zeebe="http://camunda.org/schema/zeebe/1.0" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
)
MAIN_PATH = (
    '<bpmn:startEvent id="s"/>{middle}<bpmn:endEvent id="e"/>'
    '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="{first}"/>'
    '<bpmn:sequenceFlow id="f2" sourceRef="{first}" targetRef="e"/>'
)


def model(middle: str, first: str = "t", extra: str = "", top: str = "") -> str:
    path = MAIN_PATH.format(middle=middle, first=first)
    return (
        f"<bpmn:definitions {DECLARATIONS}>{top}"
        f'<bpmn:process id="p" isExecutable="true">{path}{extra}</bpmn:process></bpmn:definitions>'
    )


TASK = '<bpmn:serviceTask id="t"/>'
TIMER = "<bpmn:timerEventDefinition><bpmn:timeDuration>PT5M</bpmn:timeDuration></bpmn:timerEventDefinition>"


def event_subprocess(definition: str = TIMER, start: str = "", sid: str = "es", starts: int = 1) -> str:
    start_events = "".join(
        f'<bpmn:startEvent id="{sid}_s{i}" {start}>{definition if i == 0 else ""}</bpmn:startEvent>' for i in range(starts)
    )
    return (
        f'<bpmn:subProcess id="{sid}" triggeredByEvent="true">{start_events}<bpmn:endEvent id="{sid}_e"/>'
        f'<bpmn:sequenceFlow id="{sid}_f" sourceRef="{sid}_s0" targetRef="{sid}_e"/></bpmn:subProcess>'
    )


def embedded(start_definition: str = "", starts: int = 1) -> str:
    start_events = "".join(
        f'<bpmn:startEvent id="sp_s{i}">{start_definition if i == 0 else ""}</bpmn:startEvent>' for i in range(starts)
    )
    return (
        f'<bpmn:subProcess id="sp">{start_events}<bpmn:endEvent id="sp_e"/>'
        '<bpmn:sequenceFlow id="sp_f" sourceRef="sp_s0" targetRef="sp_e"/></bpmn:subProcess>'
    )


def call(called: str = '<zeebe:calledElement processId="child"/>') -> str:
    return f'<bpmn:callActivity id="t"><bpmn:extensionElements>{called}</bpmn:extensionElements></bpmn:callActivity>'


def test_the_plain_models_used_below_are_valid():
    assert validate_bpmn(model(TASK)) == []
    assert validate_bpmn(model(TASK, extra=event_subprocess())) == []
    assert validate_bpmn(model(embedded(), first="sp")) == []
    assert validate_bpmn(model(call())) == []


@pytest.mark.parametrize(
    "called, fragment",
    [
        ("", "has no zeebe:calledElement"),
        ('<zeebe:calledElement bindingType="latest"/>', "without a processId"),
        ('<zeebe:calledElement processId="  "/>', "without a processId"),
        ('<zeebe:calledElement processId="c" bindingType="newest"/>', "unknown bindingType 'newest'"),
        ('<zeebe:calledElement processId="c" bindingType="versionTag"/>', "versionTag without a versionTag"),
        ('<zeebe:calledElement processId="c" propagateAllChildVariables="yes"/>', "not true or false"),
        ('<zeebe:calledElement processId="c" propagateAllParentVariables="1"/>', "not true or false"),
    ],
)
def test_call_activity_rules(called, fragment):
    problems = validate_bpmn(model(call(called)))
    assert any(fragment in p for p in problems), problems


@pytest.mark.parametrize(
    "called",
    [
        '<zeebe:calledElement processId="c" bindingType="deployment"/>',
        '<zeebe:calledElement processId="c" bindingType="versionTag" versionTag="v1.0"/>',
        '<zeebe:calledElement processId="= &quot;ship-&quot; + region" propagateAllChildVariables="false"/>',
    ],
)
def test_call_activity_variants_from_the_docs_pass(called):
    assert validate_bpmn(model(call(called))) == []


def test_flow_into_or_out_of_an_event_subprocess_is_rejected():
    extra = event_subprocess() + '<bpmn:sequenceFlow id="bad" sourceRef="t" targetRef="es"/>'
    problems = validate_bpmn(model(TASK, extra=extra))
    assert any("event subprocess 'es' must not have sequence flows" in p for p in problems), problems


def test_event_subprocess_start_must_be_timer_message_error_signal_or_escalation():
    problems = validate_bpmn(model(TASK, extra=event_subprocess(definition="")))
    assert any("must be a timer, message, error, signal or escalation event" in p for p in problems), problems
    conditional = "<bpmn:conditionalEventDefinition/>"
    problems = validate_bpmn(model(TASK, extra=event_subprocess(definition=conditional)))
    assert any("must be a timer, message, error, signal or escalation event" in p for p in problems), problems


def test_event_subprocess_needs_exactly_one_start_event():
    problems = validate_bpmn(model(TASK, extra=event_subprocess(starts=2)))
    assert any("event subprocess 'es' needs exactly one start event" in p for p in problems), problems


def test_error_event_subprocess_must_be_interrupting():
    errors = '<bpmn:error id="err" errorCode="BOOM"/>'
    definition = '<bpmn:errorEventDefinition errorRef="err"/>'
    ok = model(TASK, extra=event_subprocess(definition), top=errors)
    assert validate_bpmn(ok) == []
    bad = model(TASK, extra=event_subprocess(definition, start='isInterrupting="false"'), top=errors)
    assert any("must be interrupting" in p for p in validate_bpmn(bad))


def test_two_error_event_subprocesses_in_one_scope_may_not_share_a_code():
    errors = '<bpmn:error id="err" errorCode="BOOM"/><bpmn:error id="err2" errorCode="BANG"/>'
    one = event_subprocess('<bpmn:errorEventDefinition errorRef="err"/>', sid="a")
    same = event_subprocess('<bpmn:errorEventDefinition errorRef="err"/>', sid="b")
    other = event_subprocess('<bpmn:errorEventDefinition errorRef="err2"/>', sid="b")
    assert any("two error event subprocesses for code 'BOOM'" in p for p in validate_bpmn(model(TASK, extra=one + same, top=errors)))
    assert validate_bpmn(model(TASK, extra=one + other, top=errors)) == []
    catch_all = '<bpmn:errorEventDefinition/>'
    twice = event_subprocess(catch_all, sid="a") + event_subprocess(catch_all, sid="b")
    assert any("a catch-all" in p for p in validate_bpmn(model(TASK, extra=twice)))


def test_timer_start_of_an_event_subprocess_is_checked():
    bad = "<bpmn:timerEventDefinition><bpmn:timeDuration>soon</bpmn:timeDuration></bpmn:timerEventDefinition>"
    assert any("not an ISO 8601 duration" in p for p in validate_bpmn(model(TASK, extra=event_subprocess(bad))))
    both = "<bpmn:timerEventDefinition><bpmn:timeDuration>PT1H</bpmn:timeDuration><bpmn:timeCycle>R3/PT1H</bpmn:timeCycle></bpmn:timerEventDefinition>"
    assert any("exactly one of" in p for p in validate_bpmn(model(TASK, extra=event_subprocess(both))))


def test_message_start_of_an_event_subprocess_needs_a_name_and_a_correlation_key():
    definition = '<bpmn:messageEventDefinition messageRef="m"/>'
    keyless = '<bpmn:message id="m" name="n"/>'
    keyed = '<bpmn:message id="m" name="n"><bpmn:extensionElements><zeebe:subscription correlationKey="= k"/></bpmn:extensionElements></bpmn:message>'
    unnamed = '<bpmn:message id="m"><bpmn:extensionElements><zeebe:subscription correlationKey="= k"/></bpmn:extensionElements></bpmn:message>'
    assert any("no zeebe:subscription correlationKey" in p for p in validate_bpmn(model(TASK, extra=event_subprocess(definition), top=keyless)))
    assert validate_bpmn(model(TASK, extra=event_subprocess(definition), top=keyed)) == []
    assert any("has no name" in p for p in validate_bpmn(model(TASK, extra=event_subprocess(definition), top=unnamed)))
    missing = event_subprocess('<bpmn:messageEventDefinition messageRef="ghost"/>')
    assert any("unknown message 'ghost'" in p for p in validate_bpmn(model(TASK, extra=missing)))


def test_a_message_start_event_of_the_process_itself_still_needs_no_correlation_key():
    process_start = (
        '<bpmn:startEvent id="s"><bpmn:messageEventDefinition messageRef="m"/></bpmn:startEvent>'
        '<bpmn:serviceTask id="t"/><bpmn:endEvent id="e"/>'
        '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="t"/><bpmn:sequenceFlow id="f2" sourceRef="t" targetRef="e"/>'
    )
    source = (
        f'<bpmn:definitions {DECLARATIONS}><bpmn:message id="m" name="n"/>'
        f'<bpmn:process id="p">{process_start}</bpmn:process></bpmn:definitions>'
    )
    assert validate_bpmn(source) == []


@pytest.mark.parametrize(
    "start_definition, starts",
    [
        ('<bpmn:messageEventDefinition messageRef="m"/>', 1),
        (TIMER, 1),
        ("", 2),
        ("", 0),
    ],
)
def test_embedded_subprocess_needs_exactly_one_none_start_event(start_definition, starts):
    top = '<bpmn:message id="m" name="n"/>'
    problems = validate_bpmn(model(embedded(start_definition, starts), first="sp", top=top))
    assert any("an embedded subprocess needs exactly one none start event" in p for p in problems), problems


def test_events_inside_a_subprocess_are_checked_in_their_own_scope():
    inner = (
        '<bpmn:subProcess id="sp"><bpmn:startEvent id="sp_s"/><bpmn:serviceTask id="sp_t"/><bpmn:endEvent id="sp_e"/>'
        '<bpmn:sequenceFlow id="a" sourceRef="sp_s" targetRef="sp_t"/><bpmn:sequenceFlow id="b" sourceRef="sp_t" targetRef="sp_e"/>'
        + event_subprocess(definition="", sid="inner")
        + "</bpmn:subProcess>"
    )
    problems = validate_bpmn(model(inner, first="sp"))
    assert any("must be a timer, message, error, signal or escalation event" in p for p in problems), problems


def test_process_ids_and_called_process_ids():
    source = model(call('<zeebe:calledElement processId="child-a"/>'))
    assert process_ids(source) == ["p"]
    assert called_process_ids(source) == ["child-a"]
    expression = model(call('<zeebe:calledElement processId="= &quot;x-&quot; + y"/>'))
    assert called_process_ids(expression) == []  # an expression cannot be resolved without running


def test_main_fails_a_call_to_a_process_no_model_defines(tmp_path, capsys):
    bad = tmp_path / "caller.bpmn"
    bad.write_text(model(call('<zeebe:calledElement processId="no-such-process"/>')), encoding="utf-8")
    assert main([str(bad)]) == 1
    assert "calls process 'no-such-process', which no model in the repo defines" in capsys.readouterr().out


def test_main_accepts_a_call_to_a_process_another_model_defines(tmp_path, capsys):
    caller = tmp_path / "caller.bpmn"
    caller.write_text(model(call('<zeebe:calledElement processId="customer-validation"/>')), encoding="utf-8")
    assert main([str(caller), str(VALIDATION)]) == 0
    assert "FAIL" not in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------------------------
# the models
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", [ONBOARDING, IDENTITY, VALIDATION])
def test_models_pass_the_structural_validator(path):
    assert validate_bpmn(path.read_text(encoding="utf-8")) == []


def test_process_ids_are_stable_and_every_call_resolves_to_a_shipped_model():
    defined = {pid for path in (ONBOARDING, IDENTITY, VALIDATION) for pid in process_ids(path.read_text(encoding="utf-8"))}
    assert defined == {"customer-onboarding", "identity-verification", "customer-validation"}
    called = called_process_ids(ONBOARDING.read_text(encoding="utf-8"))
    assert sorted(called) == ["customer-validation", "identity-verification"]
    assert set(called) <= defined
    for path in (ONBOARDING, IDENTITY):
        assert _process(path).get("isExecutable") == "true"


def test_call_activities_use_two_binding_types_and_pass_only_what_is_mapped():
    process = _process(ONBOARDING)
    validate = _called(_by_name(process, "Validate customer"))
    verify = _called(_by_name(process, "Verify identity"))
    assert validate.get("processId") == "customer-validation" and validate.get("bindingType") is None  # latest
    assert verify.get("processId") == "identity-verification" and verify.get("bindingType") == "deployment"
    for called in (validate, verify):
        assert called.get("propagateAllParentVariables") == "false"
        assert called.get("propagateAllChildVariables") is None  # default true, narrowed by output mappings instead


def test_call_activity_mappings_form_a_small_contract():
    process = _process(ONBOARDING)
    validate, verify = _by_name(process, "Validate customer"), _by_name(process, "Verify identity")
    assert _mappings(validate, "input") == [("= customer", "customer")]
    assert [t for _, t in _mappings(validate, "output")] == ["customerValid", "customerValidationErrors"]
    assert [t for _, t in _mappings(verify, "input")] == ["customerId", "documentType"]
    assert [t for _, t in _mappings(verify, "output")] == ["identityVerified", "identityCheckId"]


def test_validate_customer_variables_are_the_ones_the_java_worker_uses():
    worker = Path("java/src/main/java/io/github/vitthal4288264/camunda30/worker/CustomerValidationWorker.java")
    if not worker.exists():  # the Day-22 snapshot does not carry the Java project
        pytest.skip("Java worker not in this folder")
    text = worker.read_text(encoding="utf-8")
    for name in ("customer", "customerValid", "customerValidationErrors"):
        assert f'= "{name}";' in text


def test_the_error_the_child_throws_is_the_one_the_parent_catches():
    child_error = _root(IDENTITY).find("bpmn:error", NS)
    parent_error = next(e for e in _root(ONBOARDING).findall("bpmn:error", NS) if e.get("errorCode") == "IDENTITY_REJECTED")
    assert child_error.get("errorCode") == parent_error.get("errorCode") == "IDENTITY_REJECTED"
    end = _by_name(_process(IDENTITY), "Identity rejected")
    assert _local(end) == "endEvent" and end.find("bpmn:errorEventDefinition", NS).get("errorRef") == child_error.get("id")
    boundary = _by_name(_process(ONBOARDING), "Identity rejected")
    assert _local(boundary) == "boundaryEvent" and boundary.get("attachedToRef") == _by_name(_process(ONBOARDING), "Verify identity").get("id")
    assert boundary.get("cancelActivity") is None  # interrupting, the only kind an error boundary event may be


def test_the_child_has_one_none_start_and_decides_with_a_default_flow():
    process = _process(IDENTITY)
    (start,) = process.findall("bpmn:startEvent", NS)
    assert [c for c in start if _local(c) not in ("outgoing",)] == []
    gateway = process.find("bpmn:exclusiveGateway", NS)
    assert gateway.get("default") == "Flow_DocumentsRejected"
    (condition,) = process.findall(".//bpmn:conditionExpression", NS)
    assert condition.text == "= identityVerified = true"
    assert _job_types(process) == ["check-identity-documents"]


def test_embedded_subprocess_holds_the_account_steps_and_a_local_event_subprocess():
    sub = _by_name(_process(ONBOARDING), "Open account")
    assert _local(sub) == "subProcess" and sub.get("triggeredByEvent") is None
    (start,) = sub.findall("bpmn:startEvent", NS)
    assert [c for c in start if _local(c) not in ("outgoing",)] == []  # none start event
    assert _job_types(sub) == ["create-account", "send-welcome-message", "link-existing-account"]
    inner = sub.find("bpmn:subProcess", NS)
    assert inner.get("triggeredByEvent") == "true"
    assert inner.find("bpmn:startEvent/bpmn:errorEventDefinition", NS) is not None
    # one local variable, nothing handed back: the address stays inside the subprocess
    assert _mappings(sub, "input") == [("= customer.email", "welcomeAddress")]
    assert _mappings(sub, "output") == []


def test_three_event_subprocesses_at_process_level_with_three_different_triggers():
    process = _process(ONBOARDING)
    found = {}
    for sub in process.findall("bpmn:subProcess", NS):
        if sub.get("triggeredByEvent") != "true":
            continue
        (start,) = sub.findall("bpmn:startEvent", NS)
        (definition,) = [c for c in start if _local(c).endswith("EventDefinition")]
        found[sub.get("name")] = (_local(definition), start.get("isInterrupting"))
    assert found == {
        "Applicant withdraws": ("messageEventDefinition", "true"),
        "Applicant updates contact details": ("messageEventDefinition", "false"),
        "Onboarding deadline": ("timerEventDefinition", "true"),
    }
    timer = process.find(".//bpmn:timerEventDefinition/bpmn:timeDuration", NS)
    assert timer.text == "PT72H"


def test_messages_have_distinct_names_and_correlate_on_the_customer_id():
    messages = _root(ONBOARDING).findall("bpmn:message", NS)
    assert sorted(m.get("name") for m in messages) == ["contact-details-updated", "onboarding-withdrawn"]
    for message in messages:
        assert message.find("bpmn:extensionElements/zeebe:subscription", NS).get("correlationKey") == "= customer.customerId"
    # the key is built from the start variable the whole model relies on
    assert evaluate("= customer.customerId", {"customer": {"customerId": "C-1"}}) == "C-1"


def test_job_types_are_new_and_kebab_case():
    types = _job_types(_process(ONBOARDING)) + _job_types(_process(IDENTITY))
    assert len(types) == len(set(types)) == 7
    assert all(t == t.lower() and " " not in t and "_" not in t for t in types)
    earlier = set()
    for path in sorted(MODELS.glob("day*.bpmn")):
        if not path.name.startswith("day22"):
            earlier |= {t.get("type") for t in _root(path).iterfind(".//zeebe:taskDefinition", NS)}
    assert earlier & set(types) == set(), "a new job type collides with an earlier model's"


def test_end_events_have_distinct_names_so_history_shows_why_an_instance_ended():
    for path in (ONBOARDING, IDENTITY):
        names = [e.get("name") for e in _root(path).iter() if _local(e) == "endEvent"]
        assert all(names) and len(names) == len(set(names)), names


# ---------------------------------------------------------------------------------------------------------------
# the diagram information (what Camunda Modeler draws)
# ---------------------------------------------------------------------------------------------------------------


def _bounds(root: ET.Element) -> dict[str, tuple[float, float, float, float]]:
    out = {}
    for shape in root.iterfind(".//bpmndi:BPMNShape", NS):
        b = shape.find("dc:Bounds", NS)
        out[shape.get("bpmnElement")] = tuple(float(b.get(k)) for k in ("x", "y", "width", "height"))
    return out


@pytest.mark.parametrize("path", [ONBOARDING, IDENTITY])
def test_every_node_and_flow_has_diagram_information(path):
    root = _root(path)
    shaped = set(_bounds(root))
    edged = {e.get("bpmnElement") for e in root.iterfind(".//bpmndi:BPMNEdge", NS)}
    process = root.find("bpmn:process", NS)
    nodes = {el.get("id") for el in process.iter() if _local(el) in (
        "startEvent", "endEvent", "serviceTask", "callActivity", "subProcess", "exclusiveGateway", "boundaryEvent")}
    flows = {el.get("id") for el in process.iter() if _local(el) == "sequenceFlow"}
    assert nodes <= shaped and flows <= edged
    assert shaped <= nodes and edged <= flows  # nothing drawn that the model does not have


def test_children_are_drawn_inside_their_subprocess_and_subprocesses_are_expanded():
    root = _root(ONBOARDING)
    bounds = _bounds(root)
    expanded = {s.get("bpmnElement") for s in root.iterfind(".//bpmndi:BPMNShape", NS) if s.get("isExpanded") == "true"}
    for sub in root.iter("{%s}subProcess" % NS["bpmn"]):
        assert sub.get("id") in expanded
        px, py, pw, ph = bounds[sub.get("id")]
        for child in sub:
            if child.get("id") in bounds and _local(child) != "sequenceFlow":
                x, y, w, h = bounds[child.get("id")]
                assert px <= x and py <= y and x + w <= px + pw and y + h <= py + ph, (sub.get("id"), child.get("id"))
    # siblings do not overlap: the three process-level event subprocesses and the main flow's elements
    boxes = {i: bounds[i] for i in ("EventSubProcess_Withdrawn", "EventSubProcess_ContactUpdate", "EventSubProcess_Deadline", "SubProcess_OpenAccount")}
    items = list(boxes.items())
    for i, (a, (ax, ay, aw, ah)) in enumerate(items):
        for b, (bx, by, bw, bh) in items[i + 1:]:
            assert ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay, (a, b)


# ---------------------------------------------------------------------------------------------------------------
# a stand-in walk through parent and child
# ---------------------------------------------------------------------------------------------------------------


class Incident(Exception):
    """What the engine would raise for an error nothing catches."""


class Thrown(Exception):
    """A business error travelling up from a scope to its parent scope."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _error_code(root: ET.Element, definition: ET.Element) -> str | None:
    ref = definition.get("errorRef")
    if not ref:
        return None  # a catch-all
    return next(e for e in root.findall("bpmn:error", NS) if e.get("id") == ref).get("errorCode")


class Walk:
    """Runs a process graph with scripted worker results.

    `jobs` maps a job type to a dict of variables to complete with, or to ("error", code) to throw a business error.
    `children` maps a called process id to the outcome of a whole child instance: ("complete", vars) or ("error", code).
    Errors follow the 8.10 error events page: caught by the first matching boundary event or error event subprocess
    going up the scopes, and by a boundary event on the call activity when the called instance ends with an error.
    """

    def __init__(self, path: Path, jobs: dict, children: dict | None = None):
        self.root = _root(path)
        self.jobs, self.children = jobs, children or {}
        self.trace: list[str] = []
        self.seen_by_child: dict[str, set[str]] = {}

    def run(self, variables: dict) -> tuple[str, Scope]:
        scope = Scope(dict(variables))
        try:
            return self._scope(self.root.find("bpmn:process", NS), scope), scope
        except Thrown as thrown:
            raise Incident(f"unhandled error {thrown.code}") from None

    def _scope(self, container: ET.Element, scope: Scope, start: str | None = None) -> str:
        """Walk one flow scope from its none start event (or from `start`) to an end event, and return that end's name."""
        nodes = {el.get("id"): el for el in container if _local(el) not in ("sequenceFlow", "extensionElements")}
        flows = container.findall("bpmn:sequenceFlow", NS)
        current = start or next(i for i, el in nodes.items() if _local(el) == "startEvent")
        while True:
            node = nodes[current]
            if _local(node) == "endEvent":
                self.trace.append(f"end:{node.get('name')}")
                return node.get("name")
            try:
                self._do(node, scope)
            except Thrown as thrown:
                return self._catch(container, node, thrown.code, flows, scope)
            outgoing = [f for f in flows if f.get("sourceRef") == current]
            current = self._choose(node, outgoing, scope).get("targetRef")

    def _do(self, node: ET.Element, scope: Scope) -> None:
        kind = _local(node)
        if kind == "serviceTask":
            job = node.find("bpmn:extensionElements/zeebe:taskDefinition", NS).get("type")
            self.trace.append(f"job:{job}")
            result = self.jobs.get(job, {})
            if isinstance(result, tuple):
                raise Thrown(result[1])
            for name, value in result.items():
                scope.propagate(name, value)  # no output mapping: the whole result propagates
        elif kind == "callActivity":
            self._call(node, scope)
        elif kind == "subProcess":
            inner = scope.child()
            for source, target in _mappings(node, "input"):
                inner.variables[target] = evaluate(source, inner.visible())
            self._scope(node, inner)  # no output mapping: its local variables are dropped on completion

    def _choose(self, node: ET.Element, outgoing: list[ET.Element], scope: Scope) -> ET.Element:
        if _local(node) == "exclusiveGateway":
            for flow in outgoing:
                condition = flow.find("bpmn:conditionExpression", NS)
                if condition is not None and evaluate(condition.text, scope.visible()) is True:
                    return flow
            return next(f for f in outgoing if f.get("id") == node.get("default"))
        assert len(outgoing) == 1, node.get("id")
        return outgoing[0]

    def _call(self, node: ET.Element, scope: Scope) -> None:
        called = _called(node)
        process_id = called.get("processId")
        self.trace.append(f"call:{process_id}")
        assert called.get("propagateAllParentVariables") == "false"  # the only setting this walk models
        child: dict = {}  # the child instance starts with the call activity's local variables only
        for source, target in _mappings(node, "input"):
            child[target] = evaluate(source, scope.visible())
        self.seen_by_child[process_id] = set(child)
        kind, payload = self.children[process_id]
        if kind == "error":
            raise Thrown(payload)
        merged = {**child, **payload}
        for source, target in _mappings(node, "output"):  # only what is mapped comes back
            scope.propagate(target, evaluate(source, merged))

    def _catch(self, container: ET.Element, node: ET.Element, code: str, flows: list[ET.Element], scope: Scope) -> str:
        """A boundary event on the activity that threw, else an error event subprocess of this scope, else up."""
        for boundary in container.findall("bpmn:boundaryEvent", NS):
            definition = boundary.find("bpmn:errorEventDefinition", NS)
            if boundary.get("attachedToRef") == node.get("id") and definition is not None:
                if _error_code(self.root, definition) in (code, None):
                    self.trace.append(f"caught:{boundary.get('name')}")
                    target = next(f for f in flows if f.get("sourceRef") == boundary.get("id")).get("targetRef")
                    return self._scope(container, scope, start=target)
        for sub in container.findall("bpmn:subProcess", NS):
            definition = sub.find("bpmn:startEvent/bpmn:errorEventDefinition", NS)
            if sub.get("triggeredByEvent") == "true" and definition is not None:
                if _error_code(self.root, definition) in (code, None):
                    self.trace.append(f"caught:{sub.get('name')}")
                    return self._scope(sub, scope)  # an interrupting event subprocess ends the scope it sits in
        raise Thrown(code)


VALID_CUSTOMER = {"customerId": "C-100", "name": "Asha Rao", "email": "asha@example.com", "country": "IN"}
START = {"customer": VALID_CUSTOMER, "documentType": "PASSPORT"}


def _onboard(children: dict, jobs: dict | None = None):
    walk = Walk(ONBOARDING, jobs or {"create-account": {"accountId": "A-1"}}, children)
    end, scope = walk.run(START)
    return walk, end, scope


PASS_VALIDATION = ("complete", {"customerValid": True, "customerValidationErrors": [], "debugNote": "stays in the child"})
PASS_IDENTITY = ("complete", {"identityVerified": True, "identityCheckId": "ID-9", "rawScan": "stays in the child"})


def test_happy_path_calls_both_children_then_opens_the_account():
    walk, end, scope = _onboard({"customer-validation": PASS_VALIDATION, "identity-verification": PASS_IDENTITY})
    assert end == "Customer onboarded"
    assert walk.trace == [
        "call:customer-validation", "call:identity-verification", "job:create-account", "job:send-welcome-message",
        "end:Account opened", "end:Customer onboarded",
    ]
    assert scope.variables["customerValid"] is True
    assert scope.variables["identityVerified"] is True and scope.variables["identityCheckId"] == "ID-9"


def test_only_mapped_variables_come_back_from_a_child():
    _, _, scope = _onboard({"customer-validation": PASS_VALIDATION, "identity-verification": PASS_IDENTITY})
    assert "debugNote" not in scope.variables and "rawScan" not in scope.variables


def test_a_child_sees_only_what_the_call_activity_maps_in():
    walk, _, _ = _onboard({"customer-validation": PASS_VALIDATION, "identity-verification": PASS_IDENTITY})
    assert walk.seen_by_child["customer-validation"] == {"customer"}
    assert walk.seen_by_child["identity-verification"] == {"customerId", "documentType"}  # not the e-mail address


def test_task_results_inside_the_subprocess_reach_the_parent_but_its_local_variable_does_not():
    _, _, scope = _onboard({"customer-validation": PASS_VALIDATION, "identity-verification": PASS_IDENTITY})
    assert scope.variables["accountId"] == "A-1"  # produced by a task inside, no output mapping needed
    assert "welcomeAddress" not in scope.variables  # created by the subprocess's input mapping, local to it


def test_an_invalid_customer_ends_before_identity_is_checked():
    invalid = ("complete", {"customerValid": False, "customerValidationErrors": ["email"]})
    walk, end, scope = _onboard({"customer-validation": invalid})
    assert end == "Rejected: customer not valid"
    assert "call:identity-verification" not in walk.trace
    assert scope.variables["customerValidationErrors"] == ["email"]


def test_a_rejected_identity_is_caught_by_the_boundary_event_on_the_call_activity():
    walk, end, scope = _onboard({"customer-validation": PASS_VALIDATION, "identity-verification": ("error", "IDENTITY_REJECTED")})
    assert end == "Rejected: identity not verified"
    assert "caught:Identity rejected" in walk.trace
    assert "identityVerified" not in scope.variables and "job:create-account" not in walk.trace


def test_an_error_code_nobody_catches_is_an_incident():
    with pytest.raises(Incident):
        _onboard({"customer-validation": PASS_VALIDATION, "identity-verification": ("error", "SOMETHING_ELSE")})


def test_an_existing_account_is_handled_by_the_event_subprocess_inside_open_account():
    jobs = {"create-account": ("error", "ACCOUNT_ALREADY_EXISTS"), "link-existing-account": {"accountId": "A-OLD"}}
    walk, end, scope = _onboard({"customer-validation": PASS_VALIDATION, "identity-verification": PASS_IDENTITY}, jobs)
    assert walk.trace[2:] == [
        "job:create-account", "caught:Account already exists", "job:link-existing-account", "end:Account linked",
        "end:Customer onboarded",
    ]
    assert end == "Customer onboarded"  # my reading: the embedded subprocess completes and its flow is taken
    assert "job:send-welcome-message" not in walk.trace and scope.variables["accountId"] == "A-OLD"


def test_the_child_ends_with_the_error_the_parent_expects():
    verified = Walk(IDENTITY, {"check-identity-documents": {"identityVerified": True}}).run({})[0]
    rejected = Walk(IDENTITY, {"check-identity-documents": {"identityVerified": False}}).run({})[0]
    assert verified == "Identity verified"
    assert rejected == "Identity rejected"  # an error end event, code IDENTITY_REJECTED (see the test above)


def test_the_customer_validation_model_that_day_22_calls_ends_either_way():
    accepted = Walk(VALIDATION, {"validate-customer": {"customerValid": True}}).run({})[0]
    rejected = Walk(VALIDATION, {"validate-customer": {"customerValid": False}}).run({})[0]
    assert (accepted, rejected) == ("Customer accepted", "Customer rejected")
