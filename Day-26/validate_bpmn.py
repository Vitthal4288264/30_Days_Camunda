"""Structural checks for BPMN 2.0 files, standard library only.

Usage: python tools/validate_bpmn.py [file.bpmn ...]
With no arguments it checks every .bpmn file under bpmn/ and under the per-day
snapshot folders Day-*/.
This does not replace deploying to Camunda; it catches modelling slips early.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from feel_subset import KEYWORDS

BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
FLOW_NODES = {
    "startEvent", "endEvent", "task", "serviceTask", "userTask", "scriptTask", "sendTask",
    "receiveTask", "businessRuleTask", "manualTask", "callActivity", "subProcess",
    "exclusiveGateway", "parallelGateway", "inclusiveGateway", "eventBasedGateway",
    "intermediateCatchEvent", "intermediateThrowEvent", "boundaryEvent",
}
ACTIVITIES = {
    "task", "serviceTask", "userTask", "scriptTask", "sendTask", "receiveTask", "businessRuleTask", "manualTask",
    "callActivity", "subProcess",
}
EVENT_DEFINITIONS = {
    "timerEventDefinition", "messageEventDefinition", "errorEventDefinition", "signalEventDefinition",
    "escalationEventDefinition", "conditionalEventDefinition", "compensateEventDefinition",
}
# ISO 8601 duration as the 8.10 timer page describes it: P, Y, M, W, D, T, H, M, S designators.
ISO_DURATION = re.compile(r"^P(?!$)(\d+Y)?(\d+M)?(\d+W)?(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+S)?)?$")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _check_scope(scope: ET.Element, where: str, problems: list[str]) -> None:
    nodes = {el.get("id"): el for el in scope if _local(el.tag) in FLOW_NODES}
    flows = [el for el in scope if _local(el.tag) == "sequenceFlow"]
    kinds = {_local(el.tag) for el in nodes.values()}
    for needed in ("startEvent", "endEvent"):
        if needed not in kinds:
            problems.append(f"{where}: no {needed}")
    incoming: Counter[str] = Counter()
    outgoing: Counter[str] = Counter()
    for flow in flows:
        source, target = flow.get("sourceRef"), flow.get("targetRef")
        for ref in (source, target):
            if ref not in nodes:
                problems.append(f"{where}: flow '{flow.get('id')}' points to unknown node '{ref}'")
        outgoing[source] += 1
        incoming[target] += 1
    for node_id, el in nodes.items():
        kind = _local(el.tag)
        if _is_event_subprocess(el):
            # Triggered by its start event, never by a flow: no sequence flow may touch it.
            if incoming[node_id] or outgoing[node_id]:
                problems.append(f"{where}: event subprocess '{node_id}' must not have sequence flows")
            _check_scope(el, f"{where}/{node_id}", problems)
            continue
        if el.get("isForCompensation") == "true":
            continue  # compensation handlers are wired by association, not flows
        if kind not in ("startEvent", "boundaryEvent") and not incoming[node_id]:
            problems.append(f"{where}: '{node_id}' ({kind}) has no incoming flow")
        # Only a compensation boundary event has no outgoing flow (it points at its handler by association). A
        # compensation throw event is part of the flow like any other element.
        compensates = kind == "boundaryEvent" and any(_local(c.tag) == "compensateEventDefinition" for c in el)
        if kind != "endEvent" and not outgoing[node_id] and not compensates:
            problems.append(f"{where}: '{node_id}' ({kind}) has no outgoing flow")
        if kind in ("exclusiveGateway", "inclusiveGateway") and outgoing[node_id] > 1:
            default = el.get("default")
            for flow in flows:
                has_condition = any(_local(c.tag) == "conditionExpression" for c in flow)
                if flow.get("sourceRef") == node_id and not has_condition and flow.get("id") != default:
                    problems.append(f"{where}: flow '{flow.get('id')}' leaves {kind} '{node_id}' without a condition or default")
        if kind in ("exclusiveGateway", "inclusiveGateway") and el.get("default"):
            _check_default_flow(el, flows, where, problems)
        if kind == "eventBasedGateway":
            _check_event_based_gateway(el, nodes, flows, where, problems)
        if kind == "subProcess":
            _check_embedded_subprocess_start(el, f"{where}/{node_id}", problems)
            _check_scope(el, f"{where}/{node_id}", problems)


def _is_event_subprocess(el: ET.Element) -> bool:
    return _local(el.tag) == "subProcess" and el.get("triggeredByEvent") == "true"


def _check_embedded_subprocess_start(subprocess: ET.Element, where: str, problems: list[str]) -> None:
    """8.10 embedded subprocess page: exactly one none start event, other start events are not allowed."""
    starts = [c for c in subprocess if _local(c.tag) == "startEvent"]
    if len(starts) != 1 or any(_has_child(s, *EVENT_DEFINITIONS) for s in starts):
        problems.append(f"{where}: an embedded subprocess needs exactly one none start event")


def _has_child(el: ET.Element, *names: str) -> bool:
    return any(_local(c.tag) in names for c in el)


def _check_default_flow(gateway: ET.Element, flows: list[ET.Element], where: str, problems: list[str]) -> None:
    """The default flow must leave this gateway and, per the 8.10 docs, should carry no condition."""
    kind, node_id, default = _local(gateway.tag), gateway.get("id"), gateway.get("default")
    flow = next((f for f in flows if f.get("id") == default), None)
    if flow is None or flow.get("sourceRef") != node_id:
        problems.append(f"{where}: default '{default}' of {kind} '{node_id}' is not one of its outgoing flows")
    elif _has_child(flow, "conditionExpression"):
        problems.append(f"{where}: default flow '{default}' of {kind} '{node_id}' has a condition, it should not")


def _check_event_based_gateway(
    gateway: ET.Element, nodes: dict[str, ET.Element], flows: list[ET.Element], where: str, problems: list[str]
) -> None:
    """8.10 docs: at least two outgoing flows, each to a timer, message or signal intermediate catch event."""
    node_id = gateway.get("id")
    leaving = [f for f in flows if f.get("sourceRef") == node_id]
    if len(leaving) < 2:
        problems.append(f"{where}: eventBasedGateway '{node_id}' needs at least two outgoing flows")
    for flow in leaving:
        target = nodes.get(flow.get("targetRef"))
        ok = (
            target is not None
            and _local(target.tag) == "intermediateCatchEvent"
            and _has_child(target, "timerEventDefinition", "messageEventDefinition", "signalEventDefinition")
        )
        if not ok:
            problems.append(
                f"{where}: eventBasedGateway '{node_id}' flow '{flow.get('id')}' must lead to a timer, message "
                "or signal intermediate catch event"
            )


def _check_messages(root: ET.Element, problems: list[str]) -> None:
    """Message catch events need a message with a name and a correlationKey (8.10 message events page).

    The page only exempts messages that are used by message start events of a process. The start event of an event
    subprocess is no such start event: it waits inside a running instance, so it is held to the same rule. That is
    my reading, not a sentence from the page.
    """
    messages = {el.get("id"): el for el in root if _local(el.tag) == "message"}
    parents = {child: parent for parent in root.iter() for child in parent}
    for event in root.iter():
        starts_event_subprocess = _local(event.tag) == "startEvent" and _is_event_subprocess(parents.get(event, event))
        if _local(event.tag) not in ("intermediateCatchEvent", "boundaryEvent", "receiveTask") and not starts_event_subprocess:
            continue
        refs = [d.get("messageRef") for d in event if _local(d.tag) == "messageEventDefinition"]
        if _local(event.tag) == "receiveTask":
            if event.get("messageRef"):
                refs.append(event.get("messageRef"))
            else:
                problems.append(f"receiveTask '{event.get('id')}' has no messageRef")
        for ref in refs:
            message = messages.get(ref)
            if message is None:
                problems.append(f"'{event.get('id')}' refers to unknown message '{ref}'")
                continue
            subscription = next((e for e in message.iter() if _local(e.tag) == "subscription"), None)
            if not message.get("name"):
                problems.append(f"message '{ref}' has no name")
            if subscription is None or not subscription.get("correlationKey"):
                problems.append(f"message '{ref}' used by '{event.get('id')}' has no zeebe:subscription correlationKey")
            elif not subscription.get("correlationKey").strip().startswith("="):
                problems.append(
                    f"correlationKey of message '{ref}' used by '{event.get('id')}' does not start with '=', so it is "
                    "a fixed text and not an expression such as '= orderId'"
                )


def _check_message_start_events(root: ET.Element, problems: list[str]) -> None:
    """Message start events: the message needs a name, and each message start event of a process a unique one.

    8.10 message events page: "Each of the message events must have a unique message name" (said of the message
    start events of one process), and a message "must define the name of the message".
    """
    messages = {el.get("id"): el for el in root if _local(el.tag) == "message"}
    for process in (el for el in root if _local(el.tag) == "process"):
        seen: dict[str, str] = {}
        for start in (el for el in process if _local(el.tag) == "startEvent"):
            for definition in (d for d in start if _local(d.tag) == "messageEventDefinition"):
                message = messages.get(definition.get("messageRef"))
                if message is None:
                    problems.append(f"message start event '{start.get('id')}' refers to unknown message '{definition.get('messageRef')}'")
                    continue
                name = (message.get("name") or "").strip()
                if not name:
                    problems.append(f"message '{message.get('id')}' used by start event '{start.get('id')}' has no name")
                elif name in seen:
                    problems.append(f"process '{process.get('id')}' has two message start events named '{name}' ('{seen[name]}' and '{start.get('id')}')")
                else:
                    seen[name] = start.get("id")


def _attr_text(el: ET.Element, name: str) -> str:
    child = next((c for c in el if _local(c.tag) == name), None)
    return (child.text or "").strip() if child is not None else ""


def _check_timer(definition: ET.Element, owner: str, interrupting: bool, problems: list[str]) -> None:
    """8.10 timer page: exactly one of date, duration or cycle; an interrupting boundary timer cannot be a cycle."""
    kinds = [_local(c.tag) for c in definition if _local(c.tag) in ("timeDate", "timeDuration", "timeCycle")]
    if len(kinds) != 1:
        problems.append(f"timer of '{owner}' must define exactly one of timeDate, timeDuration or timeCycle")
        return
    kind, text = kinds[0], _attr_text(definition, kinds[0])
    if not text:
        problems.append(f"timer of '{owner}' has an empty {kind}")
    elif kind == "timeDuration" and not text.startswith("=") and not ISO_DURATION.match(text):
        problems.append(f"timer of '{owner}' has a timeDuration '{text}' that is not an ISO 8601 duration")
    if kind == "timeCycle" and interrupting:
        problems.append(f"interrupting boundary timer '{owner}' cannot use a timeCycle, only a duration or a date")


def _check_boundary_events(root: ET.Element, problems: list[str]) -> None:
    """Boundary events sit on an activity of the same scope and carry exactly one event definition.

    Rules per event kind come from the 8.10 pages: timer (see _check_timer), error boundary events must be
    interrupting, message and signal boundary events on one activity need distinct names, and a scope may not hold
    two error (or escalation) catch events with the same code or two catch-all events.
    """
    parents = {child: parent for parent in root.iter() for child in parent}
    by_id = {el.get("id"): el for el in root.iter() if el.get("id")}
    refs = {kind: {el.get("id"): el for el in root if _local(el.tag) == kind} for kind in ("message", "signal")}
    seen_per_host: dict[tuple[str, str], set[str]] = {}
    codes_per_scope: dict[tuple[int, str], set[str | None]] = {}
    for event in (el for el in root.iter() if _local(el.tag) == "boundaryEvent"):
        eid, host_id = event.get("id"), event.get("attachedToRef")
        host = by_id.get(host_id)
        if host is None or _local(host.tag) not in ACTIVITIES:
            problems.append(f"boundary event '{eid}' is not attached to an activity ('{host_id}')")
        elif parents.get(host) is not parents.get(event):
            problems.append(f"boundary event '{eid}' is in a different scope than its activity '{host_id}'")
        definitions = [c for c in event if _local(c.tag) in EVENT_DEFINITIONS]
        if len(definitions) != 1:
            problems.append(f"boundary event '{eid}' must have exactly one event definition")
            continue
        definition, kind = definitions[0], _local(definitions[0].tag)
        interrupting = event.get("cancelActivity") != "false"
        if kind == "timerEventDefinition":
            _check_timer(definition, eid, interrupting, problems)
        elif kind == "errorEventDefinition":
            if not interrupting:
                problems.append(f"error boundary event '{eid}' must be interrupting (cancelActivity is not false)")
            error = by_id.get(definition.get("errorRef"))
            code = error.get("errorCode") if error is not None else None
            scope = (id(parents.get(event)), "error")
            if code in codes_per_scope.setdefault(scope, set()):
                what = f"error code '{code}'" if code else "an error catch-all"
                problems.append(f"scope of '{eid}' has two error catch events for {what}")
            codes_per_scope[scope].add(code)
        elif kind == "escalationEventDefinition":
            escalation = by_id.get(definition.get("escalationRef"))
            code = escalation.get("escalationCode") if escalation is not None else None
            scope = (id(parents.get(event)), "escalation")
            if code in codes_per_scope.setdefault(scope, set()):
                what = f"escalation code '{code}'" if code else "an escalation catch-all"
                problems.append(f"scope of '{eid}' has two escalation catch events for {what}")
            codes_per_scope[scope].add(code)
        if kind in ("messageEventDefinition", "signalEventDefinition"):
            ref = definition.get("messageRef" if kind == "messageEventDefinition" else "signalRef")
            target = refs["message" if kind == "messageEventDefinition" else "signal"].get(ref)
            name = target.get("name") if target is not None else None
            if name and name in seen_per_host.setdefault((host_id, kind), set()):
                problems.append(f"activity '{host_id}' has two {kind[:-15]} boundary events named '{name}'")
            if name:
                seen_per_host[(host_id, kind)].add(name)


def _check_event_references(root: ET.Element, problems: list[str]) -> None:
    """Error, escalation and signal events must point at a definition with a code or name (8.10 event pages).

    An error or escalation catch event (boundary or start event) may omit the reference and then catches everything;
    a throw event may not.
    """
    parents = {child: parent for parent in root.iter() for child in parent}
    by_id = {el.get("id"): el for el in root.iter() if el.get("id")}
    wanted = {
        "errorEventDefinition": ("errorRef", "error", "errorCode"),
        "escalationEventDefinition": ("escalationRef", "escalation", "escalationCode"),
        "signalEventDefinition": ("signalRef", "signal", "name"),
    }
    for definition in root.iter():
        kind = _local(definition.tag)
        if kind not in wanted:
            continue
        ref_attr, target_kind, field = wanted[kind]
        owner = parents.get(definition)
        owner_id = owner.get("id") if owner is not None else "?"
        ref = definition.get(ref_attr)
        if not ref:
            catches_all = kind != "signalEventDefinition" and _local(owner.tag) in ("boundaryEvent", "startEvent")
            if not catches_all:
                problems.append(f"'{owner_id}' has a {kind[:-15]} event definition without {ref_attr}")
            continue
        target = by_id.get(ref)
        if target is None or _local(target.tag) != target_kind:
            problems.append(f"'{owner_id}' refers to unknown {target_kind} '{ref}'")
        elif not target.get(field):
            problems.append(f"{target_kind} '{ref}' used by '{owner_id}' has no {field}")


EVENT_SUBPROCESS_STARTS = {
    "timerEventDefinition", "messageEventDefinition", "errorEventDefinition", "signalEventDefinition",
    "escalationEventDefinition",
}
BINDING_TYPES = {"latest", "deployment", "versionTag"}


def _check_event_subprocesses(root: ET.Element, problems: list[str]) -> None:
    """8.10 event subprocess and error pages.

    An event subprocess has exactly one start event, a timer, message, error, signal or escalation event. An error
    event subprocess must be interrupting, and a scope may not hold two error (or escalation) catch events with the
    same code or two catch-alls. I do not apply the boundary rule "an interrupting timer cannot be a cycle": the
    event subprocess page does not state it, and its only timer example is an interrupting duration.
    """
    parents = {child: parent for parent in root.iter() for child in parent}
    by_id = {el.get("id"): el for el in root.iter() if el.get("id")}
    seen: dict[tuple[int, str], set[str | None]] = {}
    for sub in (el for el in root.iter() if _is_event_subprocess(el)):
        sub_id = sub.get("id")
        starts = [c for c in sub if _local(c.tag) == "startEvent"]
        if len(starts) != 1:
            problems.append(f"event subprocess '{sub_id}' needs exactly one start event")
            continue
        start = starts[0]
        definitions = [c for c in start if _local(c.tag) in EVENT_DEFINITIONS]
        if len(definitions) != 1 or _local(definitions[0].tag) not in EVENT_SUBPROCESS_STARTS:
            problems.append(
                f"the start event '{start.get('id')}' of event subprocess '{sub_id}' must be a timer, message, "
                "error, signal or escalation event"
            )
            continue
        definition, kind = definitions[0], _local(definitions[0].tag)
        if kind == "errorEventDefinition" and start.get("isInterrupting") == "false":
            problems.append(f"error event subprocess '{sub_id}' must be interrupting (isInterrupting is not false)")
        if kind == "timerEventDefinition":
            _check_timer(definition, start.get("id"), False, problems)
        if kind in ("errorEventDefinition", "escalationEventDefinition"):
            ref_attr, code_attr = ("errorRef", "errorCode") if kind == "errorEventDefinition" else ("escalationRef", "escalationCode")
            target = by_id.get(definition.get(ref_attr))
            code = target.get(code_attr) if target is not None else None
            held = seen.setdefault((id(parents.get(sub)), kind), set())
            if code in held:
                what = f"code '{code}'" if code else "a catch-all"
                problems.append(f"scope of event subprocess '{sub_id}' has two {kind[:-15]} event subprocesses for {what}")
            held.add(code)


def _check_call_activities(root: ET.Element, problems: list[str]) -> None:
    """8.10 call activity page: a zeebe:calledElement with a processId, an optional known bindingType (a versionTag
    binding also needs its versionTag) and true or false propagation flags."""
    for call in (el for el in root.iter() if _local(el.tag) == "callActivity"):
        call_id = call.get("id")
        called = next((e for e in call.iter() if _local(e.tag) == "calledElement"), None)
        if called is None:
            problems.append(f"callActivity '{call_id}' has no zeebe:calledElement")
            continue
        if not (called.get("processId") or "").strip():
            problems.append(f"callActivity '{call_id}' has a zeebe:calledElement without a processId")
        binding = called.get("bindingType")
        if binding is not None and binding not in BINDING_TYPES:
            problems.append(f"callActivity '{call_id}' has an unknown bindingType '{binding}'")
        if binding == "versionTag" and not (called.get("versionTag") or "").strip():
            problems.append(f"callActivity '{call_id}' uses bindingType versionTag without a versionTag")
        for attribute in ("propagateAllChildVariables", "propagateAllParentVariables"):
            if called.get(attribute) not in (None, "true", "false"):
                problems.append(f"callActivity '{call_id}' has {attribute}='{called.get(attribute)}', not true or false")


def _check_business_rule_tasks(root: ET.Element, problems: list[str]) -> None:
    """8.10 business rule task page: a called decision (zeebe:calledDecision) needs a decisionId and a resultVariable
    (a plain variable name, a static value), has an optional known bindingType (versionTag also needs its versionTag),
    and a task without a called decision needs a job type, like a service task. Having both is refused (my reading:
    the page presents them as alternatives and does not say which one wins)."""
    for task in (el for el in root.iter() if _local(el.tag) == "businessRuleTask"):
        task_id = task.get("id")
        called = next((e for e in task.iter() if _local(e.tag) == "calledDecision"), None)
        definition = next((e for e in task.iter() if _local(e.tag) == "taskDefinition"), None)
        if called is None and definition is None:
            problems.append(f"businessRuleTask '{task_id}' has neither a zeebe:calledDecision nor a zeebe:taskDefinition")
            continue
        if called is not None and definition is not None:
            problems.append(f"businessRuleTask '{task_id}' has both a zeebe:calledDecision and a zeebe:taskDefinition")
        if definition is not None and called is None:
            if not (definition.get("type") or "").strip():
                problems.append(f"businessRuleTask '{task_id}' has a zeebe:taskDefinition without a type")
            continue
        if not (called.get("decisionId") or "").strip():
            problems.append(f"businessRuleTask '{task_id}' has a zeebe:calledDecision without a decisionId")
        result = (called.get("resultVariable") or "").strip()
        if not result:
            problems.append(f"businessRuleTask '{task_id}' has a zeebe:calledDecision without a resultVariable")
        elif not VARIABLE_NAME.match(result):
            problems.append(f"businessRuleTask '{task_id}' has a resultVariable '{result}' that is not a plain variable name")
        binding = called.get("bindingType")
        if binding is not None and binding not in BINDING_TYPES:
            problems.append(f"businessRuleTask '{task_id}' has an unknown bindingType '{binding}'")
        if binding == "versionTag" and not (called.get("versionTag") or "").strip():
            problems.append(f"businessRuleTask '{task_id}' uses bindingType versionTag without a versionTag")


def _scope_of(event: ET.Element, parents: dict[ET.Element, ET.Element]) -> ET.Element:
    """The scope a compensation throw event broadcasts in: the scope around it, and for an event subprocess the
    scope around that (8.10 compensation events page: an event subprocess "can specify an activity or broadcast the
    compensation within the outer scope of the event subprocess")."""
    scope = parents[event]
    while _is_event_subprocess(scope) and scope in parents:
        scope = parents[scope]
    return scope


def _check_compensation(root: ET.Element, problems: list[str]) -> None:
    """8.10 compensation events and compensation pages.

    A compensation boundary event is attached to an activity and points at its handler by an association, not by a
    sequence flow. A handler is an activity with isForCompensation. Each activity supports one compensation boundary
    event (the page says a second one deploys fine and is ignored, so it is a modelling slip). A compensation throw
    event may name an activity (activityRef) that has a compensation boundary event in the same scope; without one it
    broadcasts, and a broadcast into a scope that holds nothing to undo does nothing. That last rule is mine: the
    pages do not call it an error, but a throw event that undoes nothing is almost always a wrong scope.
    """
    parents = {child: parent for parent in root.iter() for child in parent}
    by_id = {el.get("id"): el for el in root.iter() if el.get("id")}
    associations = [el for el in root.iter() if _local(el.tag) == "association"]
    flows = [el for el in root.iter() if _local(el.tag) == "sequenceFlow"]
    boundaries = [el for el in root.iter() if _local(el.tag) == "boundaryEvent" and _has_child(el, "compensateEventDefinition")]
    boundary_ids = {b.get("id") for b in boundaries}
    per_host = Counter(b.get("attachedToRef") for b in boundaries)
    for host, count in per_host.items():
        if count > 1:
            problems.append(f"activity '{host}' has {count} compensation boundary events, the engine uses only one")
    for boundary in boundaries:
        bid = boundary.get("id")
        if any(f.get("sourceRef") == bid for f in flows):
            problems.append(f"compensation boundary event '{bid}' must not have an outgoing sequence flow, only an association")
        leaving = [a for a in associations if a.get("sourceRef") == bid]
        if len(leaving) != 1:
            problems.append(f"compensation boundary event '{bid}' needs exactly one association to its handler, it has {len(leaving)}")
            continue
        handler = by_id.get(leaving[0].get("targetRef"))
        if handler is None or _local(handler.tag) not in ACTIVITIES or handler.get("isForCompensation") != "true":
            problems.append(f"the association of compensation boundary event '{bid}' must end at an activity with isForCompensation")
    for el in root.iter():
        if el.get("isForCompensation") != "true":
            continue
        hid = el.get("id")
        if _local(el.tag) not in ACTIVITIES:
            problems.append(f"'{hid}' has isForCompensation but is not an activity")
            continue
        sources = [a.get("sourceRef") for a in associations if a.get("targetRef") == hid]
        compensating = [s for s in sources if s in boundary_ids]
        if len(compensating) != 1:
            problems.append(f"compensation handler '{hid}' must be the target of exactly one association from a compensation "
                            f"boundary event, it is the target of {len(compensating)}")
        if any(f.get("sourceRef") == hid or f.get("targetRef") == hid for f in flows):
            problems.append(f"compensation handler '{hid}' must not have sequence flows")
    compensable_hosts = {b.get("attachedToRef") for b in boundaries}
    for throw in (el for el in root.iter() if _local(el.tag) in ("intermediateThrowEvent", "endEvent")):
        definition = next((c for c in throw if _local(c.tag) == "compensateEventDefinition"), None)
        if definition is None:
            continue
        tid, ref = throw.get("id"), definition.get("activityRef")
        scope = _scope_of(throw, parents)
        if ref:
            target = by_id.get(ref)
            if target is None or _local(target.tag) not in ACTIVITIES:
                problems.append(f"compensation throw event '{tid}' refers to unknown activity '{ref}'")
            elif parents.get(target) is not scope:
                problems.append(f"compensation throw event '{tid}' refers to '{ref}', which is not in the same scope")
            elif ref not in compensable_hosts:
                problems.append(f"compensation throw event '{tid}' refers to '{ref}', which has no compensation boundary event")
        elif not any(host in {e.get("id") for e in scope.iter()} for host in compensable_hosts):
            problems.append(f"compensation throw event '{tid}' broadcasts in a scope with no compensation boundary event, "
                            "so it undoes nothing")


def _check_escalations_are_caught(root: ET.Element, problems: list[str]) -> None:
    """8.10 escalation events page: an escalation that no catch event matches "will not be caught. Unlike with error
    events, no incident is raised. The process will continue without escalating." A misspelt code therefore fails
    silently, so a throw event with a fixed code needs a boundary event or event subprocess start event for that
    code (or a catch-all) somewhere in the same process. Throw events whose code is an expression are skipped.
    What happens across a call activity is not on the page, so a catch in another process does not count (my rule)."""
    by_id = {el.get("id"): el for el in root.iter() if el.get("id")}
    for process in (el for el in root if _local(el.tag) == "process"):
        caught: set[str | None] = set()
        for el in process.iter():
            definition = next((c for c in el if _local(c.tag) == "escalationEventDefinition"), None)
            if definition is None:
                continue
            is_catch = _local(el.tag) == "boundaryEvent" or (_local(el.tag) == "startEvent")
            if is_catch:
                target = by_id.get(definition.get("escalationRef"))
                caught.add(target.get("escalationCode") if target is not None else None)
        for el in process.iter():
            definition = next((c for c in el if _local(c.tag) == "escalationEventDefinition"), None)
            if definition is None or _local(el.tag) not in ("intermediateThrowEvent", "endEvent"):
                continue
            target = by_id.get(definition.get("escalationRef"))
            code = target.get("escalationCode") if target is not None else None
            if code is None or code.startswith("=") or None in caught or code in caught:
                continue
            problems.append(f"escalation '{code}' thrown by '{el.get('id')}' is not caught anywhere in process "
                            f"'{process.get('id')}', so it would do nothing and raise no incident")


VARIABLE_NAME = re.compile(r"^[^\W\d]\w*$")


def _check_expressions_and_mappings(root: ET.Element, problems: list[str]) -> None:
    """Condition expressions, variable mappings and script tasks (8.10 expressions, variables and script task pages).

    A condition must be an expression, so its text starts with '='; without it the text is a static value, not a
    boolean. Every mapping needs a target, and the variable at the start of the target path must be a legal name:
    no leading digit, no whitespace or operator, not a literal or keyword. A source may be empty (it maps null).
    A script task with an inline FEEL expression needs the expression and the name of its result variable.
    """
    parents = {child: parent for parent in root.iter() for child in parent}
    for condition in (el for el in root.iter() if _local(el.tag) == "conditionExpression"):
        owner = parents[condition].get("id")
        if not (condition.text or "").strip().startswith("="):
            problems.append(f"condition of flow '{owner}' does not start with '=', so it is not an expression")
    for mapping in (el for el in root.iter() if _local(el.tag) in ("input", "output")):
        if _local(parents[mapping].tag) != "ioMapping":
            continue
        target = (mapping.get("target") or "").strip()
        owner = next(
            (p.get("id") for p in iter_ancestors(mapping, parents) if _local(p.tag) in FLOW_NODES), "?"
        )
        if not target:
            problems.append(f"a {_local(mapping.tag)} mapping of '{owner}' has no target")
            continue
        name = target.split(".")[0]
        if not VARIABLE_NAME.match(name) or name in KEYWORDS:
            problems.append(f"{_local(mapping.tag)} mapping of '{owner}' has an illegal variable name '{name}' in target '{target}'")
        if any(not part for part in target.split(".")):
            problems.append(f"{_local(mapping.tag)} mapping of '{owner}' has an empty segment in target '{target}'")
    for task in (el for el in root.iter() if _local(el.tag) == "scriptTask"):
        script = next((e for e in task.iter() if _local(e.tag) == "script"), None)
        job = next((e for e in task.iter() if _local(e.tag) == "taskDefinition"), None)
        if script is None and job is None:
            problems.append(f"scriptTask '{task.get('id')}' has neither a zeebe:script nor a zeebe:taskDefinition")
        elif script is not None and not (script.get("expression") or "").strip():
            problems.append(f"scriptTask '{task.get('id')}' has a zeebe:script without an expression")
        elif script is not None and not (script.get("resultVariable") or "").strip():
            problems.append(f"scriptTask '{task.get('id')}' has a zeebe:script without a resultVariable")


LOOP_VARIABLES = {"loopCounter"}
SEQUENTIAL_RATIO = re.compile(r"/\s*numberOfInstances\b")


def _check_multi_instance(root: ET.Element, problems: list[str]) -> None:
    """8.10 multi-instance page: only activities carry the marker, and it needs a zeebe:loopCharacteristics with an
    inputCollection expression (an array). inputElement and outputCollection are variable names, outputElement is an
    expression, and the two output settings come as a pair (my reading of "defining the outputCollection and the
    outputElement expression"). loopCounter is managed by the engine. A completionCondition is a boolean expression.
    The page also warns that in a sequential loop numberOfInstances is the number of the current instance, so
    `numberOfCompletedInstances / numberOfInstances >= 0.5` is true after the first instance."""
    parents = {child: parent for parent in root.iter() for child in parent}
    for loop in (el for el in root.iter() if _local(el.tag) == "multiInstanceLoopCharacteristics"):
        owner = parents[loop]
        where = f"{_local(owner.tag)} '{owner.get('id')}'"
        if _local(owner.tag) not in ACTIVITIES:
            problems.append(f"{where} has a multi-instance marker, which only activities support")
        sequential = loop.get("isSequential")
        if sequential not in (None, "true", "false"):
            problems.append(f"{where} has isSequential='{sequential}', not true or false")
        settings = next((e for e in loop.iter() if _local(e.tag) == "loopCharacteristics"), None)
        if settings is None:
            problems.append(f"{where} is multi-instance without a zeebe:loopCharacteristics, so it has no inputCollection")
        else:
            collection = (settings.get("inputCollection") or "").strip()
            if not collection:
                problems.append(f"{where} has no inputCollection")
            elif not collection.startswith("="):
                problems.append(f"{where} has an inputCollection that does not start with '=', so it is not an expression")
            for attribute in ("inputElement", "outputCollection"):
                name = (settings.get(attribute) or "").strip()
                if settings.get(attribute) is not None and (not VARIABLE_NAME.match(name) or name in KEYWORDS):
                    problems.append(f"{where} has an illegal variable name '{name}' in {attribute}")
                if name in LOOP_VARIABLES:
                    problems.append(f"{where} uses '{name}' as {attribute}, a variable the engine manages")
            element = (settings.get("outputElement") or "").strip()
            if settings.get("outputElement") is not None and not element.startswith("="):
                problems.append(f"{where} has an outputElement that does not start with '=', so it is not an expression")
            if bool(settings.get("outputCollection")) != bool(element):
                problems.append(f"{where} sets only one of outputCollection and outputElement")
        condition = next((c for c in loop if _local(c.tag) == "completionCondition"), None)
        if condition is not None:
            text = (condition.text or "").strip()
            if not text.startswith("="):
                problems.append(f"completionCondition of {where} does not start with '=', so it is not an expression")
            elif sequential == "true" and SEQUENTIAL_RATIO.search(text):
                problems.append(
                    f"completionCondition of {where} divides by numberOfInstances in a sequential loop, "
                    "where it is the number of the current instance (it completes after the first one)"
                )


def iter_ancestors(el: ET.Element, parents: dict[ET.Element, ET.Element]):
    while el in parents:
        el = parents[el]
        yield el


def validate_bpmn(source: str) -> list[str]:
    """Return a list of problems; an empty list means the model passed."""
    try:
        root = ET.fromstring(source)
    except ET.ParseError as err:
        return [f"not well-formed XML: {err}"]
    if root.tag != f"{{{BPMN_NS}}}definitions":
        return ["root element is not a BPMN 2.0 <definitions>"]
    problems: list[str] = []
    ids = Counter(el.get("id") for el in root.iter() if el.get("id"))
    problems += [f"duplicate id '{i}'" for i, n in ids.items() if n > 1]
    processes = [el for el in root if _local(el.tag) == "process"]
    if not processes:
        problems.append("no <process> element")
    for process in processes:
        _check_scope(process, f"process '{process.get('id')}'", problems)
    _check_messages(root, problems)
    _check_message_start_events(root, problems)
    _check_boundary_events(root, problems)
    _check_event_references(root, problems)
    _check_event_subprocesses(root, problems)
    _check_call_activities(root, problems)
    _check_business_rule_tasks(root, problems)
    _check_multi_instance(root, problems)
    _check_compensation(root, problems)
    _check_escalations_are_caught(root, problems)
    _check_expressions_and_mappings(root, problems)
    return problems


def process_ids(source: str) -> list[str]:
    """The ids of the processes a model defines, which is what a call activity's processId refers to."""
    root = ET.fromstring(source)
    return [el.get("id") for el in root if _local(el.tag) == "process"]


def called_process_ids(source: str) -> list[str]:
    """The static processIds the call activities of a model call. Expressions (starting with =) are left out."""
    root = ET.fromstring(source)
    called = (el.get("processId") or "" for el in root.iter() if _local(el.tag) == "calledElement")
    return [pid for pid in called if pid and not pid.startswith("=")]


def default_files(root: Path = Path(".")) -> list[Path]:
    """Every model the repo ships: the cumulative bpmn/ folder and the Day-*/ snapshots."""
    return sorted(set(root.glob("bpmn/**/*.bpmn")) | set(root.glob("Day-*/**/*.bpmn")))


def main(argv: list[str]) -> int:
    files = [Path(a) for a in argv] or default_files()
    known: set[str] = set()  # every process id the repo defines, for the call activity targets
    for path in set(files) | set(default_files()):
        try:
            known.update(process_ids(path.read_text(encoding="utf-8")))
        except ET.ParseError:
            pass  # reported below for the files that were asked for
    failed = False
    for path in files:
        source = path.read_text(encoding="utf-8")
        problems = validate_bpmn(source)
        if not problems:
            problems += [
                f"a call activity calls process '{pid}', which no model in the repo defines"
                for pid in called_process_ids(source)
                if pid not in known
            ]
        print(f"{'FAIL' if problems else 'OK  '} {path}")
        for problem in problems:
            print(f"     - {problem}")
        failed = failed or bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
