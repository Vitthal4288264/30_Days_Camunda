#!/usr/bin/env python3
"""Day 28: structural checks on the monitoring files in monitoring/ and on the runbook that the alert rules point to.

    python tools/validate_monitoring.py                      # checks monitoring/ against docs/day28_operations_runbook.md
    python tools/validate_monitoring.py --require-promql     # also fail when promql-parser is not installed (CI does)

What it checks, and what it cannot:

* Prometheus: the scrape job of the 8.10 metrics page (job `camunda`, path `/actuator/prometheus`) and the rule file.
* Alert rules: names, severity, a `for` duration, a summary and a description, and a runbook link whose anchor is a
  heading of the runbook. Every `## Camunda...` heading of the runbook must belong to an alert.
* Dashboard: valid JSON, unique panel ids, no overlapping panels, a datasource variable, every panel described.
* PromQL: every expression parses (needs the `promql-parser` package), every metric is one the 8.10 metrics page names,
  every label is one the page names for that metric, and every `action` value is one the page lists for it.

It does NOT run a query: nothing here talks to Prometheus, Grafana or Camunda. A metric that the page names and a
cluster does not expose is still undetected. That is the first thing to check on a real cluster.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

try:  # optional: without it the expressions are not parsed, and the tool says so
    import promql_parser
except ImportError:  # pragma: no cover - exercised only where the package is missing
    promql_parser = None

RUNBOOK_NAME = "day28_operations_runbook.md"
RUNBOOK_URL = "https://github.com/Vitthal4288264/30_Days_Camunda/blob/main/docs/" + RUNBOOK_NAME
SEVERITIES = ("critical", "warning")
PANEL_TYPES = ("stat", "timeseries")
GRID_WIDTH = 24
DURATION = re.compile(r"^\d+[smh]$")
# Grafana variables are not PromQL: give them a value that parses before the expression goes to the parser.
GRAFANA_VARIABLES = {"$__rate_interval": "5m", "$__interval": "1m", "$__range": "6h"}


@dataclass(frozen=True)
class Metric:
    """What the 8.10 metrics page says about one metric. `actions` is None when it lists no values for `action`."""

    labels: frozenset[str]
    actions: frozenset[str] | None = None


def _m(labels: str, actions: str | None = None) -> Metric:
    return Metric(frozenset(labels.split()), frozenset(actions.split()) if actions else None)


# Names and labels as written on https://docs.camunda.io/docs/self-managed/operational-guides/monitoring/metrics/
# (docs version 8.10, read on 2026-12-25). `partition` is named by the baseline section for the counters; for the other
# metrics it is my assumption and costs nothing, because it only widens what is accepted.
# The page spells one job action "timed out" with a space. I do not know the exact label value, so it is left out on
# purpose: a rule that uses it fails here until someone has looked at a real /actuator/prometheus.
KNOWN: dict[str, Metric] = {
    "zeebe_job_events_total": _m("action type partition physicalTenant", "created activated pushed completed failed canceled"),
    "zeebe_element_instance_events_total": _m("action type partition physicalTenant", "activated completed terminated"),
    "zeebe_incident_events_total": _m("action partition physicalTenant", "created resolved"),
    "zeebe_pending_incidents_total": _m("partition physicalTenant"),
    "zeebe_stream_processor_records_total": _m("action partition physicalTenant", "processed skipped written"),
    "zeebe_exporter_events_total": _m("action partition physicalTenant", "exported skipped"),
    "zeebe_dropped_request_count_total": _m("partition physicalTenant"),
    "zeebe_backpressure_requests_limit": _m("partition physicalTenant"),
    # The performance table names the _bucket series without a unit; the page's own example and its naming rule for
    # timers give _seconds. Both spellings are accepted and the dashboard matches both.
    "zeebe_stream_processor_latency_bucket": _m("le partition physicalTenant"),
    "zeebe_stream_processor_latency_seconds_bucket": _m("le partition physicalTenant"),
    "zeebe_health": _m("partition physicalTenant"),
    "camunda_physical_tenant_secondary_storage_ready": _m("physicalTenant"),
    # Prometheus's own series for every scrape target.
    "up": _m("job instance"),
}

_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_SELECTOR = re.compile(r"(?P<name>[A-Za-z_:][A-Za-z0-9_:]*)?\s*\{(?P<body>[^{}]*)\}")
_MATCHER = re.compile(r'\s*(?P<label>[A-Za-z_][A-Za-z0-9_]*)\s*(?P<op>=~|!~|!=|=)\s*"(?P<value>(?:[^"\\]|\\.)*)"\s*')
_IDENT = re.compile(r"[A-Za-z_:][A-Za-z0-9_:]*")


def parse_matchers(body: str) -> list[tuple[str, str, str]] | None:
    """The `label op "value"` list of a selector body, or None when it does not read as one."""
    found, rest = [], body.strip()
    while rest:
        m = _MATCHER.match(rest)
        if not m:
            return None
        found.append((m["label"], m["op"], m["value"]))
        rest = rest[m.end():].lstrip()
        if rest.startswith(","):
            rest = rest[1:].lstrip()
        elif rest:
            return None
    return found


def metric_names(expr: str) -> set[str]:
    """Every metric name an expression uses: the ones before a `{`, bare ones, and the ones a `__name__` regex picks."""
    names: set[str] = set()
    for m in _SELECTOR.finditer(expr):
        if m["name"]:
            names.add(m["name"])
        for label, op, value in parse_matchers(m["body"]) or []:
            if label != "__name__":
                continue
            if op == "=~":
                # Only the metrics this tool knows can match; a regex that matches none of them is reported by the
                # caller as the empty name below.
                matched = {n for n in KNOWN if re.fullmatch(value, n)}
                names.update(matched or {value})
            elif op == "=":
                names.add(value)
    # Bare names (no braces) are found by their prefix; `up` is the one name without it. A name followed by a bracket
    # is a function (`rate(`), not a metric.
    bare = _SELECTOR.sub(" ", _STRING.sub('""', expr))
    for m in _IDENT.finditer(bare):
        word, after = m.group(), bare[m.end():].lstrip()[:1]
        if (word.startswith(("zeebe_", "camunda_")) or word == "up") and after != "(":
            names.add(word)
    return names


def check_expression(expr: str, where: str, require_parser: bool = False) -> list[str]:
    problems: list[str] = []
    text = expr
    for variable, value in GRAFANA_VARIABLES.items():
        text = text.replace(variable, value)
    if promql_parser is not None:
        try:
            promql_parser.parse(text)
        except Exception as error:  # the package raises ValueError; keep the message
            problems.append(f"{where}: the expression does not parse: {error}")
    elif require_parser:
        problems.append(f"{where}: promql-parser is not installed, so the expression was not parsed")
    for name in sorted(metric_names(text)):
        if name not in KNOWN:
            problems.append(f"{where}: '{name}' is not a metric the 8.10 metrics page names")
    for m in _SELECTOR.finditer(text):
        name = m["name"]
        matchers = parse_matchers(m["body"])
        if matchers is None:
            problems.append(f"{where}: cannot read the selector {{{m['body']}}}")
            continue
        metric = KNOWN.get(name) if name else None
        if name and name not in KNOWN:
            continue  # reported above
        for label, op, value in matchers:
            if label == "__name__":
                continue
            if metric and label not in metric.labels:
                problems.append(f"{where}: '{name}' has no label '{label}' on the metrics page")
            if label == "action" and metric and metric.actions is not None and "$" not in value:
                values = value.split("|") if op in ("=~", "!~") else [value]
                for v in values:
                    if v not in metric.actions:
                        problems.append(f"{where}: action '{v}' is not one the page lists for '{name}'")
    return problems


def slug(heading: str) -> str:
    """The anchor GitHub makes for a heading: lower case, punctuation dropped, spaces to hyphens."""
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


def runbook_headings(text: str) -> list[str]:
    return [line[3:].strip() for line in text.splitlines() if line.startswith("## ")]


def check_prometheus(path: Path, rules_file: str) -> list[str]:
    problems: list[str] = []
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as error:
        return [f"{path}: cannot read it: {error}"]
    if rules_file not in (config.get("rule_files") or []):
        problems.append(f"{path}: rule_files must list '{rules_file}'")
    jobs = {job.get("job_name"): job for job in config.get("scrape_configs") or []}
    job = jobs.get("camunda")
    if not job:
        return problems + [f"{path}: no scrape job named 'camunda'"]
    if job.get("metrics_path") != "/actuator/prometheus":
        problems.append(f"{path}: the camunda job must scrape /actuator/prometheus")
    targets = [t for block in job.get("static_configs") or [] for t in block.get("targets") or []]
    if not targets or any(not t.endswith(":9600") for t in targets):
        problems.append(f"{path}: the camunda job must scrape the management port 9600")
    if job.get("scheme", "http") not in ("http", "https"):
        problems.append(f"{path}: scheme must be http or https")
    return problems


def check_alerts(path: Path, runbook: str, require_parser: bool = False) -> tuple[list[str], list[str]]:
    """The problems found, and the alert names."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as error:
        return [f"{path}: cannot read it: {error}"], []
    anchors = {slug(h) for h in runbook_headings(runbook)}
    problems, names = [], []
    for group in data.get("groups") or []:
        for rule in group.get("rules") or []:
            name = rule.get("alert")
            if not name:
                problems.append(f"{path}: group '{group.get('name')}' holds a rule without an alert name")
                continue
            where = f"{path.name}: {name}"
            if name in names:
                problems.append(f"{where}: the name is used twice")
            names.append(name)
            if not re.fullmatch(r"Camunda[A-Za-z]+", name):
                problems.append(f"{where}: alert names are 'Camunda' and letters only (the runbook anchor is the name)")
            if (rule.get("labels") or {}).get("severity") not in SEVERITIES:
                problems.append(f"{where}: labels.severity must be one of {SEVERITIES}")
            if not DURATION.match(str(rule.get("for", ""))):
                problems.append(f"{where}: 'for' must be a duration such as 10m")
            notes = rule.get("annotations") or {}
            for key in ("summary", "description", "runbook"):
                if not str(notes.get(key, "")).strip():
                    problems.append(f"{where}: annotations.{key} is missing")
            link = str(notes.get("runbook", ""))
            if link and link != f"{RUNBOOK_URL}#{name.lower()}":
                problems.append(f"{where}: the runbook link must be {RUNBOOK_URL}#{name.lower()}")
            if name.lower() not in anchors:
                problems.append(f"{where}: the runbook has no '## {name}' heading")
            problems += check_expression(str(rule.get("expr", "")), where, require_parser)
    if not names:
        problems.append(f"{path}: no alert rules")
    for heading in runbook_headings(runbook):
        if heading.startswith("Camunda") and heading not in names:
            problems.append(f"runbook: '## {heading}' has no alert rule")
    return problems, names


def _overlap(a: dict, b: dict) -> bool:
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


def check_dashboard(path: Path, require_parser: bool = False) -> tuple[list[str], int]:
    """The problems found, and the number of PromQL expressions that were looked at."""
    try:
        board = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [f"{path.name}: cannot read it as JSON: {error}"], 0
    problems: list[str] = []
    for key in ("uid", "title", "schemaVersion", "panels", "templating"):
        if key not in board:
            problems.append(f"{path.name}: missing '{key}'")
    variables = {v.get("name"): v for v in (board.get("templating") or {}).get("list", [])}
    source = variables.get("datasource")
    if not source or source.get("type") != "datasource" or source.get("query") != "prometheus":
        problems.append(f"{path.name}: needs a datasource variable named 'datasource' that lists Prometheus data sources")
    expressions = 0
    for name, variable in variables.items():
        if variable.get("type") != "query":
            continue
        found = re.fullmatch(r"label_values\(([A-Za-z_:][A-Za-z0-9_:]*),\s*([A-Za-z_]+)\)", str(variable.get("query", "")))
        if not found or found[1] not in KNOWN or found[2] not in KNOWN[found[1]].labels:
            problems.append(f"{path.name}: variable '{name}' must be label_values(<known metric>, <label of it>)")
    ids: list[int] = []
    boxes: list[tuple[str, dict]] = []
    for panel in board.get("panels") or []:
        title = str(panel.get("title", "")).strip()
        where = f"{path.name}: panel '{title or panel.get('id')}'"
        if not title:
            problems.append(f"{where}: no title")
        if panel.get("id") in ids:
            problems.append(f"{where}: id {panel.get('id')} is used twice")
        ids.append(panel.get("id"))
        if panel.get("type") not in PANEL_TYPES:
            problems.append(f"{where}: type must be one of {PANEL_TYPES}")
        if not str(panel.get("description", "")).strip():
            problems.append(f"{where}: no description (say what it shows and what a bad value means)")
        grid = panel.get("gridPos") or {}
        if not all(isinstance(grid.get(k), int) for k in ("x", "y", "w", "h")) or grid["w"] < 1 or grid["h"] < 1 or grid["x"] < 0 or grid["x"] + grid["w"] > GRID_WIDTH:
            problems.append(f"{where}: gridPos must fit the {GRID_WIDTH} column grid")
        else:
            boxes.append((title, grid))
        if (panel.get("datasource") or {}).get("uid") != "${datasource}":
            problems.append(f"{where}: the panel datasource must be the ${{datasource}} variable")
        refs: list[str] = []
        targets = panel.get("targets") or []
        if not targets:
            problems.append(f"{where}: no query")
        for target in targets:
            if target.get("refId") in refs:
                problems.append(f"{where}: refId {target.get('refId')} is used twice")
            refs.append(target.get("refId"))
            if (target.get("datasource") or {}).get("uid") != "${datasource}":
                problems.append(f"{where}: query {target.get('refId')} must use the ${{datasource}} variable")
            expressions += 1
            problems += check_expression(str(target.get("expr", "")), f"{where}, query {target.get('refId')}", require_parser)
    for i, (a_title, a) in enumerate(boxes):
        for b_title, b in boxes[i + 1:]:
            if _overlap(a, b):
                problems.append(f"{path.name}: panels '{a_title}' and '{b_title}' overlap")
    return problems, expressions


def find_runbook(base: Path, explicit: Path | None) -> Path:
    if explicit:
        return explicit
    for candidate in (base / "docs" / RUNBOOK_NAME, base / RUNBOOK_NAME):
        if candidate.exists():
            return candidate
    return base / "docs" / RUNBOOK_NAME


def validate(monitoring: Path, runbook_path: Path, require_parser: bool = False) -> tuple[list[str], dict[str, int]]:
    problems: list[str] = []
    try:
        runbook = runbook_path.read_text(encoding="utf-8")
    except OSError as error:
        return [f"{runbook_path}: cannot read the runbook: {error}"], {}
    problems += check_prometheus(monitoring / "prometheus" / "prometheus.yml", "alerts.yml")
    alert_problems, alerts = check_alerts(monitoring / "prometheus" / "alerts.yml", runbook, require_parser)
    problems += alert_problems
    board_problems, dashboard_expressions = check_dashboard(
        monitoring / "grafana" / "dashboards" / "camunda-order-operations.json", require_parser)
    problems += board_problems
    return problems, {"alerts": len(alerts), "dashboard expressions": dashboard_expressions}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--monitoring", type=Path, default=Path("monitoring"), help="the monitoring folder")
    parser.add_argument("--runbook", type=Path, help=f"the runbook (default: docs/{RUNBOOK_NAME}, then ./{RUNBOOK_NAME})")
    parser.add_argument("--require-promql", action="store_true", help="fail when promql-parser is not installed")
    args = parser.parse_args(argv)
    runbook = find_runbook(args.monitoring.resolve().parent, args.runbook)
    problems, counts = validate(args.monitoring, runbook, args.require_promql)
    if promql_parser is None and not args.require_promql:
        print("warning: promql-parser is not installed, so no expression was parsed (pip install promql-parser)")
    for problem in problems:
        print(f"error: {problem}")
    if problems:
        print(f"{len(problems)} problem(s)")
        return 1
    print("ok: " + ", ".join(f"{n} {what}" for what, n in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
