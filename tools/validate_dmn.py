"""Structural checks for DMN 1.3 files, standard library only.

Usage: python tools/validate_dmn.py [file.dmn ...]
With no arguments it checks every .dmn file under bpmn/ and under the per-day snapshot folders Day-*/.
Like tools/validate_bpmn.py this does not replace deploying to Camunda. It catches modelling slips early, using the
rules of the 8.10 pages on decision tables, hit policies, literal expressions and the decision requirements graph. A
rule that is my reading rather than something a page says is marked in its message or in its comment.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

DMN_NS = "https://www.omg.org/spec/DMN/20191111/MODEL/"
DMNDI_NS = "https://www.omg.org/spec/DMN/20191111/DMNDI/"
HIT_POLICIES = {"UNIQUE", "ANY", "FIRST", "RULE ORDER", "COLLECT"}
AGGREGATIONS = {"SUM", "MIN", "MAX", "COUNT"}
# The data types page: number, string, boolean, time, date, dateTime, dayTimeDuration, yearMonthDuration, Any.
TYPE_REFS = {"number", "string", "boolean", "time", "date", "dateTime", "dayTimeDuration", "yearMonthDuration", "Any"}
# Letters, digits and _ ; the pages say no whitespace, dashes or other symbols. Starting with a digit is my reading:
# a FEEL name cannot, so a decision with such an id could not be read by a dependent decision.
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(el: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in el if _local(c.tag) == name]


def _child(el: ET.Element, name: str) -> ET.Element | None:
    found = _children(el, name)
    return found[0] if found else None


def _text(el: ET.Element | None) -> str:
    text = _child(el, "text") if el is not None else None
    return (text.text or "").strip() if text is not None else ""


def _check_table(decision: ET.Element, table: ET.Element, problems: list[str]) -> None:
    did = decision.get("id")
    where = f"decision '{did}'"
    hit = table.get("hitPolicy") or "UNIQUE"  # the default
    if hit not in HIT_POLICIES:
        problems.append(f"{where}: hit policy '{hit}' is not one of {sorted(HIT_POLICIES)}")
    aggregation = table.get("aggregation")
    if aggregation is not None:
        if hit != "COLLECT":
            problems.append(f"{where}: an aggregation needs the COLLECT hit policy")
        if aggregation not in AGGREGATIONS:
            problems.append(f"{where}: aggregation '{aggregation}' is not one of {sorted(AGGREGATIONS)}")
    inputs, outputs, rules = _children(table, "input"), _children(table, "output"), _children(table, "rule")
    if not inputs:
        problems.append(f"{where}: the decision table has no input")
    if not outputs:
        problems.append(f"{where}: the decision table has no output")
    if not rules:
        problems.append(f"{where}: the decision table has no rule")
    if aggregation is not None and len(outputs) != 1:
        problems.append(f"{where}: a collect with an aggregator can only have one output")
    for column in inputs:
        expression = _child(column, "inputExpression")
        if not column.get("id"):
            problems.append(f"{where}: an input has no id")
        if expression is None or not _text(expression):
            problems.append(f"{where}: input '{column.get('id')}' has no input expression")
        elif expression.get("typeRef") is not None and expression.get("typeRef") not in TYPE_REFS:
            problems.append(f"{where}: input '{column.get('id')}' has the unknown typeRef '{expression.get('typeRef')}'")
    names = [o.get("name") for o in outputs]
    for column in outputs:
        if not column.get("id"):
            problems.append(f"{where}: an output has no id")
        if column.get("typeRef") is not None and column.get("typeRef") not in TYPE_REFS:
            problems.append(f"{where}: output '{column.get('id')}' has the unknown typeRef '{column.get('typeRef')}'")
        name = column.get("name")
        if name is not None and not IDENTIFIER.match(name):
            problems.append(f"{where}: output name '{name}' may only have letters, digits and _")
    if len(outputs) > 1:
        if None in names or len(set(names)) != len(names):
            problems.append(f"{where}: with several outputs every output needs a unique name")
    elif len(outputs) == 1 and names[0] is not None and names[0] != did:
        problems.append(f"{where}: the output name '{names[0]}' differs from the decision id (the page recommends the id for a single output)")
    for rule in rules:
        rule_id = rule.get("id")
        entries_in, entries_out = _children(rule, "inputEntry"), _children(rule, "outputEntry")
        if len(entries_in) != len(inputs):
            problems.append(f"{where}: rule '{rule_id}' has {len(entries_in)} input entries for {len(inputs)} inputs")
        if len(entries_out) != len(outputs):
            problems.append(f"{where}: rule '{rule_id}' has {len(entries_out)} output entries for {len(outputs)} outputs")
        for entry in entries_out:
            if not _text(entry):
                problems.append(f"{where}: rule '{rule_id}' has an empty output entry (an output entry is a FEEL expression)")


def _check_literal(decision: ET.Element, literal: ET.Element, problems: list[str]) -> None:
    did = decision.get("id")
    where = f"decision '{did}'"
    if not _text(literal):
        problems.append(f"{where}: the literal expression is empty")
    variable = _child(decision, "variable")
    if variable is None or not variable.get("name"):
        problems.append(f"{where}: a literal expression needs a variable with a name")
        return
    name = variable.get("name")
    if not IDENTIFIER.match(name):
        problems.append(f"{where}: variable name '{name}' may only have letters, digits and _")
    elif name != did:
        # A dependent decision reads a literal expression by its variable name (not by the decision id), so a
        # difference is a trap. The page recommends the decision id as the variable name.
        problems.append(f"{where}: the variable name '{name}' differs from the decision id")
    if variable.get("typeRef") is not None and variable.get("typeRef") not in TYPE_REFS:
        problems.append(f"{where}: the variable has the unknown typeRef '{variable.get('typeRef')}'")


def _check_requirements(root: ET.Element, problems: list[str]) -> None:
    decisions = {d.get("id"): d for d in _children(root, "decision")}
    inputs = {i.get("id") for i in _children(root, "inputData")}
    graph: dict[str, list[str]] = {}
    for did, decision in decisions.items():
        graph[did] = []
        for requirement in _children(decision, "informationRequirement"):
            for kind, known in (("requiredDecision", decisions), ("requiredInput", inputs)):
                for ref in _children(requirement, kind):
                    target = (ref.get("href") or "").lstrip("#")
                    if target not in known:
                        problems.append(f"decision '{did}': {kind} points to unknown '{target}'")
                    elif kind == "requiredDecision":
                        graph[did].append(target)
                        if target == did:
                            problems.append(f"decision '{did}' requires itself")
    state: dict[str, int] = {}

    def visit(node: str, path: list[str]) -> None:
        if state.get(node) == 2:
            return
        if state.get(node) == 1:
            problems.append("decisions require each other in a cycle: " + " -> ".join(path[path.index(node):] + [node]))
            return
        state[node] = 1
        for nxt in graph.get(node, []):
            if nxt != node:
                visit(nxt, path + [node])
        state[node] = 2

    for did in graph:
        visit(did, [])


def _check_diagram(root: ET.Element, problems: list[str]) -> None:
    """Diagram information, so the file opens as a picture in Camunda Modeler: a shape with bounds for every decision
    and input data, an edge with two waypoints for every information requirement."""
    shapes = {s.get("dmnElementRef"): s for s in root.iter(f"{{{DMNDI_NS}}}DMNShape")}
    edges = {e.get("dmnElementRef"): e for e in root.iter(f"{{{DMNDI_NS}}}DMNEdge")}
    if not shapes:
        problems.append("no diagram information (dmndi:DMNShape): the file would open without a picture")
        return
    elements = {el.get("id"): el for el in root if _local(el.tag) in ("decision", "inputData")}
    for element_id in elements:
        shape = shapes.get(element_id)
        if shape is None:
            problems.append(f"'{element_id}' has no dmndi:DMNShape")
            continue
        bounds = next((b for b in shape if _local(b.tag) == "Bounds"), None)
        if bounds is None or any(not bounds.get(a) for a in ("x", "y", "width", "height")):
            problems.append(f"the shape of '{element_id}' has no complete bounds")
    for ref in shapes:
        if ref not in elements:
            problems.append(f"a shape points to unknown element '{ref}'")
    requirement_ids = {
        r.get("id") for d in _children(root, "decision") for r in _children(d, "informationRequirement")
    }
    for requirement_id in requirement_ids:
        edge = edges.get(requirement_id)
        if edge is None:
            problems.append(f"information requirement '{requirement_id}' has no dmndi:DMNEdge")
        elif sum(1 for w in edge if _local(w.tag) == "waypoint") < 2:
            problems.append(f"the edge of '{requirement_id}' needs at least two waypoints")
    for ref in edges:
        if ref not in requirement_ids:
            problems.append(f"an edge points to unknown information requirement '{ref}'")


def validate_dmn(source: str) -> list[str]:
    """Return a list of problems; an empty list means the model passed."""
    try:
        root = ET.fromstring(source)
    except ET.ParseError as err:
        return [f"not well-formed XML: {err}"]
    if root.tag != f"{{{DMN_NS}}}definitions":
        return [f"root element is not a DMN 1.3 <definitions> in {DMN_NS}"]
    problems: list[str] = []
    for attribute in ("id", "name", "namespace"):
        if not root.get(attribute):
            problems.append(f"definitions has no {attribute}")
    ids = Counter(el.get("id") for el in root.iter() if el.get("id"))
    problems += [f"duplicate id '{i}'" for i, n in ids.items() if n > 1]
    decisions = _children(root, "decision")
    if not decisions:
        problems.append("no <decision> element")
    for decision in decisions:
        did = decision.get("id") or ""
        if not IDENTIFIER.match(did):
            problems.append(f"decision id '{did}' may only have letters, digits and _ (no dashes or spaces)")
        if not decision.get("name"):
            problems.append(f"decision '{did}' has no name")
        table, literal = _child(decision, "decisionTable"), _child(decision, "literalExpression")
        if (table is None) == (literal is None):
            problems.append(f"decision '{did}' needs a decision table or a literal expression, not both or neither")
        elif table is not None:
            _check_table(decision, table, problems)
        else:
            _check_literal(decision, literal, problems)
    _check_requirements(root, problems)
    _check_diagram(root, problems)
    return problems


def decision_ids(source: str) -> list[str]:
    """The decision ids a document defines, which is what a business rule task's decisionId refers to."""
    return [d.get("id") for d in _children(ET.fromstring(source), "decision")]


def default_files(root: Path = Path(".")) -> list[Path]:
    """Every model under bpmn/ and in the per-day snapshot folders."""
    return sorted(set(root.glob("bpmn/**/*.dmn")) | set(root.glob("Day-*/**/*.dmn")))


def main(argv: list[str]) -> int:
    files = [Path(a) for a in argv] or default_files()
    if not files:
        print("no .dmn files found")
        return 1
    failed = False
    for path in files:
        problems = validate_dmn(path.read_text(encoding="utf-8"))
        print(("FAIL " if problems else "OK   ") + str(path))
        for problem in problems:
            print(f"     - {problem}")
        failed = failed or bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
