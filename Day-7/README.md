# Day 7: deploying, running and troubleshooting the week 1 loan approval

Snapshot of the day 7 work. The cumulative copies live in `bpmn/`, `docs/`, `docs/diagrams/`, `tools/` and `tests/`. The model is new (`loan-approval-week1`). The code carries on from day 6: `feel_subset.py` and its tests are copied forward, and the BPMN validator comes along because the new script uses it.

## What was built

- `day07_loan_approval_week1.bpmn`: the week 1 deliverable, with 29 elements and 28 sequence flows. Parallel credit and identity checks, a FEEL risk band, routing to rejection, a direct offer or an underwriter, a review with a reminder timer and a deadline timer, an offer answered by message or expiring, and a payout with a business error path.
- `camunda_ops.py`: a deploy and troubleshooting script for the Camunda 8.10 Orchestration Cluster REST API, standard library only: deploy, start, search instances, incidents, jobs and user tasks, work on jobs by hand, set variables, resolve incidents, publish messages, cancel.
- `day07_deploy_and_troubleshoot.md`: the model, deployments and versions, how to run it, questions answered, what is not verified, sources.
- `day07_troubleshooting_runbook.md`: what to check, eight failure cases with commands, the same steps in Operate, retry behaviour.
- `.env.example`: the settings the script reads. No secrets are committed.
- `diagrams/day07_loan_approval_week1.png`: the model rendered with bpmn-js 18.33.1 in headless Chromium.
- `tests/`: the script against a fake local HTTP server, and the FEEL stand-in's tests.

## How to open or run it

- Open `day07_loan_approval_week1.bpmn` in Camunda Modeler.
- Without a cluster, from inside this folder: `python validate_bpmn.py day07_loan_approval_week1.bpmn`, `python camunda_ops.py deploy --dry-run`, and `python -m pytest -q` (needs pytest).
- With a cluster: follow the notes. Their commands are written for the repo root; inside this folder use `python camunda_ops.py` in place of `python tools/camunda_ops.py`.
- Nothing here was run against a live cluster. The target is Camunda 8.10.x, and no build was used.

## What I learned

- Troubleshooting starts with what the instance is waiting for. A job without a worker, an open user task and an unmatched message raise no incident.
- Resolving a job incident through the API means giving the job retries and then resolving. Neither step proves the cause is gone.
- Leaving the default flow off a decision gateway turns a missing decision into an incident instead of a silent rejection.
- Timer expressions are read when the element is activated, so `get or else` with a start variable is a simple way to shorten timers for a try-out.
- Message time-to-live is in milliseconds and defaults to 0.

## Not verified yet

Everything that needs the engine: deployment, timers, messages, jobs, incidents, the error boundary event, Operate, and the Camunda 8 Run steps. Also opening the model in Camunda Modeler itself. The details are in the notes.
