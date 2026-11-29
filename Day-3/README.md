# Day 3: BPMN fundamentals and the first workflow

Snapshot of the day 3 work. The cumulative copies live in `bpmn/`, `docs/` and `docs/diagrams/`. This is a new, independent model, so nothing from day 1 or 2 is carried over.

## What was built

- `day03_first_workflow.bpmn`: the order intake process (`order-intake`). A none start event, a service task `Check order data` (job type `check-order-data`, 3 retries), a Camunda user task `Review order` (candidate group `order-reviewers`), a service task `Send confirmation` (job type `send-order-confirmation`) and a none end event, joined by four sequence flows. It includes diagram information, so it opens in a modeler.
- `day03_first_workflow.md`: the notes. How a token travels through the model, the XML that is Camunda specific, service task vs user task, what the docs say about start and end events, questions answered, what is not verified, and sources.
- `diagrams/day03_first_workflow.png`: the model rendered with bpmn-js 18.33.1 in headless Chromium.
- `tests/test_day03_first_workflow.py` (repo-wide tests folder): checks the flow order, job types, the user task extension, the diagram geometry and that this folder matches the cumulative files.

## How to open or run it

- Open `day03_first_workflow.bpmn` in Camunda Modeler and click each task to see its properties.
- Running it needs a cluster, two job workers and a person for the user task. Deploying is day 7, workers are day 9. Nothing here was run against a live cluster.
- From the repo root: `python tools/validate_bpmn.py` and `pytest -q`.

## What I learned

- A service task is code on the other side of a job. A user task is a person (or an application) on the other side of a user task instance.
- `<zeebe:userTask />` is what makes it a Camunda user task. Without it the task falls back to the deprecated job worker variant.
- The docs say candidate groups are not used by current Tasklist releases for visibility, so authorizations decide who sees a task. Check this on day 7.
- A process may have one none start event and many none end events. An activity with no outgoing flow behaves like it ends in a none end event.

## Not verified yet

- Opening the file in Camunda Modeler itself (bpmn-js drew it without warnings, which is not the same thing).
- Whether Modeler wants `modeler:executionPlatform` attributes. I left them out because I could not confirm the 8.10 value.
- Whether a user task without a form can be completed in Tasklist.

No build was used. The 8.10 docs mention alpha builds; I will name the build on day 7 when something is deployed.
