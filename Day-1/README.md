# Day 1: Camunda 8.10, BPMN 2.0 and the process lifecycle

Snapshot of the day 1 work. The cumulative copies live in `bpmn/` and `docs/`; the validator and its tests are repo-wide, in `tools/` and `tests/`.

## What was built

- `day01_intro_and_lifecycle.md`: what Camunda 8 does, BPMN in one page, the lifecycle of a process instance, Camunda 7 vs 8, key terms and the seven questions to answer by day 7.
- `day01_hello.bpmn`: a start event, a service task with job type `say-hello`, and an end event. It includes diagram information, so it opens in Camunda Modeler.
- A structural BPMN validator (`tools/validate_bpmn.py`) with tests (`tests/test_validate_bpmn.py`). From day 2 it also checks the `Day-*` folders.

## How to open or run it

- Open `day01_hello.bpmn` in Camunda Modeler. Deploying and running it needs a cluster and a worker for `say-hello`; deploying comes on day 7 and job workers on day 9. Nothing here was run against a live cluster.
- From the repo root: `python tools/validate_bpmn.py` and `pytest -q`.

## What I learned

- A model is a definition. The engine runs instances of it, and a token marks where each instance is.
- Job workers run outside the engine and pull jobs, unlike Camunda 7 delegates.
- The validator only checks structure. Deploying is the real test.

Sources are listed at the end of `day01_intro_and_lifecycle.md`.
