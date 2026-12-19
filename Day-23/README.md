# Day 23: multi-instance activities, a batch of 100 customer verifications

Snapshot of the day 23 work. The cumulative copies live in `bpmn/`, `docs/`, `docs/diagrams/`, `tools/` and `tests/`. The two models are new (`batch-customer-verification`, `batch-verification-fail-fast`) and share only a job type with the day 9 model (`validate-customer`), which is copied in unchanged so the folder stands alone and its tests can read the contract. The BPMN validator, the FEEL stand-in and the day 16 Python customer rules are copied from `tools/` and `python/src/camunda30/` because the tests use them. The day 23 changes to the validator and the stand-in are described below.

Full notes, including what was and was not verified, live once, in [docs/day23_multi_instance_batch.md](../docs/day23_multi_instance_batch.md); this folder holds no second copy.

## What was built

- `day23_batch_customer_verification.bpmn`: a **parallel** multi-instance service task `validate-customer` over `requests`, one local `customer` per instance, one `verdict` per instance collected into `results`, then a gateway on whether anything is not confirmed valid.
- `day23_batch_verification_fail_fast.bpmn`: the same task **sequential**, with the completion condition `= verdict.valid != true`, so a batch stops at the first customer that is not confirmed valid.
- `generate_verification_batch.py`: the input generator. 100 requests by default, 15 with a defect, the same bytes for the same seed, a size guard (`--max-bytes`, default 1,000,000, the 8.10 docs' target for variables), and `--expected` to write down which requests the workers should reject and why.
- `sample_batch_100.json` and `sample_expected_100.json`: what the generator writes with its defaults (about 20 KB).
- `validate_bpmn.py`: a multi-instance rule group (activities only, `inputCollection` as an expression, legal variable names, the output pair, a completion condition as an expression, and the sequential `numberOfInstances` trap).
- `feel_subset.py`: the FEEL stand-in now understands list and context literals, filters with `item`, a literal index and `count`, which the gateway condition and the verdict need.
- `customer_validation.py`: the day 16 Python rules, used by the tests to check the generator's expectations and to play the worker.
- `diagrams/`: both models rendered with bpmn-js 18.33.1 in headless Chromium.
- `tests/test_batch_verification.py`: the validator rules with small broken models, the structure of the models, the generator, and a stand-in walk through the multi-instance body. The walk is not the Camunda engine.

## How to open or run it

- Open the two `.bpmn` files in Camunda Modeler.
- Without a cluster, from inside this folder: `python validate_bpmn.py *.bpmn`, `python -m pytest -q` (needs pytest; one test skips itself because the Java source is not in this folder), and `python generate_verification_batch.py --output batch.json --expected expected.json`.
- With a cluster, deploy the two models (the day 9 model is not needed, only its job type), run the day 9, 10 or 16 worker, then start `batch-customer-verification` with `batch.json` as the variables. The commands, written for the repo root, are in the notes. **Documented, not executed.**
- Nothing here was run against a live cluster. The target is Camunda 8.10, and no build was used.

## What I learned

- A multi-instance activity is a body that holds the instances plus the repeated inner activity. The output collects in the body and keeps the order of the input, however the instances finish.
- In a parallel loop, the shared variable scope is the danger: a worker's result lands in the process instance by default, so a hundred instances overwrite each other. One local variable in (input mapping) and one mapped result out (output mapping into the output element variable) avoids it.
- A completion condition is evaluated every time an instance completes, and it only saves work in a sequential loop. In a sequential loop `numberOfInstances` is the number of the current instance, so a ratio against it is true after the first one.
- An interrupting boundary event on the loop discards the partial output.

## Not verified yet

Everything that needs the engine: deploying the models, 100 jobs created at once and how the worker takes them, the output mapping updating the instance-local `verdict`, the order and null filling of the output collection, the completion condition reading `verdict`, what the output collection holds for the instances a completion condition ended, an incident in one instance while the others finish, and the FEEL expressions in Camunda's own engine. Also opening the models in Camunda Modeler itself. The details are in the notes.
