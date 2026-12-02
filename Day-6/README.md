# Day 6: variables, FEEL, mappings and conditional routing

Snapshot of the day 6 work. The cumulative copies live in `bpmn/`, `docs/`, `docs/diagrams/`, `tools/` and `tests/`. This is a new, independent model, so nothing from days 1 to 5 is carried over.

## What was built

- `day06_conditional_routing.bpmn`: a loan application routing process (`conditional-routing`) with 12 elements and 11 sequence flows. A credit check service task (three input mappings, two output mappings), a script task that turns the score into a risk band with a FEEL expression, and an exclusive gateway with three prioritised conditions and a default flow that leads to one of four outcomes: declined, senior review, approved automatically, standard review. It has diagram information, so it opens in a modeler.
- `day06_conditional_routing.md`: the notes on the model. The routing rules and why they are written as they are, every mapping, the variable contract, how a missing or wrong-typed variable behaves, questions answered, what is not verified, and sources.
- `day06_feel_notes.md`: my FEEL and variables reference. Expressions and static values, scopes and propagation, mappings, data types, null and three-valued logic, conditions.
- `diagrams/day06_conditional_routing.png`: the model rendered with bpmn-js 18.33.1 in headless Chromium.
- `feel_subset.py` and `tests/test_feel_subset.py`: a small stand-in for FEEL and for variable scopes and mappings, with 65 tests written from examples on the 8.10 docs pages. It is not Camunda's engine.
- Repo-wide changes: `tools/validate_bpmn.py` now also checks that conditions are expressions, that mapping targets are legal variable names and that script tasks are complete. `tests/test_day06_conditional_routing.py` covers the model, its routing table, its diagram and this folder.

## How to open or run it

- Open `day06_conditional_routing.bpmn` in Camunda Modeler. Click the credit check task and look at its input and output mappings, the gateway for its default flow, and the script task for its expression.
- Running it needs a cluster, a worker for three job types and people for two review tasks. Deploying is day 7, workers day 9. Nothing here was run against a live cluster.
- From the repo root: `python tools/validate_bpmn.py` and `pytest -q`.
- From inside this folder: `python -m pytest -q tests` runs the stand-in's own tests.

## What I learned

- A missing variable is `null`. Equality against `null` is always true or false, but `<`, `>` and friends give `null`, and a condition that is `null` raises an incident. So conditions that read optional data need a guard.
- In `and` and `or`, one decisive term settles the result even if another is `null`. `if` takes its `else` branch for anything but `true`, so the `else` is the place for "I could not tell".
- An input mapping makes a local variable, an output mapping decides what gets merged, and with an output mapping everything unmapped in the job result is dropped.
- A local variable blocks later writes of the same name, so locals get names that differ from process variables.
- With exclusive gateways, the order of the flows in the XML is a priority list, which is useful when the order is the business rule.
