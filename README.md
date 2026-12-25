# 30 Days of Camunda 8.10

One small, verified piece of work per day for 30 days: BPMN and DMN models, a Java track, a Python track, advanced orchestration, and a final order management project.

The day-by-day plan is in [PLAN.md](PLAN.md). Machine-readable progress is in `progress.json`. Notes for each day are in `docs/`. Each day also has a self-contained snapshot folder, `Day-1`, `Day-2` and so on, with its own README.

## Run it locally

You need Python 3.10 or later and git. JDK 21 and Maven are only for the Java track (days 8 to 14). No Camunda cluster is needed for the checks.

```bash
git clone https://github.com/Vitthal4288264/30_Days_Camunda.git
cd 30_Days_Camunda
python3 -m venv .venv && . .venv/bin/activate     # optional
pip install pytest pyyaml promql-parser kubernetes-validate   # the last two are only for the day 28 and day 29 checks
python tools/validate_bpmn.py                      # structural checks on every model
python tools/validate_monitoring.py                # day 28: alert rules, dashboard and runbook
python tools/validate_deploy.py --require-schema   # day 29: manifests, Helm values and the Compose file
pytest -q                                          # the whole root test suite, no cluster needed
```

Open any `.bpmn` file from `bpmn/` (or a `Day-N/` folder) in Camunda Modeler. Each `Day-N/` folder is self-contained: `cd Day-28 && python -m pytest -q`.

Optional tracks:

```bash
cd java && mvn -q test                              # Java track, JDK 21, needs Maven Central
cd python && pip install -e ".[dev]" && pytest -q   # Python track
```

To try a model on a real cluster (documented, not run by the checks above): start Camunda 8 Run for 8.10 locally as described in [the day 7 notes](docs/day07_deploy_and_troubleshoot.md) (Operate at `http://localhost:8080/operate`), then use `tools/camunda_ops.py` (`deploy`, `start`, `publish`, `incidents`) and, for days 24 to 26, `tools/publish_payment_message.py`, `tools/evaluate_decision.py` and `tools/cancel_order.py`. Settings come from environment variables; copy `.env.example` to `.env` and load it. Add `--dry-run` to `deploy` or to the day 24 to 26 scripts to see the request without sending it.

## Check it

```bash
python tools/validate_bpmn.py   # structural checks on every model in bpmn/ and Day-*/
python tools/validate_dmn.py    # structural checks on every decision model in bpmn/ and Day-*/
python tools/validate_monitoring.py --require-promql   # day 28: monitoring/ against the metrics page names and the runbook
python tools/validate_deploy.py --require-schema     # day 29: deploy/ against the rules of the notes, and every object against its offline schema
pytest -q                       # tests for the tools, the FEEL stand-in, the day 2 diagrams, the models of days 3 to 7, 9, 11 to 14 and 22 to 26 (with the validator's rules for call activities, subprocesses, multi-instance activities, messages, business rule tasks, compensation and escalation, the input generator of day 23, the publish-message script and the message correlation walk of day 24, and the DMN validator, the decision stand-in and the credit eligibility rules of day 25, and the cancel-order script and the stand-in walk through compensation, errors and escalation of day 26, and the access model tool and the Python and Java settings checks of day 27, and the monitoring checker, the alert rules, the dashboard and the runbook of day 28), the day 10 to 14 settings, the Dockerfile, compose file and CI files, and the payment stub, and the Python project of days 15 to 21 (packaging, docs, agreement with the models and the Java workers, the payment rules recorded from the Java classes, the Dockerfile and compose file)
```

```bash
cd java && mvn -q test           # Java track from day 8, needs JDK 21 and access to Maven Central
```

```bash
cd python && pip install -e ".[dev]" && pytest -q   # Python track from day 15, needs Python 3.10 or later and PyPI
```

To open the day 29 deployment work (Kubernetes manifests for the order services in a namespace with the restricted Pod Security profile and a default-deny network, one replica each because the inventory stock lives in the process or on the pod's volume; Helm values for the Orchestration Cluster release; a hardened Compose file for one host; `python tools/size_deployment.py report`, the sizing formulas of the 8.10 pages applied to the orders; and `tools/validate_deploy.py`, which checks all of it), see [the day 29 notes](docs/day29_production_deployment.md). Nothing was run against a cluster: no manifest was applied, no chart rendered and no container started; the checker, an offline schema check and `docker compose config` were. The sizing inputs are my assumptions, not measurements.

To open the day 28 monitoring work (a Prometheus scrape job and eight alert rules for scrape failures, a degraded secondary storage, pending incidents and incident storms, job types that no worker takes, failing jobs, backpressure and a stalled exporter; a Grafana dashboard of 15 panels; a compose file for a local Prometheus and Grafana; and a runbook with one section per alert), see [the day 28 notes](docs/day28_monitoring.md) and [the runbook](docs/day28_operations_runbook.md). `python tools/validate_monitoring.py --require-promql` parses every PromQL expression and compares each metric, label and `action` value with the 8.10 metrics page; `docker compose -f monitoring/compose.yaml config` expands the compose file. The thresholds are my own, because the docs give none. Nothing was run against a cluster, and no query was evaluated, no dashboard imported and no container started.

To open the day 27 security work (what the Java and Python settings now refuse and read: credentials over plain `http` to another machine, tenant ids of the wrong shape, secrets from `NAME_FILE`, an OAuth2 token on disk; and the access model of the order services as four roles with the permissions each needs), see [the day 27 notes](docs/day27_security.md). `python tools/camunda_security.py plan` prints the roles and why, and `python tools/camunda_security.py apply --assign order-worker=orders-worker --tenant acme --dry-run` shows the requests that would create them; it checks every process id against the models, because the cluster does not. The Java build could not download its dependencies when this day was written, so `mvn test` was not run and the notes say which Java classes were only compiled by hand. Nothing was run against a cluster.

To open the day 26 order cancellation and refund models (an order whose reserve and charge steps have compensation handlers, a cancel that arrives as a message while the order is being prepared, a refused payment and a failed shipment that each undo exactly what completed, and a refund process that escalates large refunds and hands a refused one to a person), see [the day 26 notes](docs/day26_cancellation_refund.md). `python tools/cancel_order.py cancel ORD-1001 --dry-run` shows the cancel message the script would correlate, `python tools/cancel_order.py refund PAY-1001-1 --order-id ORD-1001 --amount 700 --currency EUR --dry-run` shows a refund request, and `python tools/camunda_ops.py deploy --dry-run bpmn/day26_payment_refund.bpmn bpmn/day26_order_cancellation.bpmn` shows the deployment. The tests walk the models with a small stand-in that is not Camunda's engine. Nothing was run against a cluster.

To open the day 25 credit eligibility decision (a DMN model with a UNIQUE table of score bands, a FIRST table of 12 eligibility rules whose only approval needs every condition, a COLLECT table of review flags and a literal expression that builds the offer) and the process that calls it, see [the day 25 notes](docs/day25_credit_eligibility.md). `python tools/dmn_subset.py bpmn/day25_credit_eligibility.dmn creditOffer --vars-file tools/credit_applications.json:band-c` runs a decision in a small stand-in written for this repo (it is not Camunda's engine), `python tools/evaluate_decision.py creditOffer --application tools/credit_applications.json:band-c --dry-run` shows the request for a cluster, and `python tools/camunda_ops.py deploy --dry-run bpmn/day25_credit_eligibility.dmn bpmn/day25_credit_check.bpmn` shows the deployment. Nothing was run against a cluster.

To open the day 24 payment confirmation model (an event-based gateway that waits for a `payment-confirmed` message, a `payment-failed` message or a 30 minute timer, with the correlation key `= paymentId` and output mappings that keep a message from replacing the order's variables), see [the day 24 notes](docs/day24_payment_confirmation.md). `python tools/publish_payment_message.py confirmed PAY-1001-1 --provider-reference PSP-8841 --amount 99.90 --currency EUR --dry-run` shows the message the script would publish, and `python tools/camunda_ops.py deploy --dry-run bpmn/day24_payment_confirmation.bpmn` shows the deployment. Nothing was run against a cluster.

To open the day 23 batch models (a parallel multi-instance service task that verifies 100 customers, and a sequential twin with a completion condition that stops at the first customer that is not confirmed valid) and to generate their input, see [the day 23 notes](docs/day23_multi_instance_batch.md). `python tools/generate_verification_batch.py --output batch.json --expected expected.json` writes 100 requests, 15 of them with a defect, and `python tools/camunda_ops.py deploy --dry-run bpmn/day23_batch_customer_verification.bpmn bpmn/day23_batch_verification_fail_fast.bpmn` shows the deployment. Nothing was run against a cluster.

To open the day 22 onboarding models (a parent that calls the day 9 customer validation and a new identity verification process, an embedded subprocess, and event subprocesses for withdrawal, contact updates and a deadline), see [the day 22 notes](docs/day22_onboarding_subprocesses.md). `python tools/camunda_ops.py deploy --dry-run bpmn/day09_customer_validation.bpmn bpmn/day22_identity_verification.bpmn bpmn/day22_customer_onboarding.bpmn` shows the one deployment they need. Nothing was run against a cluster.

To build the Python application as a container and test it on a throwaway Camunda (the image, the compose file, the mocked and the opt-in engine tests), see [the day 21 notes](docs/day21_python_testing_and_deployment.md). The `python-docker` and `python-integration` jobs of GitHub Actions run them.

To run all three order workers in one Python program (`camunda30-order-app`, day 20: limits and secrets from the environment, job logs as text or JSON, an inventory that survives a restart, running jobs finish on SIGTERM), see [the day 20 notes](docs/day20_robust_order_processing.md). It needs a running cluster and the payment stub; its tests need neither.

To run the Python payment worker of day 19 (`camunda30-process-payment`: retries with back-off, the `PAYMENT_REJECTED` BPMN error, timeouts, same rules as the Java worker), see [the day 19 notes](docs/day19_python_payment_failures.md). It needs a running cluster and the payment stub (`tools/payment_stub.py`); its tests need neither, they run the real SDK and a scripted fake payment API on the loopback interface.

To run the customer verification API of day 18 (`camunda30-api`, FastAPI, on http://127.0.0.1:8000), see [the day 18 notes](docs/day18_fastapi_verification_api.md). Verifying a customer needs no cluster; starting the verification process does.

To run both Python order workers of day 17 on one event loop (`camunda30-order-workers`: customer validation and inventory), see [the day 17 notes](docs/day17_async_workers.md). Do not run it next to the Java application: each keeps its own stock.

To run the Python customer validation worker of day 16 (`camunda30-validate-customer`, same job type and rules as the Java worker), see [the day 16 notes](docs/day16_python_job_worker.md). It needs a running cluster; its tests run the real SDK against the stand-in server.

To connect a Python application to a cluster (day 15: the official `camunda-orchestration-sdk`, checked settings, a topology check), see [the day 15 notes](docs/day15_python_client.md). `python -m camunda30.connection_check` needs a running cluster; the tests do not, they run the real SDK against a stand-in HTTP server on the loopback interface.

To test and deploy the whole order flow of day 14 (the offline model walker, the Camunda Process Test classes that need Docker, the Docker image and the compose file for the worker), see [the day 14 notes](docs/day14_testing_and_deployment.md). `cd java && mvn -q -DskipTests package` builds `target/order-worker.jar`, `docker build -t order-worker java` builds the image, `cd java && mvn -Pintegration test -Dtest='*ProcessTest'` runs the engine tests (needs Docker). None of these ran where this was written; the `java`, `docker` and `process-tests` jobs of GitHub Actions are the check.

To try the concurrent inventory worker of day 13 (thirty orders at once, duplicates, the startup capacity check), see [the day 13 notes](docs/day13_order_concurrency.md).

To try the payment failure scenarios of day 12, see [the day 12 notes](docs/day12_payment_failures.md).

To try the day 11 payment worker with the local payment stub, see [the day 11 notes](docs/day11_payment_api.md). `python tools/payment_stub.py` starts the stub.

To run the day 10 Spring Boot worker against a cluster, see [the day 10 notes](docs/day10_spring_boot_worker.md). The plain Java worker from day 9 still works.

To run the day 9 customer validation worker against a cluster, see [the day 9 notes](docs/day09_customer_validation_worker.md).

To deploy the week 1 loan approval to a local cluster, see [the day 7 notes](docs/day07_deploy_and_troubleshoot.md). `python tools/camunda_ops.py deploy --dry-run` works without one.

## Progress

| Day | Topic | Status |
|----:|-------|:------:|
| 1 | [Intro, BPMN 2.0, process lifecycle](docs/day01_intro_and_lifecycle.md) | done |
| 2 | [Architecture: broker, gateway, Operate, Tasklist, Optimize, Connectors](docs/day02_architecture.md) | done |
| 3 | [BPMN fundamentals: first workflow (order intake)](docs/day03_first_workflow.md) | done |
| 4 | [Gateways: loan approval workflow](docs/day04_loan_approval.md) | done |
| 5 | [Events: payment timeout workflow](docs/day05_payment_timeout.md) | done |
| 6 | [Variables, FEEL, mappings: conditional routing](docs/day06_conditional_routing.md), [FEEL notes](docs/day06_feel_notes.md) | done |
| 7 | [Deployment, Operate, incidents: week 1 loan approval](docs/day07_deploy_and_troubleshoot.md), [runbook](docs/day07_troubleshooting_runbook.md) | done |
| 8 | [Java client and authentication](docs/day08_java_client.md) | done |
| 9 | [Java job workers: customer validation](docs/day09_customer_validation_worker.md) | done |
| 10 | [Spring Boot worker application](docs/day10_spring_boot_worker.md) | done |
| 11 | [Payment API integration](docs/day11_payment_api.md) | done |
| 12 | [Error handling, retries, BPMN errors](docs/day12_payment_failures.md) | done |
| 13 | [Concurrency, backpressure, idempotency: concurrent order worker](docs/day13_order_concurrency.md) | done |
| 14 | [Java testing and deployment: order fulfillment process, test ladder, Dockerfile](docs/day14_testing_and_deployment.md) | done |
| 15 | [Python client and authentication](docs/day15_python_client.md) | done |
| 16 | [Python job workers: customer validation](docs/day16_python_job_worker.md) | done |
| 17 | [asyncio workers: customer validation and inventory](docs/day17_async_workers.md) | done |
| 18 | [FastAPI customer verification API](docs/day18_fastapi_verification_api.md) | done |
| 19 | [Python payment failure handling: retries, BPMN errors, timeouts](docs/day19_python_payment_failures.md) | done |
| 20 | [Robust order processing: concurrency, idempotency, logging, configuration and secrets](docs/day20_robust_order_processing.md) | done |
| 21 | [Pytest, mocking, integration tests and Python deployment](docs/day21_python_testing_and_deployment.md) | done |
| 22 | [Call activities, embedded and event subprocesses: reusable customer onboarding](docs/day22_onboarding_subprocesses.md) | done |
| 23 | [Multi-instance: 100 customer verifications, parallel and sequential, completion conditions](docs/day23_multi_instance_batch.md) | done |
| 24 | [Message correlation: asynchronous payment confirmation, correlation keys, buffering, publish-message script](docs/day24_payment_confirmation.md) | done |
| 25 | [DMN decision tables, advanced FEEL, business rules: credit eligibility engine, hit policies, a stand-in decision engine](docs/day25_credit_eligibility.md) | done |
| 26 | [Compensation, errors, escalation, cancellation: order cancellation and refund, compensation and escalation rules in the validator, a stand-in walk](docs/day26_cancellation_refund.md) | done |
| 27 | [Security: secure settings for both tracks (plain http refused with credentials, tenants, secret files, no token on disk) and an RBAC and tenant setup tool for the order services](docs/day27_security.md) | done |
| 28 | [Operations: metrics, alerts, logs and a monitoring dashboard for the order services (Prometheus rules, Grafana dashboard, a checker for both)](docs/day28_monitoring.md), [runbook](docs/day28_operations_runbook.md) | done |
| 29 | [Production deployment: Kubernetes manifests, Helm values and a Compose file for the order services, sizing of partitions and workers, CI/CD notes (a checker and a sizing tool)](docs/day29_production_deployment.md) | done |
| 30 | Final project and AI agent orchestration | |
