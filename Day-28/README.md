# Day 28: operating the order services: metrics, alerts, logs and a monitoring dashboard

Snapshot of the day 28 work. This topic is new and independent of the Java and Python projects, so the folder holds only today's files: the `monitoring/` folder (Prometheus config and alert rules, the Grafana dashboard and provisioning, a compose file for a local Prometheus and Grafana), the checker `validate_monitoring.py`, the runbook the alerts point to (`day28_operations_runbook.md`), and the one model that defines the three job types of the order workers (`day14_order_fulfillment.bpmn`).

Full notes, including what was and was not verified, live once, in [docs/day28_monitoring.md](../docs/day28_monitoring.md); this folder holds no second copy of them. The runbook is the one file kept in both places, because the alert rules link to it and the checker compares the two; a test fails if the copies differ.

## What was built

- `monitoring/prometheus/prometheus.yml` and `monitoring/prometheus/alerts.yml`: the scrape job of the 8.10 metrics page and eight alert rules (scrape down, secondary storage degraded, incidents pending, incident storm, jobs not picked up, jobs failing, backpressure rejecting, exporter stalled).
- `monitoring/grafana/dashboards/camunda-order-operations.json`: 15 panels and 21 queries, with a data source variable and a job type variable.
- `monitoring/compose.yaml`: a local Prometheus and Grafana that scrape a Camunda running on the host. Ports on `127.0.0.1`, the Grafana password required from the environment, images untagged on purpose.
- `validate_monitoring.py`: parses every PromQL expression and compares every metric, label and `action` value with the 8.10 metrics page.
- `day28_operations_runbook.md`: one section per alert, the first checks, and where the logs are.
- `tests/test_day28_monitoring.py`: 57 tests, among them one mutation of each kind of file that the checker has to report.

## How to open or run it

- Without a cluster, from inside this folder: `pip install pytest pyyaml promql-parser`, then `python -m pytest -q` and `python validate_monitoring.py --require-promql`.
- To look at the dashboard: import `monitoring/grafana/dashboards/camunda-order-operations.json` into Grafana and pick your Prometheus data source. **Not tried.**
- To run the local stack: `cd monitoring`, `cp .env.example .env`, set `GRAFANA_ADMIN_PASSWORD`, `docker compose up -d`, with a Camunda 8 Run on the host (see the day 7 notes). **Not run**: only `docker compose config` was.
- Nothing here was run against a live Camunda cluster, Prometheus or Grafana. The target is Camunda 8.10.

## What I learned

- Four rates (instances and jobs, created and completed) say whether a cluster makes progress; the docs give no thresholds, so the numbers in the alert rules are mine.
- A rule about something that stopped happening has to cope with a series that is missing, which is why two of the rules use `unless`.
- A checker that finds nothing wrong proves little until it is shown to fail on a broken copy.

## Not verified yet

No query was evaluated, `promtool` could not be run, the dashboard was not imported, the compose file was not started, and the Optimize pages on alerts and exports were not read. Which spelling of the latency series a cluster exposes (`_bucket` or `_seconds_bucket`) and what the values of `zeebe_health` mean are not known. The details are in the notes.
