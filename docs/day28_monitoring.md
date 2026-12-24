# Day 28: operating the order services: metrics, alerts, logs and a monitoring dashboard

Until today the repository could build, deploy, secure and run the order services, and tell you what is wrong with one incident (day 7). It could not tell you that something is going wrong. Today it learns to: what Camunda 8.10 exposes about itself, which of those signals mean "a person is needed", how to see them on one dashboard, and what to do when each one fires.

Target: docs version 8.10, read on 2026-12-25 (Asia/Kolkata). **Nothing was run against a Camunda cluster, a Prometheus or a Grafana.** The Prometheus and Grafana files were parsed and compared with the metric names of the docs; none was loaded into the tool it is written for. The commands that need a running system are **documented, not executed**. The runbook is in [day28_operations_runbook.md](day28_operations_runbook.md).

## What I built

- **`monitoring/prometheus/prometheus.yml`**: the scrape job of the 8.10 metrics page (job `camunda`, `/actuator/prometheus`, port 9600, every 30 seconds) and the rule file.
- **`monitoring/prometheus/alerts.yml`**: eight alert rules in four groups. Each one has a severity, a `for` time, a summary, a description and a link to its section of the runbook.
- **`monitoring/grafana/dashboards/camunda-order-operations.json`**: the dashboard definition. 15 panels, 21 queries, a data source variable and a job type variable. Four stat panels on top (scrape up, secondary storage ready, pending incidents, requests rejected), then throughput, jobs by type, incidents, backpressure and latency, exporting, the three order job types, and the raw partition health series.
- **`monitoring/compose.yaml`** with the Grafana provisioning files: a local Prometheus and Grafana that scrape a Camunda running on the host. Ports on `127.0.0.1` only, the Grafana password required from the environment.
- **`tools/validate_monitoring.py`**: the checker that holds the files together (below).
- **[`docs/day28_operations_runbook.md`](day28_operations_runbook.md)**: one section per alert, plus the first checks and where the logs are.
- **`Day-28/`**: the snapshot. This topic is new, so it holds only today's files and the one model that defines the order job types (`day14_order_fulfillment.bpmn`), not a copy of the Java and Python projects.
- **CI**: the `bpmn-and-python` job installs `promql-parser` and runs `python tools/validate_monitoring.py --require-promql`. The workflow has not run on this commit, so it is not checked.

## What Camunda 8.10 exposes, as I read the pages

- **Metrics** are Micrometer meters held only in memory, so something has to collect them. The default is Prometheus polling the management context, `:9600/actuator/prometheus`, switched by `management.endpoint.prometheus.access: unrestricted` and `management.prometheus.metrics.export.enabled: true`. OpenTelemetry push is supported and off. The page's scrape job uses 30 seconds and says a shorter interval is possible for alerting at your own risk; the Helm chart's `ServiceMonitor` default is 10 seconds. HTTPS or another management port means changing `scheme` and the target.
- **Not every metric is always there.** Processing metrics are recorded when their event happens: `zeebe_incident_events_total` does not exist before the first incident. The page lists this as the first and most likely cause of "a metric I expect is missing", before a filter that matches by prefix and a node role that does not expose the metric. So an empty panel is not an error.
- **Names in Prometheus.** The page names meters with dots. Prometheus turns dots into underscores and adds a suffix by type: `_total` for a counter, the unit for a timer (plus `_count`, `_sum` and `_bucket`), nothing for a gauge. That is how I wrote `camunda_physical_tenant_secondary_storage_ready` from `camunda.physical.tenant.secondary.storage.ready`.
- **The baseline.** Four rates tell you whether a cluster makes progress: process instances created and completed (`zeebe_element_instance_events_total` with `type="PROCESS"` and `action="activated"` or `"completed"`) and jobs created and completed (`zeebe_job_events_total`). The page gives the queries and says to read them together: completed should follow created (except for processes that wait on timers or messages), created above completed means slow, missing or failing workers, and rates that fall to zero while load continues point at the health and backpressure metrics. It gives **no thresholds**: "compare against your own normal load".
- **Stuck workers.** If `created` rises while `activated` and `pushed` stay flat for a job type, no worker takes that type. The Java client adds `camunda.client.worker.poll.in.flight`, the age of the oldest poll without an answer.
- **Health.** The management port also serves `/actuator/health/liveness` and `/actuator/health/readiness`. The Monitoring page lists them and gives Kubernetes probe examples; it does not say what "ready" and "healthy" mean and does not show a startup probe. Partition health is the metric `zeebe_health`, whose values the page does not explain.
- **Backpressure** shows as `zeebe_dropped_request_count_total` (requests rejected) and `zeebe_backpressure_requests_limit` (the in-flight limit). The flow control page is about something related and different: a configurable write limit and an optional throttle that looks at the ratio of the acceptable backlog to the actual one, off by default in Self-Managed, with `GET` and `POST` on `actuator/flowControl` on the management port for a temporary change that is not kept in broker state. I could not tell from the pages which mechanism drives which metric.
- **Logging** is Log4j2 for the whole Orchestration Cluster. Levels come from `CAMUNDA_LOG_LEVEL`, `ZEEBE_LOG_LEVEL`, `ATOMIX_LOG_LEVEL` and `ES_LOG_LEVEL`; `POST /actuator/loggers/<logger>` changes one at runtime; the `Stackdriver` appender writes JSON; the rolling file appender is on unless `CAMUNDA_LOG_FILE_APPENDER_ENABLED=false`. The page warns that verbose levels may expose sensitive data, so DEBUG is for minutes, not for good.
- **Operate and Optimize answer different questions.** Operate is for monitoring and troubleshooting process instances now: see active and finished ones, resolve incidents, edit variables, retry or cancel many at once, delete finished instances and resources, modify or batch-move running ones. Optimize is business intelligence for stakeholders: it collects historical data through REST calls to the Camunda server into its own Elasticsearch store, so reports and dashboards do not touch the running system, and the page names duration heatmaps and process performance dashboards. Neither replaces metrics: Operate shows what happened to an instance, metrics tell you the system is unwell before anyone opens an instance. The Operate page says the trial licence covers non-production use only.
- **Searching incidents** (`POST /incidents/search`, eventually consistent) needs `READ_PROCESS_INSTANCE` on `PROCESS_DEFINITION` when authorization is on, and filters out what you may not see instead of refusing. `tools/camunda_ops.py incidents` (day 7) uses it; a role that only reads incidents is not in the day 27 model, which is a gap for whoever runs the dashboard from a script.

## What I watch, and why

| Alert | Question it answers | Metric | Source line |
|-------|---------------------|--------|-------------|
| `CamundaMetricsTargetDown` | Can I see the cluster at all? | `up{job="camunda"}` | Prometheus's own series; the job name is the page's |
| `CamundaSecondaryStorageNotReady` | Can Operate, Tasklist and search be trusted? | `camunda_physical_tenant_secondary_storage_ready` | gauge: ready 1, degraded 0 |
| `CamundaIncidentsPending` | Does a person need to act? | `zeebe_pending_incidents_total` | "currently pending, not resolved" |
| `CamundaIncidentStorm` | Is it one cause? | `zeebe_incident_events_total{action="created"}` | `action`: created, resolved |
| `CamundaJobsNotPickedUp` | Is a job type orphaned? | `zeebe_job_events_total` created against activated and pushed | the job worker section's own sentence |
| `CamundaJobsFailing` | Are workers failing steadily? | `zeebe_job_events_total{action="failed"}` | `action` list |
| `CamundaBackpressureRejecting` | Is the broker shedding load? | `zeebe_dropped_request_count_total` | performance table |
| `CamundaExporterStalled` | Is the read side falling behind? | `zeebe_stream_processor_records_total` against `zeebe_exporter_events_total` | `action`: processed, exported |

The dashboard adds the baseline rates, the backpressure limit, processing latency (a 99th percentile of the `_bucket` series) and `zeebe_health`.

## Design choices worth remembering

- **Only documented signals.** Every metric, label and `action` value in the rules and the dashboard is in a table in `tools/validate_monitoring.py` that I filled from the 8.10 metrics page, and the checker refuses anything else. One job action is deliberately missing from it: the page spells it "timed out" with a space and I do not know the label value, so a rule that uses it fails the check until someone has looked at a real `/actuator/prometheus`.
- **`unless`, not `== 0`, in the two "nothing happens" rules.** "Created but not taken" and "processed but not exported" are about a series that may not exist at all, and a comparison with 0 on a missing series returns nothing, so the alert would stay quiet exactly when it matters. `A > 0 unless B > 0` keeps A when B is zero or absent. That is my reading of how PromQL treats a missing series; no query was evaluated.
- **The thresholds are mine.** The page gives none, so the windows (5 and 10 minutes), the `for` times (5, 10 and 15 minutes) and the 10 incidents of the storm rule are starting points, and the alert file says so at its top.
- **A dashboard for the order services, not a replacement for Camunda's.** The metrics page says the repository ships a Zeebe dashboard (`monitor/grafana/zeebe.json`, with a data layer dashboard beside it) with throughput, exporting, disk and memory panels. Import that for the cluster; this one answers "are the order services all right".
- **Two spellings of one series.** The performance table writes `zeebe_stream_processor_latency_bucket`, while the page's own example uses `zeebe_stream_processor_latency_seconds_count`, and its naming rule gives `_seconds` for timers. The latency query matches both, and the validator accepts both. Which one a cluster exposes is the first thing to look at on a real one.
- **The health panel has no thresholds**, because the page does not say what the values mean. It says so on the panel.
- **No application metrics.** The Python workers expose none, and the Java client's poll metric is only on the Java side. The workers' logs carry `job_type`, `job_key` and `process_instance_key` (day 20), and the runbook uses them. A worker-side metric is the next step for a real deployment, not today's.
- **Compose binds to the loopback interface and requires the Grafana password** from the environment (`GRAFANA_ADMIN_PASSWORD`, empty in `.env.example`). The Prometheus and Grafana images are untagged on purpose: I did not look up versions, so pin them (`PROMETHEUS_IMAGE`, `GRAFANA_IMAGE`) before relying on it.

## What I checked, and how

- `python tools/validate_monitoring.py --require-promql` reads the Prometheus config, the alert rules, the dashboard and the runbook: scrape job, rule file, alert names, severities, durations, annotations, runbook anchors both ways (every alert has a section, every `## Camunda...` section has an alert), panel ids, grid overlaps, descriptions, the data source variable, and for every expression: it parses with `promql-parser`, its metrics are the page's, its labels are the page's for that metric, its `action` values are the page's. Result: ok, 8 alerts, 21 dashboard expressions.
- `docker compose -f monitoring/compose.yaml config` expands the file, and refuses it when `GRAFANA_ADMIN_PASSWORD` is missing. That is a syntax check; no container started (there is no Docker daemon here).
- 57 tests in `tests/test_day28_monitoring.py`; the same 57 run from inside the `Day-28` folder; 21 more in `tests/test_day28_repo.py`.
- **Mutation check.** The tests break a copy of each file on purpose and require the checker to name the problem: a mistyped `action`, the "timed out" action, a mistyped metric, a label the metric does not have, an unclosed bracket, a bad severity, a bad `for`, a wrong runbook anchor, a badly named alert, a missing and an orphan runbook section, a missing annotation, a duplicate alert, overlapping panels, a panel off the grid, a duplicate panel id, a missing description, a panel that ignores the data source variable, a missing data source variable, a variable asking for a label that does not exist, a wrong scrape path and port, and rules that are not loaded. All are reported.

## Not verified

- **No expression was evaluated.** The PromQL parses and uses documented names; I do not know that a cluster exposes every one of them, that `up`, the storage gauge and `zeebe_pending_incidents_total` behave as I assume (the last is named `_total` on the page although it describes a count that goes down), or that the two `unless` rules fire. `promtool` could not be run: there is no Docker daemon here.
- **The dashboard was not imported into Grafana**, and the provisioning files, the `schemaVersion` of 36 and the panel options come from my knowledge of Grafana, not from the Camunda docs. The unit of the latency axis (seconds) is an assumption.
- **The compose file was not started.** `host.docker.internal` on Linux needs the `extra_hosts` line I added; I did not test it.
- **Not read:** the Optimize pages on alerts, exports and the Elasticsearch setup, the Operate user guide beyond the introduction, and the Camunda Hub monitoring page. What I wrote about them comes from the two introduction pages only.
- A second metrics page that a search turned up (`.../zeebe-deployment/operations/metrics/`) is the 8.9 text, and an 8.8 page exists too. I did not read either myself: the reader I delegated them to reported the same metric names as the 8.10 page and a different environment variable for execution latency in 8.8, which I did not use. Everything above rests on the 8.10 page.

## Questions answered

- **Where do the metrics come from and who stores them?** Micrometer inside each node, in memory only; a system such as Prometheus must scrape or receive them.
- **How do I know workers are not taking a job type?** `zeebe_job_events_total`: created rises, activated and pushed stay flat, for that `type`.
- **What does backpressure look like?** Rejected requests (`zeebe_dropped_request_count_total`) and, for a client, a `503` with `RESOURCE_EXHAUSTED` in the title (day 7); the cure is to retry with a back off and to lower the load, not to raise the limit.
- **How do I see more detail without restarting?** `POST /actuator/loggers/io.camunda` with a level, then put it back.
- **Operate or Optimize?** Operate for one instance now, Optimize for how a process performs over time.
- **Why did a metric not show up?** Not recorded yet, filtered out, or not exposed by that node role.

## What I learned

- The cluster tells you a lot in four rates and a few counters; the hard part is deciding what is normal, and the docs rightly leave that to you.
- An alert on "nothing happens" has to be written for the series that is missing, not only for the one that is zero.
- A check that compares names with the docs found nothing today, which is worth little until it is shown to fail: that is what the mutations are for.
- The most useful line in a runbook is the one that says what not to do (do not retry before the cause is fixed, do not leave a temporary limit in place, do not restart because a screen is empty).

## Sources

Read on 2026-12-25 (Asia/Kolkata), docs version 8.10. One route for reading pages refused four of them, and they were read through Firecrawl instead.

- [Camunda components metrics](https://docs.camunda.io/docs/self-managed/operational-guides/monitoring/metrics/)
- [Orchestration Cluster monitoring](https://docs.camunda.io/docs/self-managed/components/orchestration-cluster/core-settings/concepts/monitoring/)
- [Configure flow control](https://docs.camunda.io/docs/self-managed/operational-guides/configure-flow-control/)
- [Log levels](https://docs.camunda.io/docs/self-managed/operational-guides/monitoring/log-levels/)
- [Orchestration Cluster logging](https://docs.camunda.io/docs/self-managed/components/orchestration-cluster/core-settings/configuration/logging/)
- [Introduction to Operate](https://docs.camunda.io/docs/components/operate/operate-introduction/)
- [What is Optimize?](https://docs.camunda.io/docs/components/optimize/what-is-optimize/)
- [Search incidents](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/search-incidents/)
- Earlier days: [day 7 runbook](day07_troubleshooting_runbook.md), [day 20](day20_robust_order_processing.md), [day 27](day27_security.md).
