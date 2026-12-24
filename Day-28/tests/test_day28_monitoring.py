"""Day 28: the monitoring files (Prometheus config, alert rules, Grafana dashboard, compose file), the runbook they point
to, and the checker that holds them together.

Nothing here talks to Prometheus, Grafana, Docker or Camunda. The PromQL is parsed (when `promql-parser` is installed)
and compared with the metric names, labels and `action` values of the 8.10 metrics page; it is never evaluated.

This file is copied unchanged into Day-28/tests. It finds its files relative to its own folder: in the repo root the
monitoring folder, the runbook (docs/) and the models (bpmn/) are where they are; in Day-28 they sit beside the tests.
"""

import copy
import json
import re
import shutil
from pathlib import Path

import pytest
import yaml

import validate_monitoring as vm

HERE = Path(__file__).resolve().parent.parent
MONITORING = HERE / "monitoring"
RUNBOOK = next(p for p in (HERE / "docs" / vm.RUNBOOK_NAME, HERE / vm.RUNBOOK_NAME) if p.exists())
ALERTS = MONITORING / "prometheus" / "alerts.yml"
PROMETHEUS = MONITORING / "prometheus" / "prometheus.yml"
DASHBOARD = MONITORING / "grafana" / "dashboards" / "camunda-order-operations.json"
COMPOSE = MONITORING / "compose.yaml"
MODELS = [p for d in (HERE / "bpmn", HERE) for p in sorted(d.glob("*.bpmn"))]
ORDER_JOB_TYPES = ("validate-customer", "reserve-inventory", "process-payment")
parser_installed = vm.promql_parser is not None


def _alerts() -> dict[str, dict]:
    data = yaml.safe_load(ALERTS.read_text(encoding="utf-8"))
    return {r["alert"]: r for g in data["groups"] for r in g["rules"]}


def _board() -> dict:
    return json.loads(DASHBOARD.read_text(encoding="utf-8"))


def _expressions() -> list[str]:
    return [r["expr"] for r in _alerts().values()] + [t["expr"] for p in _board()["panels"] for t in p["targets"]]


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# --- the shipped files pass the checker -----------------------------------------------------------------------------


def test_the_shipped_monitoring_files_pass_the_checker():
    problems, counts = vm.validate(MONITORING, RUNBOOK)
    assert problems == []
    assert counts["alerts"] == 8 and counts["dashboard expressions"] == 21


def test_the_command_line_says_ok_and_exits_zero(capsys):
    assert vm.main(["--monitoring", str(MONITORING), "--runbook", str(RUNBOOK)]) == 0
    assert capsys.readouterr().out.count("ok: 8 alerts, 21 dashboard expressions") == 1


def test_the_command_line_fails_on_a_missing_runbook(capsys):
    assert vm.main(["--monitoring", str(MONITORING), "--runbook", str(MONITORING / "missing.md")]) == 1
    assert "cannot read the runbook" in capsys.readouterr().out


@pytest.mark.skipif(not parser_installed, reason="promql-parser is not installed")
def test_every_expression_parses_with_a_real_promql_parser():
    expressions = _expressions()
    assert len(expressions) == 8 + 21
    for expr in expressions:
        text = expr
        for variable, value in vm.GRAFANA_VARIABLES.items():
            text = text.replace(variable, value)
        vm.promql_parser.parse(text)


# --- the checker has teeth: each mutation of a good file is reported ------------------------------------------------


@pytest.fixture()
def tree(tmp_path):
    """A writable copy of the monitoring folder and the runbook, laid out like the repo root."""
    shutil.copytree(MONITORING, tmp_path / "monitoring")
    (tmp_path / "docs").mkdir()
    shutil.copy(RUNBOOK, tmp_path / "docs" / vm.RUNBOOK_NAME)
    return tmp_path


def _problems(tree: Path) -> list[str]:
    return vm.validate(tree / "monitoring", tree / "docs" / vm.RUNBOOK_NAME, require_parser=parser_installed)[0]


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


ALERT_MUTATIONS = [
    ("a mistyped action value", 'action="failed"', 'action="fail"', "action 'fail' is not one the page lists"),
    ("an action the page spells ambiguously", 'action="failed"', 'action="timed out"', "action 'timed out'"),
    ("a mistyped metric", "zeebe_pending_incidents_total", "zeebe_pending_incident_total", "is not a metric the 8.10 metrics page names"),
    ("a label the metric does not have", 'action="created"}[10m])) > 0\n', 'action="created", job="x"}[10m])) > 0\n', "has no label 'job'"),
    ("a bracket left open", "sum(rate(zeebe_dropped_request_count_total[5m]))", "sum(rate(zeebe_dropped_request_count_total[5m])", "does not parse"),
    ("an unknown severity", "severity: warning", "severity: minor", "severity must be one of"),
    ("a missing duration", "for: 15m\n        labels:\n          severity: warning\n        annotations:\n          summary: Unresolved",
     "for: soon\n        labels:\n          severity: warning\n        annotations:\n          summary: Unresolved", "'for' must be a duration"),
    ("a runbook link to the wrong anchor", "#camundaincidentspending", "#incidents", "the runbook link must be"),
    ("an alert name that breaks the naming rule", "alert: CamundaIncidentStorm", "alert: Camunda_Incident_Storm", "letters only"),
]


@pytest.mark.parametrize(("what", "old", "new", "expected"), ALERT_MUTATIONS, ids=[m[0] for m in ALERT_MUTATIONS])
@pytest.mark.skipif(not parser_installed, reason="promql-parser is not installed")
def test_a_broken_alert_rule_is_reported(tree, what, old, new, expected):
    _edit(tree / "monitoring" / "prometheus" / "alerts.yml", old, new)
    assert any(expected in p for p in _problems(tree)), (what, _problems(tree))


def test_an_alert_without_a_runbook_section_is_reported(tree):
    _edit(tree / "docs" / vm.RUNBOOK_NAME, "## CamundaJobsFailing", "## Failing jobs")
    problems = _problems(tree)
    assert any("the runbook has no '## CamundaJobsFailing' heading" in p for p in problems)


def test_a_runbook_section_without_an_alert_is_reported(tree):
    with (tree / "docs" / vm.RUNBOOK_NAME).open("a", encoding="utf-8") as f:
        f.write("\n## CamundaDiskFull\n\nNo rule for this.\n")
    assert any("'## CamundaDiskFull' has no alert rule" in p for p in _problems(tree))


def test_an_alert_with_no_description_is_reported(tree):
    _edit(tree / "monitoring" / "prometheus" / "alerts.yml", "          summary: Prometheus cannot scrape Camunda\n",
          "          summary: ''\n")
    assert any("annotations.summary is missing" in p for p in _problems(tree))


def test_a_duplicate_alert_name_is_reported(tree):
    path = tree / "monitoring" / "prometheus" / "alerts.yml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["groups"][0]["rules"].append(copy.deepcopy(data["groups"][0]["rules"][0]))
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert any("the name is used twice" in p for p in _problems(tree))


def _change_board(tree: Path, change) -> None:
    path = tree / "monitoring" / "grafana" / "dashboards" / "camunda-order-operations.json"
    board = json.loads(path.read_text(encoding="utf-8"))
    change(board)
    path.write_text(json.dumps(board), encoding="utf-8")


def test_overlapping_panels_are_reported(tree):
    def move(board):
        board["panels"][1]["gridPos"].update(x=0, y=0)

    _change_board(tree, move)
    assert any("overlap" in p for p in _problems(tree))


def test_a_panel_outside_the_grid_is_reported(tree):
    _change_board(tree, lambda b: b["panels"][0]["gridPos"].update(x=20, w=10))
    assert any("must fit the 24 column grid" in p for p in _problems(tree))


def test_a_duplicate_panel_id_is_reported(tree):
    _change_board(tree, lambda b: b["panels"][1].update(id=b["panels"][0]["id"]))
    assert any("is used twice" in p for p in _problems(tree))


def test_a_panel_without_a_description_is_reported(tree):
    _change_board(tree, lambda b: b["panels"][3].update(description=""))
    assert any("no description" in p for p in _problems(tree))


def test_a_panel_that_ignores_the_datasource_variable_is_reported(tree):
    _change_board(tree, lambda b: b["panels"][2].update(datasource={"type": "prometheus", "uid": "prometheus"}))
    assert any("must be the ${datasource} variable" in p for p in _problems(tree))


def test_a_board_without_the_datasource_variable_is_reported(tree):
    _change_board(tree, lambda b: b["templating"]["list"].pop(0))
    assert any("datasource variable" in p for p in _problems(tree))


def test_a_variable_that_asks_for_an_unknown_label_is_reported(tree):
    _change_board(tree, lambda b: b["templating"]["list"][1].update(query="label_values(zeebe_job_events_total, color)"))
    assert any("variable 'job_type' must be label_values" in p for p in _problems(tree))


@pytest.mark.skipif(not parser_installed, reason="promql-parser is not installed")
def test_a_broken_dashboard_query_is_reported(tree):
    _change_board(tree, lambda b: b["panels"][4]["targets"][0].update(expr="sum(rate(zeebe_job_events_total[5m])"))
    assert any("does not parse" in p for p in _problems(tree))


def test_a_wrong_scrape_path_or_port_is_reported(tree):
    _edit(tree / "monitoring" / "prometheus" / "prometheus.yml", "metrics_path: /actuator/prometheus", "metrics_path: /metrics")
    assert any("must scrape /actuator/prometheus" in p for p in _problems(tree))
    _edit(tree / "monitoring" / "prometheus" / "prometheus.yml", "host.docker.internal:9600", "host.docker.internal:8080")
    assert any("management port 9600" in p for p in _problems(tree))


def test_a_prometheus_config_that_does_not_load_the_rules_is_reported(tree):
    _edit(tree / "monitoring" / "prometheus" / "prometheus.yml", "  - alerts.yml", "  - other.yml")
    assert any("rule_files must list 'alerts.yml'" in p for p in _problems(tree))


def test_the_checker_says_when_it_could_not_parse_promql(monkeypatch):
    monkeypatch.setattr(vm, "promql_parser", None)
    assert vm.check_expression("up", "x", require_parser=True) == ["x: promql-parser is not installed, so the expression was not parsed"]
    assert vm.check_expression("up", "x", require_parser=False) == []


# --- the pieces of the checker --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("expr", "names"), [
    ('up{job="camunda"}', {"up"}),
    ("sum(zeebe_pending_incidents_total) > 0", {"zeebe_pending_incidents_total"}),
    ('sum by (type) (rate(zeebe_job_events_total{action="created"}[5m]))', {"zeebe_job_events_total"}),
    ('histogram_quantile(0.99, sum by (le) (rate({__name__=~"zeebe_stream_processor_latency(_seconds)?_bucket"}[5m])))',
     {"zeebe_stream_processor_latency_bucket", "zeebe_stream_processor_latency_seconds_bucket"}),
    ('{__name__=~"nothing_like_it"}', {"nothing_like_it"}),
    ('sum(rate(node_cpu_seconds_total{mode="idle"}[5m]))', {"node_cpu_seconds_total"}),
    ('count(zeebe_health) by (partition) + zeebe_backpressure_requests_limit', {"zeebe_health", "zeebe_backpressure_requests_limit"}),
    ('label_replace(up, "a", "zeebe_not_a_metric", "job", ".*")', {"up"}),  # a string is not a metric
])
def test_metric_names_are_found_in_every_form(expr, names):
    assert vm.metric_names(expr) == names


@pytest.mark.parametrize(("body", "matchers"), [
    ('action="created", type=~"a|b"', [("action", "=", "created"), ("type", "=~", "a|b")]),
    ('job!="x"', [("job", "!=", "x")]),
    ('', []),
    ('action=created', None),
    ('action="a" type="b"', None),
])
def test_selector_bodies_are_read_or_refused(body, matchers):
    assert vm.parse_matchers(body) == matchers


def test_headings_become_the_anchors_github_makes():
    assert vm.slug("CamundaJobsFailing") == "camundajobsfailing"
    assert vm.slug("First checks") == "first-checks"
    assert vm.slug("What it means?") == "what-it-means"
    assert vm.runbook_headings("# T\n## A\ntext\n### B\n## C d\n") == ["A", "C d"]


def test_a_variable_in_an_action_value_is_not_judged():
    assert vm.check_expression('zeebe_job_events_total{action="$action"}', "x") == []
    assert vm.check_expression('zeebe_job_events_total{action=~"created|nonsense"}', "x") != []


def test_the_default_runbook_is_found_next_to_docs_or_beside_the_monitoring_folder(tmp_path):
    (tmp_path / "docs").mkdir()
    assert vm.find_runbook(tmp_path, None) == tmp_path / "docs" / vm.RUNBOOK_NAME
    (tmp_path / "docs" / vm.RUNBOOK_NAME).write_text("x", encoding="utf-8")
    assert vm.find_runbook(tmp_path, None) == tmp_path / "docs" / vm.RUNBOOK_NAME
    other = tmp_path / "snapshot"
    other.mkdir()
    (other / vm.RUNBOOK_NAME).write_text("x", encoding="utf-8")
    assert vm.find_runbook(other, None) == other / vm.RUNBOOK_NAME
    assert vm.find_runbook(other, Path("elsewhere.md")) == Path("elsewhere.md")


# --- what the files say, compared with what the 8.10 pages say ------------------------------------------------------


def test_the_prometheus_job_is_the_one_on_the_metrics_page():
    config = yaml.safe_load(PROMETHEUS.read_text(encoding="utf-8"))
    job = next(j for j in config["scrape_configs"] if j["job_name"] == "camunda")
    assert job["scrape_interval"] == "30s" and job["metrics_path"] == "/actuator/prometheus" and job["scheme"] == "http"
    assert config["global"]["scrape_interval"] == "30s"


def test_the_baseline_panels_use_the_four_queries_of_the_metrics_page():
    page = [
        'sum(rate(zeebe_element_instance_events_total{type="PROCESS", action="activated"}[5m]))',
        'sum(rate(zeebe_element_instance_events_total{type="PROCESS", action="completed"}[5m]))',
        'sum(rate(zeebe_job_events_total{action="created"}[5m]))',
        'sum(rate(zeebe_job_events_total{action="completed"}[5m]))',
    ]
    expressions = [_squash(t["expr"]) for p in _board()["panels"] for t in p["targets"]]
    for query in page:
        assert query in expressions, query


def test_the_job_taken_rule_follows_the_sentence_of_the_job_worker_section():
    """created rising while activated and pushed stay flat: both actions are looked at, not only one."""
    expr = _squash(_alerts()["CamundaJobsNotPickedUp"]["expr"])
    assert 'action="created"' in expr and 'action=~"activated|pushed"' in expr and " unless " in expr


def test_every_alert_has_a_distinct_runbook_link_and_the_right_severity_mix():
    alerts = _alerts()
    links = [a["annotations"]["runbook"] for a in alerts.values()]
    assert len(set(links)) == len(alerts) == 8
    assert {a["labels"]["severity"] for a in alerts.values()} == {"critical", "warning"}
    assert alerts["CamundaMetricsTargetDown"]["labels"]["severity"] == "critical"
    assert alerts["CamundaJobsFailing"]["labels"]["severity"] == "warning"


def test_the_alert_file_says_that_the_thresholds_are_the_authors_own():
    head = ALERTS.read_text(encoding="utf-8").split("groups:")[0]
    assert "no alert thresholds" in head.lower() or "NO alert thresholds" in head
    assert "my own" in head


def test_the_dashboard_has_the_panels_the_notes_promise():
    board = _board()
    titles = [p["title"] for p in board["panels"]]
    for title in ("Scrape targets up", "Secondary storage ready", "Pending incidents", "Requests rejected by backpressure",
                  "Process instances created and completed", "Jobs created and completed", "Failed jobs by job type",
                  "Incidents created and resolved", "Stream processor latency, 99th percentile",
                  "Records processed and events exported", "Partition health (zeebe_health)"):
        assert title in titles, title
    assert len(titles) == len(set(titles)) == 15 and board["uid"] == "camunda-order-ops"


def test_the_health_panel_has_no_thresholds_because_the_page_gives_no_values():
    panel = next(p for p in _board()["panels"] if p["title"].startswith("Partition health"))
    assert "thresholds" not in panel["fieldConfig"]["defaults"]
    assert "does not say what its values mean" in panel["description"]


def test_the_order_job_types_of_the_dashboard_exist_in_the_models():
    types = set()
    for model in MODELS:
        types |= set(re.findall(r'taskDefinition type="([^"]+)"', model.read_text(encoding="utf-8")))
    assert set(ORDER_JOB_TYPES) <= types
    panel = next(p for p in _board()["panels"] if p["title"] == "Order service job types")
    for target in panel["targets"]:
        assert f'type=~"{"|".join(ORDER_JOB_TYPES)}"' in target["expr"]
    for job_type in ORDER_JOB_TYPES:
        assert f"`{job_type}`" in RUNBOOK.read_text(encoding="utf-8")


def test_the_runbook_names_every_command_it_tells_you_to_run():
    text = RUNBOOK.read_text(encoding="utf-8")
    for command in re.findall(r"python tools/camunda_ops\.py (\w[\w-]*)", text):
        assert command in ("topology", "incidents", "jobs", "activate", "resolve"), command
    for needle in ("actuator/health/readiness", "actuator/health/liveness", "actuator/prometheus", "actuator/flowControl",
                   "actuator/loggers/io.camunda", "CAMUNDA_LOG_LEVEL", "ZEEBE_LOG_LEVEL", "CAMUNDA_LOG_FILE_APPENDER_ENABLED",
                   "Stackdriver", "RESOURCE_EXHAUSTED", "camunda.client.worker.poll.in.flight", "tools/camunda_security.py plan",
                   "Not verified"):
        assert needle in text, needle


# --- the compose file and its settings ------------------------------------------------------------------------------


def test_the_compose_file_keeps_ports_local_and_the_password_out_of_it():
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    for name, service in compose["services"].items():
        assert all(p.startswith("127.0.0.1:") for p in service["ports"]), name
        assert "${" in service["image"] and ":-" in service["image"], name  # overridable, so it can be pinned
    password = compose["services"]["grafana"]["environment"]["GF_SECURITY_ADMIN_PASSWORD"]
    assert password.startswith("${GRAFANA_ADMIN_PASSWORD:?"), password  # required, no default
    assert "host.docker.internal:host-gateway" in compose["services"]["prometheus"]["extra_hosts"]


def test_every_mounted_folder_of_the_compose_file_exists():
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    for service in compose["services"].values():
        for volume in service["volumes"]:
            assert (MONITORING / volume.split(":")[0]).exists(), volume


def test_the_example_settings_hold_no_value_for_the_password():
    lines = (MONITORING / ".env.example").read_text(encoding="utf-8").splitlines()
    assert "GRAFANA_ADMIN_PASSWORD=" in lines
    assert not [line for line in lines if re.match(r"^\w*(PASSWORD|SECRET|TOKEN)\w*=.+", line)]


def test_the_provisioning_files_point_at_the_services_and_the_mounted_folder():
    source = yaml.safe_load((MONITORING / "grafana/provisioning/datasources/prometheus.yml").read_text(encoding="utf-8"))
    assert source["datasources"][0]["type"] == "prometheus" and source["datasources"][0]["url"] == "http://prometheus:9090"
    provider = yaml.safe_load((MONITORING / "grafana/provisioning/dashboards/dashboards.yml").read_text(encoding="utf-8"))
    assert provider["providers"][0]["options"]["path"] == "/var/lib/grafana/dashboards"
