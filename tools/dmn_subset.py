"""A small stand-in for Camunda's DMN decision engine, standard library only.

This is NOT Camunda's engine (Camunda 8 evaluates DMN with its own decision engine and FEEL with feel-scala). It reads
a .dmn file, evaluates a decision with a set of variables and says which rules matched, following the 8.10 docs pages
listed in docs/day25_credit_eligibility.md. Anything outside the slice raises DmnError, so a test fails loudly instead
of quietly evaluating something else.

What it does, each point taken from a docs page unless it says "my reading":
- A decision is a decision table or a literal expression. A required decision (informationRequirement) is evaluated
  first, once, and its result is a variable named after the decision id. A table with several outputs gives a context
  with one entry per output name (`eligibility.decision`); with one output it gives the bare value. A literal
  expression is read by its variable name. Input data (requiredInput) has no execution semantics and is ignored.
- An input entry is a FEEL unary test: `-` or an empty entry (always satisfied), a comparison (`< 18`), an interval
  (`[750..850]`, `(0.36..0.43]`, `]2..5[`), a disjunction (`"A", "B"`), `not(...)`, or an expression that uses the special
  variable `?` for the input value. Any other expression is a value (or a list of values) the input must equal. A rule is
  satisfied when every input entry is true; null (for example `null < 3`) is not true.
  My reading: an expression that contains `?` is a boolean test, one that does not is an equality, so `true` means "the
  input is true". The docs list both readings without saying how they are told apart.
- Hit policies UNIQUE (the default; two satisfied rules are an error, an incident in the engine), ANY (several, but all
  with the same output), FIRST, RULE ORDER (every satisfied rule, in rule order) and COLLECT (a list, whose order the
  docs call arbitrary: this stand-in gives rule order, tests must not rely on it) with the aggregators SUM, MIN, MAX and
  COUNT (one output only). PRIORITY and OUTPUT ORDER are not in the 8.10 list, so they are refused.
- Output entries and input expressions are FEEL, evaluated by tools/feel_subset.py.
My reading, because the pages do not say: no satisfied rule gives null for UNIQUE, ANY and FIRST and an empty list for
RULE ORDER and COLLECT; an aggregator over no rule is refused here; a typeRef is checked and a null passes, and a value of
the wrong type is an error (the page says the result is checked for conversion to the type, not which conversions
succeed). The numbers are Python ints and floats, the engine's are decimals.

    python tools/dmn_subset.py bpmn/day25_credit_eligibility.dmn creditOffer --vars-file tools/credit_applications.json:young-and-fine
    python tools/dmn_subset.py bpmn/day25_credit_eligibility.dmn riskBand --vars '{"creditScore": 700}'
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from feel_subset import FeelSubsetError, evaluate as feel_evaluate

DMN_NS = "https://www.omg.org/spec/DMN/20191111/MODEL/"
HIT_POLICIES = ("UNIQUE", "ANY", "FIRST", "RULE ORDER", "COLLECT")
AGGREGATIONS = ("SUM", "MIN", "MAX", "COUNT")
TYPES = {"number": "number", "string": "string", "boolean": "boolean"}  # the types this stand-in checks
KNOWN_TYPES = {"number", "string", "boolean", "time", "date", "dateTime", "dayTimeDuration", "yearMonthDuration", "Any"}
INPUT = "__input__"  # the special variable `?` is renamed to this before FEEL sees it


class DmnError(ValueError):
    """The model is outside the slice, or the evaluation fails (in the engine: an incident)."""


class HitPolicyViolation(DmnError):
    """UNIQUE with two satisfied rules, or ANY with different outputs."""


# ---- the model ------------------------------------------------------------------------------------


@dataclass
class Input:
    id: str
    label: str
    expression: str
    type_ref: str | None


@dataclass
class Output:
    id: str
    name: str | None
    type_ref: str | None


@dataclass
class Rule:
    id: str
    description: str
    input_entries: list[str]
    output_entries: list[str]


@dataclass
class Decision:
    id: str
    name: str
    requires: list[str] = field(default_factory=list)  # ids of required decisions
    hit_policy: str | None = None  # None: a literal expression
    aggregation: str | None = None
    inputs: list[Input] = field(default_factory=list)
    outputs: list[Output] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    expression: str | None = None
    variable: str | None = None
    variable_type: str | None = None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in el if _local(c.tag) == name), None)


def _text(el: ET.Element | None) -> str:
    text = _child(el, "text") if el is not None else None
    return (text.text or "").strip() if text is not None else ""


def load(source: str | Path) -> dict[str, Decision]:
    """Read a DMN document (XML text, or a path) into decisions by id."""
    text = source.read_text(encoding="utf-8") if isinstance(source, Path) else source
    try:
        root = ET.fromstring(text)
    except ET.ParseError as err:
        raise DmnError(f"not well-formed XML: {err}") from None
    if root.tag != f"{{{DMN_NS}}}definitions":
        raise DmnError(f"the root must be definitions in {DMN_NS}")
    decisions: dict[str, Decision] = {}
    for el in root:
        if _local(el.tag) != "decision":
            continue
        decision = Decision(el.get("id") or "", el.get("name") or "")
        if decision.id in decisions or not decision.id:
            raise DmnError(f"decision id '{decision.id}' is missing or used twice")
        for req in (c for c in el if _local(c.tag) == "informationRequirement"):
            required = _child(req, "requiredDecision")
            if required is not None:
                decision.requires.append((required.get("href") or "").lstrip("#"))
        table, literal = _child(el, "decisionTable"), _child(el, "literalExpression")
        if (table is None) == (literal is None):
            raise DmnError(f"decision '{decision.id}' must have a decision table or a literal expression, not both or neither")
        if literal is not None:
            variable = _child(el, "variable")
            if variable is None or not variable.get("name"):
                raise DmnError(f"decision '{decision.id}': a literal expression needs a variable with a name")
            decision.expression = _text(literal)
            decision.variable, decision.variable_type = variable.get("name"), variable.get("typeRef")
        else:
            _read_table(decision, table)
        decisions[decision.id] = decision
    if not decisions:
        raise DmnError("no decision in the document")
    for decision in decisions.values():
        for required in decision.requires:
            if required not in decisions:
                raise DmnError(f"decision '{decision.id}' requires unknown decision '{required}'")
    return decisions


def _read_table(decision: Decision, table: ET.Element) -> None:
    decision.hit_policy = table.get("hitPolicy") or "UNIQUE"
    decision.aggregation = table.get("aggregation")
    if decision.hit_policy not in HIT_POLICIES:
        raise DmnError(f"decision '{decision.id}': hit policy {decision.hit_policy!r} is not one of the 8.10 policies {HIT_POLICIES}")
    if decision.aggregation and (decision.hit_policy != "COLLECT" or decision.aggregation not in AGGREGATIONS):
        raise DmnError(f"decision '{decision.id}': aggregation {decision.aggregation!r} needs COLLECT and one of {AGGREGATIONS}")
    for el in table:
        kind = _local(el.tag)
        if kind == "input":
            expression = _child(el, "inputExpression")
            decision.inputs.append(Input(el.get("id") or "", el.get("label") or "", _text(expression),
                                         expression.get("typeRef") if expression is not None else None))
        elif kind == "output":
            decision.outputs.append(Output(el.get("id") or "", el.get("name"), el.get("typeRef")))
        elif kind == "rule":
            description = _child(el, "description")
            decision.rules.append(Rule(
                el.get("id") or "", (description.text or "").strip() if description is not None else "",
                [_text(c) for c in el if _local(c.tag) == "inputEntry"],
                [_text(c) for c in el if _local(c.tag) == "outputEntry"]))
    if not decision.inputs or not decision.outputs:
        raise DmnError(f"decision '{decision.id}': a decision table needs inputs and outputs")
    if len(decision.outputs) > 1 and (len({o.name for o in decision.outputs}) != len(decision.outputs) or None in {o.name for o in decision.outputs}):
        raise DmnError(f"decision '{decision.id}': with several outputs every output needs a unique name")
    if decision.aggregation and len(decision.outputs) != 1:
        raise DmnError(f"decision '{decision.id}': a collect with an aggregator can only have one output")
    for rule in decision.rules:
        if len(rule.input_entries) != len(decision.inputs) or len(rule.output_entries) != len(decision.outputs):
            raise DmnError(f"decision '{decision.id}' rule '{rule.id}': wrong number of entries")


# ---- unary tests ----------------------------------------------------------------------------------


def _rename_input_variable(text: str) -> str:
    """Replace the special variable `?` with a plain name, leaving string literals alone."""
    out, in_string, i = [], False, 0
    while i < len(text):
        c = text[i]
        if in_string:
            out.append(c)
            if c == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_string = False
        elif c == '"':
            in_string = True
            out.append(c)
        elif c == "?":
            out.append(INPUT)
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _contains_input_variable(text: str) -> bool:
    return INPUT in _rename_input_variable(text)


def _split_top_level(text: str) -> list[str]:
    """Split at commas that are not inside brackets, parentheses, braces or a string."""
    parts, depth, in_string, start, i = [], 0, False, 0, 0
    while i < len(text):
        c = text[i]
        if in_string:
            if c == "\\":
                i += 1
            elif c == '"':
                in_string = False
        elif c == '"':
            in_string = True
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts]


def _value(text: str, variables: dict[str, Any]) -> Any:
    try:
        return feel_evaluate("= " + _rename_input_variable(text), variables)
    except FeelSubsetError as err:
        raise DmnError(f"outside the stand-in's FEEL slice: {err}") from None


_INTERVAL = re.compile(r"^([(\[\]])\s*(.+?)\s*\.\.\s*(.+?)\s*([)\[\]])$", re.S)
_COMPARISON = re.compile(r"^(<=|>=|<|>)\s*(.+)$", re.S)
_NOT = re.compile(r"^not\s*\((.*)\)$", re.S)


def _compare(op: str, left: Any, right: Any) -> bool | None:
    """A unary-test comparison: both values numbers or both strings, otherwise null (the page: "the result is null")."""
    numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (left, right))
    strings = all(isinstance(v, str) for v in (left, right))
    if not (numbers or strings):
        return None
    return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[op]


def unary_test(text: str, value: Any, variables: dict[str, Any]) -> bool | None:
    """Does `value` pass this input entry? True, False, or None (null: not satisfied)."""
    text = text.strip()
    if text in ("", "-"):
        return True
    scope = {**variables, INPUT: value}
    parts = _split_top_level(text)
    if len(parts) > 1:  # a disjunction of unary tests
        results = [unary_test(part, value, variables) for part in parts]
        return True if any(r is True for r in results) else False if all(r is False for r in results) else None
    negated = _NOT.match(text)
    if negated:
        inner = unary_test(negated.group(1), value, variables)
        return None if inner is None else not inner
    comparison = _COMPARISON.match(text)
    if comparison:
        return _compare(comparison.group(1), value, _value(comparison.group(2), scope))
    interval = _INTERVAL.match(text)
    if interval and ".." in text:
        low_open, high_open = interval.group(1) in "(]", interval.group(4) in ")["
        low, high = _value(interval.group(2), scope), _value(interval.group(3), scope)
        lower = _compare(">" if low_open else ">=", value, low)
        upper = _compare("<" if high_open else "<=", value, high)
        return None if lower is None or upper is None else lower and upper
    result = _value(text, scope)
    if _contains_input_variable(text):  # my reading: with `?` the expression is a boolean test
        return result if isinstance(result, bool) else None
    if isinstance(result, list):
        return any(_equal(value, item) for item in result)
    return _equal(value, result)


def _equal(left: Any, right: Any) -> bool | None:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) != isinstance(right, bool):
        return None
    if isinstance(left, (int, float)) and isinstance(right, (int, float)) or type(left) is type(right):
        return left == right
    return None


# ---- evaluation -----------------------------------------------------------------------------------


@dataclass
class DecisionResult:
    decision_id: str
    output: Any
    matched_rules: list[str] = field(default_factory=list)  # rule ids, in rule order
    inputs: dict[str, Any] = field(default_factory=dict)  # evaluated input values by input id


@dataclass
class Evaluation:
    output: Any
    decisions: dict[str, DecisionResult]  # every decision evaluated, required ones first

    def matched(self, decision_id: str) -> list[str]:
        return self.decisions[decision_id].matched_rules


def _check_type(value: Any, type_ref: str | None, what: str) -> None:
    if type_ref is None or value is None or type_ref not in TYPES:
        return
    kind = "boolean" if isinstance(value, bool) else "number" if isinstance(value, (int, float)) else "string" if isinstance(value, str) else "other"
    if kind != TYPES[type_ref]:
        raise DmnError(f"{what}: {value!r} is not a {type_ref}")


def _outputs(decision: Decision, rule: Rule, variables: dict[str, Any]) -> Any:
    values = []
    for output, text in zip(decision.outputs, rule.output_entries):
        if not text.strip():
            raise DmnError(f"decision '{decision.id}' rule '{rule.id}': an empty output entry is outside this stand-in")
        value = _value(text, variables)
        _check_type(value, output.type_ref, f"decision '{decision.id}' rule '{rule.id}' output")
        values.append(value)
    if len(values) == 1:
        return values[0]
    return {output.name: value for output, value in zip(decision.outputs, values)}


def _aggregate(kind: str, values: list[Any]) -> Any:
    if not values:
        raise DmnError("an aggregator over no satisfied rule: the docs do not say what that gives")
    if kind == "COUNT":
        return len(values)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values):
        raise DmnError(f"the {kind} aggregator needs numbers, got {values!r}")
    return {"SUM": sum, "MIN": min, "MAX": max}[kind](values)


def _evaluate_table(decision: Decision, variables: dict[str, Any]) -> DecisionResult:
    inputs: dict[str, Any] = {}
    for column in decision.inputs:
        value = _value(column.expression, variables)
        _check_type(value, column.type_ref, f"decision '{decision.id}' input '{column.label or column.id}'")
        inputs[column.id] = value
    matched = [
        rule for rule in decision.rules
        if all(unary_test(entry, inputs[column.id], variables) is True for column, entry in zip(decision.inputs, rule.input_entries))
    ]
    policy = decision.hit_policy
    if policy == "UNIQUE":
        if len(matched) > 1:
            raise HitPolicyViolation(f"decision '{decision.id}': UNIQUE, but {len(matched)} rules are satisfied: {[r.id for r in matched]}")
        chosen = matched
    elif policy == "FIRST":
        chosen = matched[:1]
    elif policy == "ANY":
        outputs = [_outputs(decision, rule, variables) for rule in matched]
        if any(output != outputs[0] for output in outputs):
            raise HitPolicyViolation(f"decision '{decision.id}': ANY, but the satisfied rules give different outputs")
        chosen = matched[:1]
    else:
        chosen = matched
    results = [_outputs(decision, rule, variables) for rule in chosen]
    if policy in ("UNIQUE", "FIRST", "ANY"):
        output = results[0] if results else None
    elif decision.aggregation:
        output = _aggregate(decision.aggregation, results)
    else:
        output = results  # RULE ORDER and COLLECT: a list
    return DecisionResult(decision.id, output, [r.id for r in chosen], inputs)


def evaluate_decision(decisions: dict[str, Decision], decision_id: str, variables: dict[str, Any]) -> Evaluation:
    """Evaluate a decision and the decisions it requires. The variables are the process variables of the call."""
    if decision_id not in decisions:
        raise DmnError(f"no decision '{decision_id}'")
    scope = dict(variables)
    results: dict[str, DecisionResult] = {}
    visiting: list[str] = []

    def run(did: str) -> DecisionResult:
        if did in results:
            return results[did]
        if did in visiting:
            raise DmnError(f"the decisions require each other in a cycle: {visiting + [did]}")
        visiting.append(did)
        decision = decisions[did]
        for required in decision.requires:
            run(required)
        if decision.expression is not None:
            value = _value(decision.expression, scope)
            _check_type(value, decision.variable_type, f"decision '{did}' result")
            result = DecisionResult(did, value)
            scope[decision.variable or did] = value
        else:
            result = _evaluate_table(decision, scope)
            scope[did] = result.output  # a table is read by its decision id
        visiting.pop()
        results[did] = result
        return result

    return Evaluation(run(decision_id).output, results)


def evaluate_file(path: str | Path, decision_id: str, variables: dict[str, Any]) -> Evaluation:
    return evaluate_decision(load(Path(path)), decision_id, variables)


# ---- command line ---------------------------------------------------------------------------------


def _variables(args: argparse.Namespace) -> dict[str, Any]:
    if args.vars_file:
        name, _, case = args.vars_file.partition(":")
        data = json.loads(Path(name).read_text(encoding="utf-8"))
        if case:
            cases = data.get("applications", data)
            match = next((c for c in cases if c.get("name") == case), None) if isinstance(cases, list) else cases.get(case)
            if match is None:
                raise DmnError(f"no case '{case}' in {name}")
            return match.get("variables", match)
        return data
    return json.loads(args.vars or "{}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dmn_subset.py", description="Evaluate a decision in the stand-in. Not Camunda.")
    parser.add_argument("file", help="the .dmn file")
    parser.add_argument("decision", help="the decision id to evaluate")
    parser.add_argument("--vars", help="the variables as a JSON object")
    parser.add_argument("--vars-file", help="a JSON file; FILE:CASE picks the case with that name from its 'applications' list")
    args = parser.parse_args(argv)
    try:
        evaluation = evaluate_file(args.file, args.decision, _variables(args))
    except (DmnError, OSError, ValueError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(json.dumps({"output": evaluation.output,
                      "evaluatedDecisions": [{"decisionId": d.decision_id, "output": d.output, "matchedRules": d.matched_rules}
                                             for d in evaluation.decisions.values()]}, indent=2))
    print("stand-in evaluation, not Camunda's engine", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
