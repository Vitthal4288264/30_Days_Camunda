# Day 28: operations runbook for the order services

One section for each alert in [monitoring/prometheus/alerts.yml](../monitoring/prometheus/alerts.yml); the alert's `runbook` link points at the section with the same name. The dashboard is [monitoring/grafana/dashboards/camunda-order-operations.json](../monitoring/grafana/dashboards/camunda-order-operations.json). How the signals were chosen is in [day28_monitoring.md](day28_monitoring.md). What to do with one incident, one job or one process instance is already in the [day 7 runbook](day07_troubleshooting_runbook.md); this one starts one level higher, at "something is wrong with the cluster or with a whole job type".

**Not verified:** nothing here was run against a live cluster. It is written from the 8.10 pages listed in the notes and from what the earlier days built. Where a step rests on my reading and not on a page, it says so. The thresholds in the alert rules are mine; the docs give none.

Run the commands from the repo root. `CAMUNDA_REST_URL` and the credentials are read from the environment, as in the earlier days. The management port is 9600 unless you changed it; the examples use `localhost`.

## First checks

Before you open a section, spend two minutes here. They answer "is it Camunda, the metrics, or only one job type".

```bash
curl -s http://localhost:9600/actuator/health/readiness      # is the node ready? (probe path on the Monitoring page)
curl -s http://localhost:9600/actuator/health/liveness       # is the process alive?
python tools/camunda_ops.py topology                         # does the REST API answer at all?
python tools/camunda_ops.py incidents                        # active incidents, first page of 50
```

| What fires | Section |
|------------|---------|
| Prometheus has no `up` for the camunda job, or it is 0 | CamundaMetricsTargetDown |
| the secondary storage gauge is 0 | CamundaSecondaryStorageNotReady |
| incidents are pending for 15 minutes | CamundaIncidentsPending |
| more than 10 incidents in 10 minutes | CamundaIncidentStorm |
| jobs of a type are created and none is taken | CamundaJobsNotPickedUp |
| jobs of a type fail for 15 minutes | CamundaJobsFailing |
| the broker rejects requests | CamundaBackpressureRejecting |
| records are processed and none exported | CamundaExporterStalled |

If two fire together, start with CamundaMetricsTargetDown (the others are blind without it), then CamundaSecondaryStorageNotReady and CamundaExporterStalled (they often travel together, my reading), and only then the job and incident alerts.

## CamundaMetricsTargetDown

**What it means.** Prometheus cannot read `/actuator/prometheus`, or the camunda job has no target at all (`absent(...)`). It says nothing about whether Camunda is healthy.

1. Query the endpoint yourself: `curl -s http://localhost:9600/actuator/prometheus | head`. If that answers, the problem is between Prometheus and Camunda: the target address, the port, the network. In `monitoring/compose.yaml` the target is `host.docker.internal:9600`; on Linux that name only resolves because of the `extra_hosts` entry.
2. If it answers `404` or nothing, the metrics page names two settings to check: `management.endpoint.prometheus.access: unrestricted` and `management.prometheus.metrics.export.enabled: true`.
3. If you changed the management context to HTTPS or moved the port, change `scheme` and the target in `monitoring/prometheus/prometheus.yml` too. The page warns about both.
4. Use the two probe URLs from the first checks to tell a dead process from a switched-off endpoint.

**Not verified:** whether a node that is starting answers the probes with an error or not at all.

## CamundaSecondaryStorageNotReady

**What it means.** `camunda_physical_tenant_secondary_storage_ready` is 0, which the metrics page calls degraded. The page does not say what degraded covers or what the cluster does about it. Operate, Tasklist and the search endpoints read from secondary storage, so I expect them to fail or show old data.

1. Check the storage service the cluster is configured to use. Which one that is depends on your configuration; the pages I read do not tell you how to find it.
2. Read the cluster log around the time the gauge dropped (see "Logs" below). Raise `io.camunda` to `DEBUG` only for as long as you need it, because the log page warns that verbose logging may expose sensitive data.
3. Look at the schema initialization metric next to it, `camunda.schema.init.time` (Prometheus name `camunda_schema_init_time_seconds`, by the page's naming rule), to see whether a start-up step was slow or never finished.
4. Do not restart brokers because Operate looks empty. First find out whether the storage is down or only the connection to it.

**Not verified:** every step. The metric exists on a page I read; I have not seen it on a running cluster, and I do not know its value on a single-tenant install.

## CamundaIncidentsPending

**What it means.** At least one incident has been pending for 15 minutes. Incidents do not resolve themselves: the instance waits until someone removes the cause and resolves it.

1. List them: `python tools/camunda_ops.py incidents`. The output has the incident key, the error type and message, the element, the job key and the process instance key.
2. Read the type, then use the matching section of the [day 7 runbook](day07_troubleshooting_runbook.md): `JOB_NO_RETRIES` is section 1, a gateway or condition error is section 2, a timer expression is section 3, a business error nothing catches is section 6.
3. One cause or many? The same message on several instances is one cause (go to CamundaIncidentStorm). Different messages are different problems.
4. After the fix, resolve: `python tools/camunda_ops.py resolve $INCIDENT_KEY` (add `--job $JOB_KEY` for a job incident, so the job gets retries again first). In Operate the same is **Retry** on the incident, or the batch retry for many instances; the Operate introduction lists retrying and cancelling many at once.
5. A payment step has to be checked before it is retried: did the charge go through? The day 11 worker sends an idempotency key, which protects a second attempt, not a person who retries blindly.

**Not verified:** how long a worker-side retry with back off keeps an incident from appearing, so the 15 minutes may be too short or too long for you.

## CamundaIncidentStorm

**What it means.** More than 10 incidents were created in 10 minutes. That is rarely 10 unlucky instances; it is one cause hitting every instance that passes a point.

1. Stop the flow into the problem if you can: pause whatever starts instances (the day 18 API, a batch starter).
2. Find the common cause: `python tools/camunda_ops.py incidents` and look at the element and the message. A dependency that went down (the payment API, the stand-in `tools/payment_stub.py`) shows as job incidents after the retries ran out on one job type. A wrong model or a changed variable shape shows as the same condition error on one element.
3. Fix the cause **before** you retry anything. A retry of instances that fail again only makes more incidents.
4. For a model error, deploy the fixed model (day 7, section 7). New instances use it; running ones stay on their version unless migrated, and the script does not migrate.
5. Then retry in bulk in Operate, or resolve by script, and watch **Pending incidents** on the dashboard go down.

**Not verified:** that 10 in 10 minutes means anything for your volume. It is a number I chose.

## CamundaJobsNotPickedUp

**What it means.** For a job type, jobs are being created and none is activated or pushed, for 10 minutes. This is the case the metrics page describes: if `created` keeps rising while `activated` and `pushed` stay flat, no worker takes that type's jobs. It fires by design for a model that was deployed without its workers: most of the learning models in this repository have job types that no worker of this repository serves. The three types the order workers serve are `validate-customer`, `reserve-inventory` and `process-payment`.

1. Which type? The alert says (`{{ $labels.type }}`). Look at what waits: `python tools/camunda_ops.py jobs --type TYPE`.
2. Is a worker running for that type, and is it the right one? Job types are case-sensitive. The workers log `job_type`, `job_key` and `process_instance_key` on every job line (day 20), so `grep job_type=TYPE` or the JSON field tells you whether it ever saw one.
3. Is the worker allowed? Authorization belongs to the process, not the job type (day 27): without `UPDATE_PROCESS_INSTANCE` on the process, I read the activation page as returning an empty answer, not an error. `python tools/camunda_security.py plan` shows the grants of the `order-worker` role.
4. Tenants (day 27): a worker only gets jobs of the tenants it asks for (`CAMUNDA_TENANT_IDS`).
5. Is it stuck and not missing? The Java client reports `camunda.client.worker.poll.in.flight`, the age of the oldest poll without an answer; the page says a value far above the request timeout means a worker is stuck waiting. The Python workers report nothing like it, which is a gap.
6. Last resort, to unblock one job by hand: `python tools/camunda_ops.py activate TYPE` and then complete or fail it. Only if you know what the job should have done.

**Not verified:** the empty answer without authorization (day 27's reading), and that `pushed` is counted for every client.

## CamundaJobsFailing

**What it means.** Workers have failed jobs of one type, at a steady rate, for 15 minutes. One failure with retries left is normal and is the retry design working (day 12, day 19); a failure rate that does not stop ends in incidents when the retries run out.

1. Read the worker log for that type: `outcome` and the message say why. Failures that carry a back off are waiting for something outside, usually a dependency.
2. If a dependency is down, fix that. Do not raise the retries to make the number go away: it only moves the incidents later.
3. If it is the payment step, remember the BPMN error path: a refused charge is a business error, not a failure, so a steady failure rate here is technical (timeouts, a stub that is switched to fail).
4. If one input is poisonous, the same job fails every time until it runs out of retries; look for one customer or order that repeats in the logs.

**Not verified:** the exact label value for failures; the dashboard and the alert use `action="failed"`, the one the page lists.

## CamundaBackpressureRejecting

**What it means.** The broker rejected requests because it was asked for more than it can handle at acceptable latency. The metrics page names `zeebe_dropped_request_count_total` for it. A client sees a `503` whose problem title contains `RESOURCE_EXHAUSTED` (the day 7 script retries three times; day 7's reading of the docs).

1. Is it a burst or a steady load? A burst that clears is the mechanism working. A steady rate means more load than the cluster handles, or a cluster that has slowed down.
2. Look at the other panels: stream processor latency (is the broker slow?), and processed against exported (is exporting behind?). The flow control page says its throttle looks at the ratio of the acceptable backlog to the actual backlog, so a lagging exporter can slow writes.
3. Look at the flow control state: `curl -s http://localhost:9600/actuator/flowControl`. The page puts that API on the management port. It describes a write limit and an optional throttle, both off by default in Self-Managed; it does not say whether the in-flight request limit that `zeebe_backpressure_requests_limit` reports is configurable there.
4. Reduce what comes in: smaller batches (day 23 starts 100 verifications at once), fewer concurrent starters, a lower `max jobs active` for workers (day 13, day 20).
5. A change through `POST actuator/flowControl` is temporary and must be reverted after the problem is addressed; a permanent change belongs in the configuration. Do not leave a temporary limit in place.
6. Make sure your own clients retry with a back off. A client that gives up on `RESOURCE_EXHAUSTED` loses the request.

**Not verified:** all of it. In particular I do not know which of the two mechanisms (the request limiter or the flow control write limits) drives the metric in 8.10.

## CamundaExporterStalled

**What it means.** The broker processes records and exports none. Execution may carry on, but Operate, Tasklist and the search endpoints read what was exported, so they fall further behind the real state, and their screens look healthy and old.

1. Check CamundaSecondaryStorageNotReady first. If the storage is degraded, that is the cause and this alert is the symptom.
2. Read the cluster log around the time the exported rate went to zero (see "Logs"). The default configuration on the logging page sets levels for `io.camunda`, `io.camunda.zeebe`, `io.atomix` and `org.elasticsearch`; start with those. I do not know which logger the exporter uses.
3. Compare **Records processed and events exported** on the dashboard: after the fix, exported should rise above processed for a while as it catches up, and then settle.
4. Do not delete anything to make room. I expect, but have not verified from the pages I read, that the broker keeps records until the exporters have taken them, which is why a long stall is also a disk problem; check the broker's disk (the Zeebe dashboard from the repository has disk panels).

**Not verified:** every step. An idle cluster exports and processes almost nothing, so the rule does not fire then, on purpose.

## Logs

Cluster side (the logging page, docs 8.10): all components use Log4j2. The levels are set by environment variables, not by a file edit: `CAMUNDA_LOG_LEVEL` for everything, `ZEEBE_LOG_LEVEL` for Zeebe, `ATOMIX_LOG_LEVEL` for clustering, `ES_LOG_LEVEL` for the Elasticsearch client. To change one at runtime, without a restart:

```bash
curl 'http://localhost:9600/actuator/loggers/io.camunda' -i -X POST -H 'Content-Type: application/json' -d '{"configuredLevel":"DEBUG"}'
```

Set it back to `INFO` when you are done: the page warns that verbose logs may contain sensitive data such as variable values. For JSON output choose the `Stackdriver` appender (`*_LOG_APPENDER=Stackdriver`); the rolling file appender is on by default, and `CAMUNDA_LOG_FILE_APPENDER_ENABLED=false` turns it off when you collect stdout only.

Worker side (day 20): `ORDER_APP_LOG_FORMAT=json` writes one JSON line per event with `worker`, `job_type`, `job_key`, `process_instance_key`, `outcome` and `duration_ms`, and never the variables. An incident gives you the process instance key and the job key; those two fields are how you get from one to the other.

## After the incident

Write down, in the notes of the day it happened: what fired, what the cause was, which panel showed it first, and whether a threshold needs to move. The thresholds are guesses until they have met your traffic.
