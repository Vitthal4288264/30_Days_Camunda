"""Structural checks for BPMN 2.0 files, standard library only.

Usage: python tools/validate_bpmn.py [file.bpmn ...]
With no arguments it checks every .bpmn file under bpmn/ and under the per-day
snapshot folders Day-*/.
This does not replace deploying to Camunda; it catches modelling slips early.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
FLOW_NODES = {
    "startEvent", "endEvent", "task", "serviceTask", "userTask", "scriptTask", "sendTask",
    "receiveTask", "businessRuleTask", "manualTask", "callActivity", "subProcess",
    "exclusiveGateway", "parallelGateway", "inclusiveGateway", "eventBasedGateway",
    "intermediateCatchEvent", "intermediateThrowEvent", "boundaryEvent",
}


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
        if el.get("isForCompensation") == "true":
            continue  # compensation handlers are wired by association, not flows
        if kind not in ("startEvent", "boundaryEvent") and not incoming[node_id]:
            problems.append(f"{where}: '{node_id}' ({kind}) has no incoming flow")
        compensates = any(_local(c.tag) == "compensateEventDefinition" for c in el)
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
            _check_scope(el, f"{where}/{node_id}", problems)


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
    """Message catch events need a message with a name and a correlationKey (8.10 message events page)."""
    messages = {el.get("id"): el for el in root if _local(el.tag) == "message"}
    for event in root.iter():
        if _local(event.tag) not in ("intermediateCatchEvent", "boundaryEvent", "receiveTask"):
            continue
        refs = [d.get("messageRef") for d in event if _local(d.tag) == "messageEventDefinition"]
        if _local(event.tag) == "receiveTask" and event.get("messageRef"):
            refs.append(event.get("messageRef"))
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
    return problems


def default_files(root: Path = Path(".")) -> list[Path]:
    """Every model the repo ships: the cumulative bpmn/ folder and the Day-*/ snapshots."""
    return sorted(set(root.glob("bpmn/**/*.bpmn")) | set(root.glob("Day-*/**/*.bpmn")))


def main(argv: list[str]) -> int:
    files = [Path(a) for a in argv] or default_files()
    failed = False
    for path in files:
        problems = validate_bpmn(path.read_text(encoding="utf-8"))
        print(f"{'FAIL' if problems else 'OK  '} {path}")
        for problem in problems:
            print(f"     - {problem}")
        failed = failed or bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
