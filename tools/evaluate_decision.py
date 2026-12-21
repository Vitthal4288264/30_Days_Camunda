"""Evaluate a deployed DMN decision through the Orchestration Cluster REST API, without a process instance.

Standard library only. Every call except --dry-run needs a running cluster with the decision deployed.

    python tools/camunda_ops.py deploy bpmn/day25_credit_eligibility.dmn bpmn/day25_credit_check.bpmn
    python tools/evaluate_decision.py creditOffer --application tools/credit_applications.json:solid-employee
    python tools/evaluate_decision.py riskBand --variables '{"creditScore": 700}'
    python tools/evaluate_decision.py creditOffer --application tools/credit_applications.json:band-c --dry-run

--application FILE:NAME takes the variables of one named application from a file like tools/credit_applications.json
(its 'expected' answer is ignored: it is what the offline stand-in gives, not what a cluster says). --variables takes
a JSON object, or @path to read one from a file. --dry-run shows the request and sends nothing.

The request is POST /decision-definitions/evaluation with a decisionDefinitionId (the latest deployed version is
used) and the variables, as the 8.10 "Evaluate decision" page describes it. The answer lists the output, and for every
decision that was evaluated its matched rules, which is what to compare with tools/dmn_subset.py. Exit code 3 means the
answer carried a failure message (my reading: the page lists failedDecisionDefinitionId and failureMessage as fields of
a successful answer, and does not say when they are set).

Settings come from the environment, the same ones as tools/camunda_ops.py (see .env.example).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

from camunda_ops import Client, OpsError, json_object, settings

PATH = "/decision-definitions/evaluation"
DECISION_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")  # the docs: letters, digits and _ only (no dashes, no spaces)
EXIT_FAILED = 3


def decision_id(text: str) -> str:
    if not DECISION_ID.fullmatch(text or ""):
        raise OpsError(f"the decision id '{text}' may only have letters, digits and _ (the docs: no dashes or whitespace)")
    return text


def application_variables(spec: str) -> dict:
    """The variables of one application: 'FILE:NAME' from a file with an 'applications' list."""
    name, _, case = spec.rpartition(":")
    if not name or not case:
        raise OpsError("--application takes FILE:NAME, for example tools/credit_applications.json:solid-employee")
    try:
        document = json.loads(Path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise OpsError(f"cannot read {name}: {err}") from None
    found = [a for a in document.get("applications", []) if isinstance(a, dict) and a.get("name") == case]
    if len(found) != 1 or not isinstance(found[0].get("variables"), dict):
        raise OpsError(f"{name} has no single application named '{case}' with a variables object")
    return found[0]["variables"]


def request_body(decision: str, variables: dict) -> dict:
    return {"decisionDefinitionId": decision_id(decision), "variables": variables}


def summary(answer: dict) -> dict:
    """What matters in the answer: the output and the matched rules of every evaluated decision."""
    output = answer.get("output")
    try:
        output = json.loads(output) if isinstance(output, str) else output  # the page: a JSON document, as a string
    except ValueError:
        pass
    return {
        "decisionDefinitionId": answer.get("decisionDefinitionId"),
        "decisionDefinitionVersion": answer.get("decisionDefinitionVersion"),
        "output": output,
        "evaluatedDecisions": [
            {"decisionDefinitionId": d.get("decisionDefinitionId"),
             "matchedRules": [m.get("ruleId") for m in d.get("matchedRules") or []]}
            for d in answer.get("evaluatedDecisions") or []
        ],
        "failedDecisionDefinitionId": answer.get("failedDecisionDefinitionId"),
        "failureMessage": answer.get("failureMessage"),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="evaluate_decision.py", description=__doc__.splitlines()[0])
    parser.add_argument("decision", help="the decision id, for example creditOffer")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--variables", help="a JSON object, or @path")
    source.add_argument("--application", help="FILE:NAME, one named application from a JSON file")
    parser.add_argument("--dry-run", action="store_true", help="show the request, send nothing, no cluster needed")
    return parser


def run(args: argparse.Namespace, client: Client | None, base: str) -> int:
    variables = application_variables(args.application) if args.application else json_object(args.variables or "{}")
    body = request_body(args.decision, variables)
    if args.dry_run:
        print(f"dry run, nothing sent. Would POST {base}{PATH} with:")
        print(json.dumps(body, indent=2))
        return 0
    assert client is not None
    answer = client.call("POST", PATH, body)
    result = summary(answer or {})
    print(json.dumps(result, indent=2))
    if result["failureMessage"]:
        print(f"the evaluation failed in '{result['failedDecisionDefinitionId']}': {result['failureMessage']}", file=sys.stderr)
        return EXIT_FAILED
    return 0


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None, client: Client | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        base, headers = settings(os.environ if env is None else env)
        return run(args, client or Client(base, headers), base)
    except OpsError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
