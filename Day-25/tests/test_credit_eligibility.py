"""Day 25: DMN decision tables, advanced FEEL and business rules: a credit eligibility engine.

The decisions are run in tools/dmn_subset.py, a stand-in written for this repo. It is NOT Camunda's decision engine; it
follows the 8.10 pages listed in docs/day25_credit_eligibility.md and fails loudly outside them. A passing test here
says the rules do what the notes say, not that a cluster agrees. Nothing here talks to a Camunda cluster.

This file is copied into Day-25/tests with the MODELS and TOOLS lines pointing at that folder, so keep it free of other
repo-only paths.
"""

import itertools
import json
import random
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import evaluate_decision as ed
from camunda_ops import Client, OpsError
from dmn_subset import DmnError, HitPolicyViolation, evaluate_decision, load, main as dmn_main, unary_test
from feel_subset import evaluate
from validate_bpmn import validate_bpmn
from validate_dmn import decision_ids, validate_dmn

MODELS = Path(__file__).resolve().parents[1]
TOOLS = MODELS
SAMPLES = TOOLS / "credit_applications.json"
DMN = MODELS / "day25_credit_eligibility.dmn"
BPMN = MODELS / "day25_credit_check.bpmn"
DMN_SOURCE = DMN.read_text(encoding="utf-8")
MODEL = load(DMN)


def applicant(**overrides):
    values = dict(creditScore=720, annualIncome=60000, monthlyDebtPayments=1000, age=34, hasRecentDefault=False,
                  requestedAmount=20000, employmentStatus="EMPLOYED")
    values.update(overrides)
    return values


def without(*names):
    return {k: v for k, v in applicant().items() if k not in names}


def run(decision, variables):
    return evaluate_decision(MODEL, decision, variables)


def offer(**overrides):
    return run("creditOffer", applicant(**overrides)).output


# ---- unary tests, the input entries of a decision table --------------------------------------------------


@pytest.mark.parametrize("entry, value, expected", [
    ("-", 5, True), ("", "x", True), ("< 18", 17, True), ("< 18", 18, False), ("<= 18", 18, True),
    ("> 3", 4, True), (">= 3", 3, True), ('"valid"', "valid", True), ('"valid"', "other", False),
    ("[2..5]", 2, True), ("[2..5]", 5, True), ("(2..5)", 2, False), ("(2..5)", 5, False), ("(2..5]", 5, True),
    ("]2..5[", 3, True), ("]2..5[", 5, False), ("[2..5)", 5, False),
    ("2, 3, 4", 3, True), ("2, 3, 4", 5, False), ("< 10, > 50", 5, True), ("< 10, > 50", 20, False),
    ('not("valid")', "valid", False), ('not("valid")', "x", True), ("not(2, 3)", 4, True), ("not(2, 3)", 3, False),
    ("[1, 2, 3]", 2, True), ("[1, 2, 3]", 9, False),
    ("true", True, True), ("true", False, False), ("false", False, True),
    ("? > 3", 5, True), ("? > 3", 1, False), ("? = 2", 2, True),
    ("? = null", None, True), ("? = null", 0, False),
])
def test_unary_tests_follow_the_page(entry, value, expected):
    assert unary_test(entry, value, {}) is expected


def test_a_comparison_of_different_types_is_null_not_false():
    # "Both values must be of the same type. Otherwise, the result is null." A rule needs true, so null is no hit.
    assert unary_test("< 18", "seventeen", {}) is None
    assert unary_test("< 18", None, {}) is None
    assert unary_test('"a", "b"', None, {}) is False
    assert unary_test("[1..2]", "x", {}) is None


def test_an_entry_can_read_the_other_variables():
    assert unary_test("> limit", 5, {"limit": 3}) is True
    assert unary_test("[low..high]", 5, {"low": 1, "high": 9}) is True


def test_question_mark_inside_a_string_is_left_alone():
    assert unary_test('"what?"', "what?", {}) is True


# ---- the hit policies, on small tables of their own ------------------------------------------------------


def table_model(hit, rules, *, aggregation=None, outputs=("out",), inputs=("x",)):
    attrs = f' hitPolicy="{hit}"' if hit else ""
    attrs += f' aggregation="{aggregation}"' if aggregation else ""
    columns = "".join(f'<input id="i{n}"><inputExpression{"" if name == "season" else " typeRef=" + chr(34) + "number" + chr(34)}>'
                      f'<text>{name}</text></inputExpression></input>' for n, name in enumerate(inputs))
    columns += "".join(f'<output id="o{n}" name="{name}"/>' for n, name in enumerate(outputs))
    body = ""
    for n, (conditions, results) in enumerate(rules):
        body += f'<rule id="r{n}">' + "".join(f"<inputEntry><text><![CDATA[{c}]]></text></inputEntry>" for c in conditions)
        body += "".join(f"<outputEntry><text>{r}</text></outputEntry>" for r in results) + "</rule>"
    return load(f'<definitions xmlns="https://www.omg.org/spec/DMN/20191111/MODEL/" id="d" name="d" namespace="n">'
                f'<decision id="t" name="t"><decisionTable id="dt"{attrs}>{columns}{body}</decisionTable></decision></definitions>')


def table(model, **variables):
    return evaluate_decision(model, "t", variables)


SEASONS = [(['"Summer"', "> 20"], ['"Salad"']), (['"Summer"', "< 22"], ['"Soup"'])]  # overlap at 21


def test_unique_is_the_default_and_two_satisfied_rules_are_an_error():
    model = table_model(None, [(["> 0"], ["1"]), (["> 5"], ["2"])])
    assert table(model, x=-1).output is None  # no rule: null (my reading)
    assert table(model, x=3).output == 1
    with pytest.raises(HitPolicyViolation, match="UNIQUE"):
        table(model, x=7)


def test_the_docs_overlapping_example_violates_unique_at_the_overlap_only():
    model = table_model("UNIQUE", SEASONS, inputs=("season", "temp"))
    assert table(model, season="Summer", temp=25).output == "Salad"
    assert table(model, season="Summer", temp=10).output == "Soup"
    with pytest.raises(HitPolicyViolation):
        table(model, season="Summer", temp=21)


def test_first_takes_the_first_satisfied_rule_even_when_several_are():
    model = table_model("FIRST", SEASONS, inputs=("season", "temp"))
    assert table(model, season="Summer", temp=21).output == "Salad"
    assert table(model, season="Winter", temp=21).output is None


def test_any_accepts_several_rules_only_with_the_same_output():
    same = table_model("ANY", [(["> 0"], ['"no"']), (["> 5"], ['"no"'])])
    assert table(same, x=7).output == "no"
    different = table_model("ANY", [(["> 0"], ['"no"']), (["> 5"], ['"yes"'])])
    with pytest.raises(HitPolicyViolation, match="ANY"):
        table(different, x=7)
    assert table(different, x=3).output == "no"


def test_rule_order_lists_every_satisfied_rule_in_table_order_and_collect_lists_them_too():
    rules = [(["> 0"], ["10"]), (["> 5"], ["20"]), (["> 9"], ["30"])]
    assert table(table_model("RULE ORDER", rules), x=6).output == [10, 20]
    assert table(table_model("RULE ORDER", rules), x=-1).output == []
    assert sorted(table(table_model("COLLECT", rules), x=10).output) == [10, 20, 30]  # the docs: arbitrary order


@pytest.mark.parametrize("aggregation, expected", [("SUM", 60), ("MIN", 10), ("MAX", 30), ("COUNT", 3)])
def test_collect_aggregators(aggregation, expected):
    rules = [(["> 0"], ["10"]), (["> 5"], ["20"]), (["> 9"], ["30"])]
    assert table(table_model("COLLECT", rules, aggregation=aggregation), x=10).output == expected


def test_an_aggregator_over_no_rule_is_refused_because_the_docs_are_silent():
    model = table_model("COLLECT", [(["> 100"], ["1"])], aggregation="SUM")
    with pytest.raises(DmnError, match="do not say"):
        table(model, x=1)


def test_several_outputs_make_a_context_and_one_output_a_bare_value():
    model = table_model("FIRST", [(["> 0"], ['"a"', "1"])], outputs=("letter", "number"))
    assert table(model, x=1).output == {"letter": "a", "number": 1}
    assert table(model, x=1).matched("t") == ["r0"]


@pytest.mark.parametrize("hit", ["PRIORITY", "OUTPUT ORDER"])
def test_hit_policies_that_are_not_in_the_810_list_are_refused(hit):
    with pytest.raises(DmnError, match="8.10 policies"):
        table_model(hit, [(["> 0"], ["1"])])


def test_an_aggregator_needs_collect_and_one_output():
    with pytest.raises(DmnError):
        table_model("FIRST", [(["> 0"], ["1"])], aggregation="SUM")
    with pytest.raises(DmnError, match="only have one output"):
        table_model("COLLECT", [(["> 0"], ["1", "2"])], aggregation="SUM", outputs=("a", "b"))


def test_several_outputs_need_unique_names():
    with pytest.raises(DmnError, match="unique name"):
        table_model("FIRST", [(["> 0"], ["1", "2"])], outputs=("a", "a"))


def test_a_value_of_the_wrong_type_for_a_typeref_fails():
    model = table_model("FIRST", [(["-"], ["1"])])
    with pytest.raises(DmnError, match="not a number"):
        table(model, x="seven")
    assert table(model, x=None).output == 1  # null passes the check (my reading)


def test_an_empty_output_entry_and_unknown_decisions_are_refused():
    model = table_model("FIRST", [(["-"], [""])])
    with pytest.raises(DmnError, match="empty output entry"):
        table(model, x=1)
    with pytest.raises(DmnError, match="no decision"):
        evaluate_decision(model, "nope", {})


def test_decisions_that_require_each_other_are_refused():
    source = ('<definitions xmlns="https://www.omg.org/spec/DMN/20191111/MODEL/" id="d" name="d" namespace="n">'
              '<decision id="a" name="a"><informationRequirement><requiredDecision href="#b"/></informationRequirement>'
              '<variable name="a"/><literalExpression><text>1</text></literalExpression></decision>'
              '<decision id="b" name="b"><informationRequirement><requiredDecision href="#a"/></informationRequirement>'
              '<variable name="b"/><literalExpression><text>1</text></literalExpression></decision></definitions>')
    with pytest.raises(DmnError, match="cycle"):
        evaluate_decision(load(source), "a", {})


def test_a_literal_expression_is_read_by_its_variable_name_and_a_table_by_its_decision_id():
    source = ('<definitions xmlns="https://www.omg.org/spec/DMN/20191111/MODEL/" id="d" name="d" namespace="n">'
              '<decision id="base" name="base"><variable name="baseValue"/><literalExpression><text>20</text></literalExpression></decision>'
              '<decision id="total" name="total"><informationRequirement><requiredDecision href="#base"/></informationRequirement>'
              '<variable name="total"/><literalExpression><text>baseValue + 1</text></literalExpression></decision></definitions>')
    assert evaluate_decision(load(source), "total", {}).output == 21


# ---- the validator -----------------------------------------------------------------------------------------


MINIMAL = """<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="https://www.omg.org/spec/DMN/20191111/MODEL/" xmlns:dmndi="https://www.omg.org/spec/DMN/20191111/DMNDI/" xmlns:dc="http://www.omg.org/spec/DMN/20180521/DC/" xmlns:di="http://www.omg.org/spec/DMN/20180521/DI/" id="defs" name="Defs" namespace="http://camunda.org/schema/1.0/dmn">
  <inputData id="age" name="Age" />
  <decision id="adult" name="Adult">
    <informationRequirement id="adult_needs_age"><requiredInput href="#age" /></informationRequirement>
    <decisionTable id="adult_table" hitPolicy="FIRST">
      <input id="adult_in1" label="Age"><inputExpression id="adult_in1_e" typeRef="number"><text>age</text></inputExpression></input>
      <output id="adult_out1" name="adult" typeRef="boolean" />
      <rule id="r1"><inputEntry id="r1i"><text>&gt;= 18</text></inputEntry><outputEntry id="r1o"><text>true</text></outputEntry></rule>
      <rule id="r2"><inputEntry id="r2i"><text>-</text></inputEntry><outputEntry id="r2o"><text>false</text></outputEntry></rule>
    </decisionTable>
  </decision>
  <dmndi:DMNDI><dmndi:DMNDiagram id="dia">
    <dmndi:DMNShape id="s1" dmnElementRef="age"><dc:Bounds x="10" y="200" width="125" height="45" /></dmndi:DMNShape>
    <dmndi:DMNShape id="s2" dmnElementRef="adult"><dc:Bounds x="10" y="20" width="180" height="80" /></dmndi:DMNShape>
    <dmndi:DMNEdge id="e1" dmnElementRef="adult_needs_age"><di:waypoint x="70" y="200" /><di:waypoint x="100" y="100" /></dmndi:DMNEdge>
  </dmndi:DMNDiagram></dmndi:DMNDI>
</definitions>
"""

LITERAL = """<decision id="age2" name="Age 2"><variable id="v" name="age2" typeRef="number" /><literalExpression id="le"><text>age + 1</text></literalExpression></decision>"""


def broken(old, new, source=MINIMAL):
    assert old in source, old
    return validate_dmn(source.replace(old, new, 1))


def test_the_minimal_model_passes():
    assert validate_dmn(MINIMAL) == []


@pytest.mark.parametrize("old, new, expected", [
    ('hitPolicy="FIRST"', 'hitPolicy="PRIORITY"', "hit policy 'PRIORITY'"),
    ('hitPolicy="FIRST"', 'hitPolicy="FIRST" aggregation="SUM"', "an aggregation needs the COLLECT"),
    ('hitPolicy="FIRST"', 'hitPolicy="COLLECT" aggregation="AVG"', "aggregation 'AVG'"),
    ('<decision id="adult"', '<decision id="adult-check"', "may only have letters, digits and _"),
    ('<decision id="adult"', '<decision id="1adult"', "may only have letters, digits and _"),
    ('name="Adult"', 'name=""', "has no name"),
    ('<text>true</text>', '<text></text>', "empty output entry"),
    ('<output id="adult_out1" name="adult" typeRef="boolean" />', '<output id="adult_out1" name="adult" typeRef="bool" />', "unknown typeRef 'bool'"),
    ('typeRef="number"><text>age', 'typeRef="integer"><text>age', "unknown typeRef 'integer'"),
    ('<output id="adult_out1" name="adult"', '<output id="adult_out1" name="grown up"', "output name 'grown up'"),
    ('<output id="adult_out1" name="adult"', '<output id="adult_out1" name="other"', "differs from the decision id"),
    ('<rule id="r1"><inputEntry id="r1i"><text>&gt;= 18</text></inputEntry>', '<rule id="r1">', "0 input entries for 1 inputs"),
    ('<outputEntry id="r2o"><text>false</text></outputEntry>', '', "0 output entries for 1 outputs"),
    ('<text>age</text>', '<text> </text>', "has no input expression"),
    ('id="r2i"', 'id="r1i"', "duplicate id 'r1i'"),
    ('<requiredInput href="#age" />', '<requiredInput href="#years" />', "unknown 'years'"),
    ('<dmndi:DMNEdge id="e1" dmnElementRef="adult_needs_age"><di:waypoint x="70" y="200" /><di:waypoint x="100" y="100" /></dmndi:DMNEdge>', '', "has no dmndi:DMNEdge"),
    ('<di:waypoint x="100" y="100" />', '', "at least two waypoints"),
    ('<dmndi:DMNShape id="s1" dmnElementRef="age"><dc:Bounds x="10" y="200" width="125" height="45" /></dmndi:DMNShape>', '', "'age' has no dmndi:DMNShape"),
    ('<dc:Bounds x="10" y="200" width="125" height="45" />', '<dc:Bounds x="10" y="200" />', "no complete bounds"),
    ('dmnElementRef="adult"', 'dmnElementRef="grown"', "points to unknown element 'grown'"),
    ('namespace="http://camunda.org/schema/1.0/dmn"', '', "no namespace"),
])
def test_each_rule_of_the_validator_has_a_broken_model(old, new, expected):
    assert any(expected in problem for problem in broken(old, new)), broken(old, new)


def test_a_table_with_two_outputs_needs_unique_names():
    two = MINIMAL.replace('<output id="adult_out1" name="adult" typeRef="boolean" />',
                          '<output id="adult_out1" name="a" /><output id="adult_out2" name="a" />')
    two = two.replace('<outputEntry id="r1o"><text>true</text></outputEntry>', '<outputEntry id="r1o"><text>1</text></outputEntry><outputEntry id="r1p"><text>2</text></outputEntry>')
    two = two.replace('<outputEntry id="r2o"><text>false</text></outputEntry>', '<outputEntry id="r2o"><text>1</text></outputEntry><outputEntry id="r2p"><text>2</text></outputEntry>')
    assert any("unique name" in p for p in validate_dmn(two))
    assert validate_dmn(two.replace('name="a" /><output id="adult_out2" name="a"', 'name="a" /><output id="adult_out2" name="b"')) == []


def test_an_aggregator_with_two_outputs_is_a_problem():
    bad = MINIMAL.replace('hitPolicy="FIRST"', 'hitPolicy="COLLECT" aggregation="SUM"').replace(
        '<output id="adult_out1" name="adult" typeRef="boolean" />', '<output id="adult_out1" name="a" /><output id="adult_out2" name="b" />')
    assert any("can only have one output" in p for p in validate_dmn(bad))


def test_a_literal_expression_needs_a_variable_named_like_the_decision():
    ok = MINIMAL.replace("</decision>\n  <dmndi", "</decision>\n  " + LITERAL + "\n  <dmndi", 1)
    problems = validate_dmn(ok)
    assert problems == ["'age2' has no dmndi:DMNShape"]  # only the picture is missing
    assert any("differs from the decision id" in p for p in validate_dmn(ok.replace('name="age2"', 'name="other"')))
    assert any("needs a variable" in p for p in validate_dmn(ok.replace('<variable id="v" name="age2" typeRef="number" />', "")))
    assert any("literal expression is empty" in p for p in validate_dmn(ok.replace("<text>age + 1</text>", "<text/>")))
    assert any("not both or neither" in p for p in validate_dmn(ok.replace("<literalExpression", "<other").replace("</literalExpression>", "</other>")))


def test_decisions_that_require_each_other_are_a_problem_for_the_validator_too():
    two = MINIMAL.replace("</decision>\n  <dmndi", """</decision>
  <decision id="b" name="B"><informationRequirement id="b_needs_adult"><requiredDecision href="#adult" /></informationRequirement><variable name="b" /><literalExpression><text>1</text></literalExpression></decision>
  <dmndi""", 1)
    cyclic = two.replace('<requiredInput href="#age" />', '<requiredInput href="#age" /></informationRequirement><informationRequirement id="adult_needs_b"><requiredDecision href="#b" />')
    assert any("cycle" in p for p in validate_dmn(cyclic))
    assert not any("cycle" in p for p in validate_dmn(two))


@pytest.mark.parametrize("source, expected", [("<definitions", "not well-formed"), ("<definitions/>", "root element is not a DMN 1.3")])
def test_unreadable_files(source, expected):
    assert expected in validate_dmn(source)[0]


def test_the_credit_model_passes_the_validator_and_the_ids_are_listed():
    assert validate_dmn(DMN_SOURCE) == []
    assert decision_ids(DMN_SOURCE) == ["riskBand", "debtToIncome", "eligibility", "reviewFlags", "creditOffer"]


# ---- the model's structure ----------------------------------------------------------------------------------


def test_the_decisions_use_the_hit_policies_the_notes_say():
    policies = {d.id: (d.hit_policy, d.aggregation, len(d.rules)) for d in MODEL.values() if d.hit_policy}
    assert policies == {"riskBand": ("UNIQUE", None, 5), "eligibility": ("FIRST", None, 12), "reviewFlags": ("COLLECT", None, 5)}
    assert MODEL["debtToIncome"].expression and MODEL["creditOffer"].expression


def test_the_required_decisions_are_the_ones_the_expressions_read():
    assert MODEL["eligibility"].requires == ["riskBand", "debtToIncome"]
    assert MODEL["creditOffer"].requires == ["eligibility", "riskBand", "reviewFlags"]
    assert not MODEL["riskBand"].requires and not MODEL["reviewFlags"].requires and not MODEL["debtToIncome"].requires


def test_every_variable_the_model_reads_is_declared_as_input_data():
    """The DRD is the picture people read: each process variable a decision reads has an input data element named
    after it, and every input data element is read by some decision."""
    import re
    import xml.etree.ElementTree as ET
    ns = "{https://www.omg.org/spec/DMN/20191111/MODEL/}"
    declared = {el.get("id") for el in ET.fromstring(DMN_SOURCE).iter(f"{ns}inputData")}
    assert declared == {"creditScore", "annualIncome", "monthlyDebtPayments", "age", "hasRecentDefault",
                        "requestedAmount", "employmentStatus"}
    texts = [i.expression for d in MODEL.values() for i in d.inputs]
    texts += [e for d in MODEL.values() for r in d.rules for e in r.output_entries + r.input_entries]
    texts += [d.expression for d in MODEL.values() if d.expression]
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", " ".join(re.sub(r'"[^"]*"', " ", t) for t in texts)))
    assert declared <= words, declared - words
    names = {"if", "then", "else", "and", "or", "not", "null", "true", "false", "min", "floor", "count", "decision",
             "reason", "amount", "needsReview"}
    assert words - names - declared - set(MODEL) == set()  # nothing else is read: no undeclared variable


def test_every_decision_id_is_a_name_a_dependent_decision_can_use():
    for decision in MODEL.values():
        assert decision.id.isidentifier(), decision.id
        assert decision.variable in (None, decision.id)
        for output in decision.outputs:
            assert output.name.isidentifier()


# ---- risk band: UNIQUE, so its ranges must not overlap and should not leave holes --------------------------


@pytest.mark.parametrize("score, band", [
    (-5, "INVALID"), (0, "INVALID"), (299, "INVALID"), (299.9, "INVALID"), (300, "D"), (619, "D"), (619.5, "D"),
    (620, "C"), (679, "C"), (680, "B"), (749, "B"), (749.9, "B"), (750, "A"), (850, "A"), (850.1, "INVALID"), (851, "INVALID"),
])
def test_risk_band_edges(score, band):
    result = run("riskBand", {"creditScore": score})
    assert result.output == band and len(result.matched("riskBand")) == 1


def test_risk_band_never_matches_two_rules_and_leaves_no_whole_score_without_one():
    for score in range(-20, 1021):
        assert len(run("riskBand", {"creditScore": score}).matched("riskBand")) == 1, score
    for score in (x / 10 for x in range(2900, 3100)):
        assert len(run("riskBand", {"creditScore": score}).matched("riskBand")) == 1, score


def test_a_missing_or_text_score_is_not_a_band():
    assert run("riskBand", {}).output is None  # no rule is satisfied: null (my reading of the page)
    with pytest.raises(DmnError, match="not a number"):
        run("riskBand", {"creditScore": "720"})


# ---- debt to income: a literal expression --------------------------------------------------------------------


@pytest.mark.parametrize("income, debt, expected", [
    (60000, 1000, 0.2), (50000, 0, 0), (50000, 1500, 0.36), (1200000, 43000, 0.43),
    (0, 1000, None), (-5, 1000, None), (None, 1000, None), (60000, None, None),
])
def test_debt_to_income(income, debt, expected):
    assert run("debtToIncome", {"annualIncome": income, "monthlyDebtPayments": debt}).output == expected


# ---- eligibility: FIRST, rule by rule -------------------------------------------------------------------------


RULE_CASES = [  # (variables, rule number that must be the first hit, decision, reason)
    (applicant(age=17), 1, "REJECT", "UNDER_AGE"),
    (applicant(annualIncome=0), 2, "REJECT", "NO_INCOME"),
    (applicant(requestedAmount=0), 3, "REJECT", "INVALID_AMOUNT"),
    (applicant(hasRecentDefault=True), 4, "REJECT", "RECENT_DEFAULT"),
    (applicant(creditScore=580), 5, "REJECT", "RISK_BAND_D"),
    (applicant(creditScore=900), 6, "REFER", "INVALID_SCORE"),
    (applicant(annualIncome=None), 7, "REFER", "RATIO_UNKNOWN"),
    (applicant(monthlyDebtPayments=None), 7, "REFER", "RATIO_UNKNOWN"),
    (applicant(annualIncome=50000, monthlyDebtPayments=2000), 8, "REJECT", "DEBT_TOO_HIGH"),
    (applicant(), 9, "APPROVE", "WITHIN_POLICY"),
    (applicant(creditScore=650), 10, "REFER", "RISK_BAND_C"),
    (applicant(annualIncome=50000, monthlyDebtPayments=1600), 11, "REFER", "DEBT_NEAR_LIMIT"),
    (without("age"), 12, "REFER", "NO_RULE_APPROVED"),
]


@pytest.mark.parametrize("variables, rule, decision, reason", RULE_CASES)
def test_each_rule_of_eligibility_gives_its_decision(variables, rule, decision, reason):
    result = run("eligibility", variables)
    assert result.output == {"decision": decision, "reason": reason}
    assert result.matched("eligibility") == [f"eligibility_rule{rule}"]  # FIRST: only the first satisfied rule is kept


def test_the_cases_hit_every_rule_of_every_table():
    hit = {"riskBand": set(), "eligibility": set(), "reviewFlags": set()}
    for variables, *_ in RULE_CASES:
        for table_id in hit:
            hit[table_id] |= set(run("creditOffer", variables).matched(table_id))
    for score in (800, 700, 650, 500, 100):
        hit["riskBand"] |= set(run("riskBand", {"creditScore": score}).matched("riskBand"))
    for status, income, requested in (("SELF_EMPLOYED", 100000, 10000), ("STUDENT", 1, 1), ("FREELANCE", 1, 1),
                                      ("EMPLOYED", 1000, 900), ("EMPLOYED", 100000, 60000)):
        variables = applicant(employmentStatus=status, annualIncome=income, requestedAmount=requested)
        hit["reviewFlags"] |= set(run("reviewFlags", variables).matched("reviewFlags"))
    for table_id, ids in hit.items():
        assert ids == {rule.id for rule in MODEL[table_id].rules}, (table_id, {r.id for r in MODEL[table_id].rules} - ids)


def test_the_order_of_the_rules_is_the_policy():
    """FIRST: when several rules would fit, the one higher up wins. These pairs would flip if the rows were swapped."""
    assert run("eligibility", applicant(age=17, hasRecentDefault=True)).output["reason"] == "UNDER_AGE"
    assert run("eligibility", applicant(hasRecentDefault=True, creditScore=580)).output["reason"] == "RECENT_DEFAULT"
    assert run("eligibility", applicant(creditScore=900, annualIncome=50000, monthlyDebtPayments=2000)).output == {
        "decision": "REFER", "reason": "INVALID_SCORE"}  # a data error is looked at before a high ratio rejects
    assert run("eligibility", applicant(creditScore=580, annualIncome=50000, monthlyDebtPayments=2000)).output["reason"] == "RISK_BAND_D"
    assert run("eligibility", applicant(annualIncome=0, hasRecentDefault=True)).output["reason"] == "NO_INCOME"


@pytest.mark.parametrize("income, debt, decision, reason", [
    (50000, 1500, "APPROVE", "WITHIN_POLICY"),      # 0.36 exactly: approved
    (50000, 1501, "REFER", "DEBT_NEAR_LIMIT"),      # just above 0.36
    (1200000, 43000, "REFER", "DEBT_NEAR_LIMIT"),   # 0.43 exactly: still refer
    (1200000, 43001, "REJECT", "DEBT_TOO_HIGH"),    # just above 0.43
])
def test_debt_ratio_boundaries(income, debt, decision, reason):
    assert run("eligibility", applicant(annualIncome=income, monthlyDebtPayments=debt)).output == {"decision": decision, "reason": reason}


@pytest.mark.parametrize("age, decision", [(17, "REJECT"), (18, "APPROVE"), (19, "APPROVE"), (120, "APPROVE")])
def test_age_boundary(age, decision):
    assert run("eligibility", applicant(age=age)).output["decision"] == decision


@pytest.mark.parametrize("name", ["creditScore", "annualIncome", "monthlyDebtPayments", "age", "hasRecentDefault", "requestedAmount"])
def test_a_missing_input_is_never_approved(name):
    """The approval rule asks for every condition outright, and the last rule hands everything else to a person."""
    result = run("creditOffer", without(name)).output
    assert result["decision"] != "APPROVE" and result["amount"] == 0, name


def test_a_missing_employment_status_is_flagged_not_blocking():
    result = run("creditOffer", without("employmentStatus")).output
    assert result["decision"] == "APPROVE" and result["reviewFlags"] == ["UNKNOWN_EMPLOYMENT"] and result["needsReview"] is True


def test_a_boolean_sent_as_text_fails_the_type_check_instead_of_approving():
    with pytest.raises(DmnError, match="not a boolean"):
        run("creditOffer", applicant(hasRecentDefault="false"))


# ---- review flags: COLLECT, a list in no promised order --------------------------------------------------------


def flags(**overrides):
    return sorted(run("reviewFlags", applicant(**overrides)).output)


def test_review_flags_are_collected():
    assert flags() == []
    assert flags(employmentStatus="SELF_EMPLOYED") == ["INCOME_PROOF"]
    assert flags(employmentStatus="UNEMPLOYED") == ["INCOME_SOURCE_CHECK"]
    assert flags(employmentStatus="STUDENT") == ["INCOME_SOURCE_CHECK"]
    assert flags(employmentStatus="RETIRED") == []
    assert flags(employmentStatus="FREELANCE") == ["UNKNOWN_EMPLOYMENT"]
    assert flags(employmentStatus=None) == ["UNKNOWN_EMPLOYMENT"]
    assert flags(requestedAmount=30001) == ["LARGE_REQUEST"]          # more than half of 60000
    assert flags(requestedAmount=30000) == []                          # exactly half is not more
    assert flags(requestedAmount=50001, annualIncome=500000) == ["HIGH_AMOUNT"]
    assert flags(employmentStatus="SELF_EMPLOYED", annualIncome=80000, requestedAmount=60000) == ["HIGH_AMOUNT", "INCOME_PROOF", "LARGE_REQUEST"]


def test_no_income_gives_no_ratio_flag_because_null_is_not_greater_than_anything():
    assert flags(annualIncome=0, requestedAmount=100) == []


# ---- the offer: advanced FEEL in a literal expression -------------------------------------------------------------


def test_the_offer_for_an_approved_case():
    assert offer() == {"decision": "APPROVE", "reason": "WITHIN_POLICY", "amount": 18000, "needsReview": False, "reviewFlags": []}


@pytest.mark.parametrize("overrides, amount", [
    (dict(creditScore=790, annualIncome=80000, requestedAmount=30000), 30000),    # band A: half of income is the limit
    (dict(creditScore=790, annualIncome=80000, requestedAmount=45000), 40000),
    (dict(creditScore=720, annualIncome=80000, requestedAmount=45000), 24000),    # band B: 30 percent of income
    (dict(creditScore=720, annualIncome=500000, requestedAmount=400000), 100000), # the hard cap
    (dict(requestedAmount=12345.67), 12300),                                      # rounded down to whole hundreds
    (dict(requestedAmount=99), 0),                                                # less than one hundred rounds to zero
])
def test_the_approved_amount_is_the_smallest_of_three_limits_rounded_down(overrides, amount):
    result = offer(**overrides)
    assert result["decision"] == "APPROVE" and result["amount"] == amount


def test_needs_review_is_true_for_a_refer_and_for_flags_but_not_for_a_clean_approval_or_a_rejection():
    assert offer()["needsReview"] is False
    assert offer(age=17)["needsReview"] is False                       # rejected
    assert offer(creditScore=650)["needsReview"] is True                # referred
    assert offer(employmentStatus="SELF_EMPLOYED")["needsReview"] is True  # approved with a flag
    assert offer(employmentStatus="SELF_EMPLOYED")["reviewFlags"] == ["INCOME_PROOF"]


def test_a_rejection_or_a_referral_carries_no_amount():
    for overrides in (dict(age=17), dict(hasRecentDefault=True), dict(creditScore=650), dict(creditScore=900)):
        assert offer(**overrides)["amount"] == 0


def test_the_offer_always_has_the_same_five_keys():
    for variables, *_ in RULE_CASES:
        assert set(run("creditOffer", variables).output) == {"decision", "reason", "amount", "needsReview", "reviewFlags"}


def test_random_applications_keep_the_invariants():
    rng = random.Random(25)
    for _ in range(3000):
        variables = {
            "creditScore": rng.choice([None, 0, 299, 300, 619, 620, 680, 750, 850, 900, rng.randint(250, 900)]),
            "annualIncome": rng.choice([None, 0, -1, 1000, 25000, 60000, 200000, rng.randint(1, 400000)]),
            "monthlyDebtPayments": rng.choice([None, 0, 100, 1500, rng.randint(0, 9000)]),
            "age": rng.choice([None, 0, 17, 18, 30, 90]),
            "hasRecentDefault": rng.choice([None, True, False]),
            "requestedAmount": rng.choice([None, -5, 0, 99, 5000, 30000, 60000, rng.randint(1, 200000)]),
            "employmentStatus": rng.choice([None, "EMPLOYED", "SELF_EMPLOYED", "UNEMPLOYED", "STUDENT", "RETIRED", "x"]),
        }
        result = run("creditOffer", variables).output
        assert result["decision"] in ("APPROVE", "REJECT", "REFER")
        if result["decision"] != "APPROVE":
            assert result["amount"] == 0
            continue
        income, requested = variables["annualIncome"], variables["requestedAmount"]
        assert variables["age"] >= 18 and variables["hasRecentDefault"] is False and income > 0 and requested > 0
        assert variables["creditScore"] >= 620 and variables["monthlyDebtPayments"] * 12 / income <= 0.36
        assert result["amount"] % 100 == 0 and 0 <= result["amount"] <= min(requested, income * 0.5, 100000)


# ---- the sample applications --------------------------------------------------------------------------------------


SAMPLE_DOC = json.loads(SAMPLES.read_text(encoding="utf-8"))
SAMPLE_NAMES = [a["name"] for a in SAMPLE_DOC["applications"]]


@pytest.mark.parametrize("name", SAMPLE_NAMES)
def test_each_sample_application_gives_the_answer_written_next_to_it(name):
    case = next(a for a in SAMPLE_DOC["applications"] if a["name"] == name)
    assert run("creditOffer", case["variables"]).output == case["expected"]


def test_the_samples_cover_every_decision_and_reason_of_the_table_except_the_odd_ones():
    reasons = {a["expected"]["reason"] for a in SAMPLE_DOC["applications"]}
    assert reasons == {"WITHIN_POLICY", "UNDER_AGE", "NO_INCOME", "RECENT_DEFAULT", "RISK_BAND_D", "INVALID_SCORE",
                       "DEBT_TOO_HIGH", "DEBT_NEAR_LIMIT", "RISK_BAND_C"}
    assert len(set(SAMPLE_NAMES)) == len(SAMPLE_NAMES)


def test_the_command_line_stand_in_prints_the_output_and_the_matched_rules(capsys):
    assert dmn_main([str(DMN), "creditOffer", "--vars-file", f"{SAMPLES}:band-c"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["output"]["reason"] == "RISK_BAND_C"
    assert [d["decisionId"] for d in printed["evaluatedDecisions"]] == ["riskBand", "debtToIncome", "eligibility", "reviewFlags", "creditOffer"]
    assert dmn_main([str(DMN), "riskBand", "--vars", '{"creditScore": 700}']) == 0
    assert json.loads(capsys.readouterr().out)["output"] == "B"


def test_the_command_line_stand_in_reports_errors_without_a_traceback(capsys):
    assert dmn_main([str(DMN), "nope"]) == 1
    assert dmn_main([str(DMN), "riskBand", "--vars-file", f"{SAMPLES}:ghost"]) == 1
    assert dmn_main(["missing.dmn", "riskBand"]) == 1
    assert "error:" in capsys.readouterr().err


# ---- the process that calls the decision --------------------------------------------------------------------------


BPMN_SOURCE = BPMN.read_text(encoding="utf-8")


def conditions():
    import xml.etree.ElementTree as ET
    ns = {"b": "http://www.omg.org/spec/BPMN/20100524/MODEL", "z": "http://camunda.org/schema/zeebe/1.0"}
    root = ET.fromstring(BPMN_SOURCE)
    flows = {f.get("id"): f for f in root.iter("{http://www.omg.org/spec/BPMN/20100524/MODEL}sequenceFlow")}
    gateway = next(root.iter("{http://www.omg.org/spec/BPMN/20100524/MODEL}exclusiveGateway"))
    return root, ns, flows, gateway


def walk(offer_value):
    """Pick the outgoing flow of the gateway the way the 8.10 exclusive gateway page says: the first condition that is
    true, in order, otherwise the default flow. Returns the target task id."""
    root, ns, flows, gateway = conditions()
    for flow in flows.values():
        if flow.get("sourceRef") != gateway.get("id") or flow.get("id") == gateway.get("default"):
            continue
        condition = flow.find("b:conditionExpression", ns).text
        if evaluate(condition, {"offer": offer_value}) is True:
            return flow.get("targetRef")
    return flows[gateway.get("default")].get("targetRef")


def test_the_process_passes_the_bpmn_validator_and_calls_the_decision_by_id():
    assert validate_bpmn(BPMN_SOURCE) == []
    root, ns, *_ = conditions()
    called = root.find(".//z:calledDecision", ns)
    assert called.get("decisionId") in decision_ids(DMN_SOURCE) and called.get("decisionId") == "creditOffer"
    assert called.get("resultVariable") == "offer" and called.get("bindingType") == "deployment"


def test_the_gateway_reads_only_keys_the_offer_has():
    root, ns, flows, gateway = conditions()
    keys = set(offer())
    import re
    for flow in flows.values():
        condition = flow.find("b:conditionExpression", ns)
        if condition is not None:
            used = set(re.findall(r"offer\.(\w+)", condition.text))
            assert used and used <= keys, (flow.get("id"), used - keys)


def test_the_default_flow_goes_to_a_person_not_to_an_offer():
    root, ns, flows, gateway = conditions()
    assert flows[gateway.get("default")].get("targetRef") == "Task_ReviewApplication"


@pytest.mark.parametrize("name", SAMPLE_NAMES)
def test_every_sample_application_is_routed_as_the_notes_say(name):
    case = next(a for a in SAMPLE_DOC["applications"] if a["name"] == name)
    result = run("creditOffer", case["variables"]).output
    target = walk(result)
    if result["decision"] == "REJECT":
        assert target == "Task_SendRejection"
    elif result["decision"] == "APPROVE" and not result["needsReview"]:
        assert target == "Task_SendOffer"
    else:
        assert target == "Task_ReviewApplication"


@pytest.mark.parametrize("broken_offer", [None, {}, {"decision": "APPROVE"}, {"decision": "MAYBE", "needsReview": False},
                                          {"decision": "APPROVE", "needsReview": None}])
def test_an_offer_that_is_missing_or_odd_goes_to_a_person(broken_offer):
    assert walk(broken_offer) == "Task_ReviewApplication"


# ---- the evaluate-decision script ------------------------------------------------------------------------------------


class FakeClient:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []
        self.base_url = "http://fake/v2"

    def call(self, method, path, payload=None, **kw):
        self.calls.append((method, path, payload))
        if self.error:
            raise self.error
        return self.answer


ANSWER = {"decisionDefinitionId": "creditOffer", "decisionDefinitionVersion": 3, "output": '{"decision":"APPROVE"}',
          "evaluatedDecisions": [{"decisionDefinitionId": "riskBand", "matchedRules": [{"ruleId": "riskBand_rule2", "ruleIndex": 2}]},
                                 {"decisionDefinitionId": "reviewFlags", "matchedRules": []}],
          "failedDecisionDefinitionId": None, "failureMessage": None}


def test_the_request_body_is_the_one_the_page_describes():
    body = ed.request_body("creditOffer", {"age": 30})
    assert body == {"decisionDefinitionId": "creditOffer", "variables": {"age": 30}}
    assert ed.PATH == "/decision-definitions/evaluation"


@pytest.mark.parametrize("bad", ["credit-offer", "credit offer", "", "1abc", "a.b"])
def test_a_decision_id_with_a_dash_or_space_is_refused_before_anything_is_sent(bad):
    with pytest.raises(OpsError, match="letters, digits and _"):
        ed.decision_id(bad)


def test_the_application_loader_reads_a_named_case_and_refuses_the_rest(tmp_path):
    assert ed.application_variables(f"{SAMPLES}:band-c")["creditScore"] == 650
    for spec in (f"{SAMPLES}:ghost", f"{SAMPLES}", "nofile.json:x", f"{tmp_path}:x"):
        with pytest.raises(OpsError):
            ed.application_variables(spec)
    duplicate = tmp_path / "dup.json"
    duplicate.write_text(json.dumps({"applications": [{"name": "a", "variables": {}}, {"name": "a", "variables": {}}]}))
    with pytest.raises(OpsError, match="no single application"):
        ed.application_variables(f"{duplicate}:a")


def test_summary_reads_the_output_string_and_the_matched_rules():
    summary = ed.summary(ANSWER)
    assert summary["output"] == {"decision": "APPROVE"}
    assert summary["evaluatedDecisions"] == [{"decisionDefinitionId": "riskBand", "matchedRules": ["riskBand_rule2"]},
                                             {"decisionDefinitionId": "reviewFlags", "matchedRules": []}]
    assert ed.summary({"output": "not json"})["output"] == "not json"


def test_dry_run_prints_the_request_and_sends_nothing(capsys):
    client = FakeClient()
    assert ed.main(["creditOffer", "--application", f"{SAMPLES}:solid-employee", "--dry-run"], env={}, client=client) == 0
    out = capsys.readouterr().out
    assert "dry run, nothing sent" in out and "/decision-definitions/evaluation" in out and '"creditScore": 720' in out
    assert client.calls == []


def test_a_real_call_posts_once_and_prints_the_summary(capsys):
    client = FakeClient(ANSWER)
    assert ed.main(["creditOffer", "--variables", '{"age": 30}'], env={}, client=client) == 0
    assert client.calls == [("POST", "/decision-definitions/evaluation", {"decisionDefinitionId": "creditOffer", "variables": {"age": 30}})]
    assert json.loads(capsys.readouterr().out)["output"] == {"decision": "APPROVE"}


def test_a_failure_message_in_the_answer_is_exit_code_3(capsys):
    failed = {**ANSWER, "failedDecisionDefinitionId": "eligibility", "failureMessage": "no variable found"}
    assert ed.main(["creditOffer"], env={}, client=FakeClient(failed)) == ed.EXIT_FAILED
    assert "eligibility" in capsys.readouterr().err


def test_an_error_from_the_client_is_exit_code_1_without_a_traceback(capsys):
    assert ed.main(["creditOffer"], env={}, client=FakeClient(error=OpsError("HTTP 404 Not Found"))) == 1
    assert "error: HTTP 404" in capsys.readouterr().err


def test_variables_and_application_cannot_be_combined():
    with pytest.raises(SystemExit):
        ed.build_parser().parse_args(["creditOffer", "--variables", "{}", "--application", "x:y"])


def test_the_real_client_sends_the_request_to_a_loopback_server():
    received = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received["path"] = self.path
            received["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received["auth"] = self.headers.get("Authorization")
            body = json.dumps(ANSWER).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        env = {"CAMUNDA_REST_URL": f"http://127.0.0.1:{server.server_port}/v2", "CAMUNDA_ACCESS_TOKEN": "t0ken"}
        assert ed.main(["creditOffer", "--application", f"{SAMPLES}:band-c"], env=env) == 0
    finally:
        server.shutdown()
    assert received["path"] == "/v2/decision-definitions/evaluation"
    assert received["body"]["decisionDefinitionId"] == "creditOffer" and received["body"]["variables"]["creditScore"] == 650
    assert received["auth"] == "Bearer t0ken"


def test_the_script_holds_no_secret():
    import re
    source = (TOOLS / "evaluate_decision.py").read_text(encoding="utf-8")
    assert "from camunda_ops import" in source
    assert not re.search(r"(?i)(password|token|secret)\s*=\s*[\"'][^\"']+[\"']", source)


def test_pairs_of_unary_entries_in_the_table_never_use_a_dash_in_an_output():
    """A dash in an output entry would be the FEEL expression 'minus nothing', not 'any'. Only input entries may be '-'."""
    for decision in MODEL.values():
        for rule in decision.rules:
            assert all(entry.strip() != "-" for entry in rule.output_entries), rule.id
    assert list(itertools.chain.from_iterable(r.output_entries for d in MODEL.values() for r in d.rules))
