# Day 25: DMN decision tables, advanced FEEL, a credit eligibility engine

Snapshot of the day 25 work. The cumulative copies live in `bpmn/`, `docs/`, `docs/diagrams/`, `tools/` and `tests/`. Both models are new: the decision model `creditEligibility` and the process `credit-check` that calls its `creditOffer` decision. Nothing from an earlier day is carried over except the shared tools: the BPMN validator and the FEEL stand-in (both grew today, see below) and the day 7 client (`camunda_ops.py`, which the REST script uses) are copied from `tools/`.

Full notes, including what was and was not verified, live once, in [docs/day25_credit_eligibility.md](../docs/day25_credit_eligibility.md); this folder holds no second copy. The score bands and limits in the model are made up for the exercise and are not lending policy.

## What was built

- `day25_credit_eligibility.dmn`: a DMN 1.3 model with diagram information. Seven input data elements feed five decisions: `riskBand` (a UNIQUE table of score bands, with an `INVALID` band for scores off the scale), `debtToIncome` (a literal expression, null when income is missing), `eligibility` (a FIRST table of 12 rules; the only approval is rule 9, which asks for every condition, and the last rule sends everything else to a person), `reviewFlags` (a COLLECT table that lists what a person should look at) and `creditOffer` (a literal expression with `if`, `min`, `floor`, `count` and context literals that gives the process one value).
- `day25_credit_check.bpmn`: a business rule task calls `creditOffer` (binding `deployment`, result variable `offer`), an exclusive gateway routes on `offer.decision` and `offer.needsReview`, and the default flow goes to a user task for the group `credit-underwriters`.
- `dmn_subset.py`: a small stand-in for a decision engine, written for this repo from the 8.10 pages. It is not Camunda's engine.
- `validate_dmn.py`: structural checks for a DMN file, including the diagram information the Modeler needs.
- `evaluate_decision.py`: calls the REST endpoint that evaluates a decision. `--dry-run` shows the request and sends nothing.
- `credit_applications.json`: 11 named sample applications, each with the answer I expect.
- `validate_bpmn.py`, `feel_subset.py`, `camunda_ops.py`: copies. The validator learned rules for business rule tasks today, and the FEEL stand-in learned `floor`, `min` and `max`.
- `diagrams/`: the decision requirements diagram, the eligibility table and the process, rendered with dmn-js 18.2.0 and bpmn-js 18.33.1 in headless Chromium.
- `tests/test_credit_eligibility.py`: the unary test forms and the hit policies on small tables, the validator rules with small broken models, every rule of the eligibility table, the boundaries, the ordering, missing inputs, a seeded random sweep, the sample applications, the contract between the process and the decision, and the REST script (a fake client and a loopback HTTP server).

## How to open or run it

- Open `day25_credit_eligibility.dmn` and `day25_credit_check.bpmn` in Camunda Modeler.
- Without a cluster, from inside this folder: `python validate_dmn.py *.dmn`, `python validate_bpmn.py *.bpmn`, `python -m pytest -q` (needs pytest), `python dmn_subset.py day25_credit_eligibility.dmn creditOffer --vars-file credit_applications.json:band-c`, and `python evaluate_decision.py creditOffer --application credit_applications.json:band-c --dry-run`.
- With a cluster, deploy both files in one call (`python camunda_ops.py deploy day25_credit_eligibility.dmn day25_credit_check.bpmn`), evaluate the decision with `evaluate_decision.py`, start a `credit-check` instance, and compare each sample with its expected answer. The commands are in the notes. **Documented, not executed.**
- Nothing here was run against a live cluster, and the decisions were not run in Camunda's engine. The target is Camunda 8.10 and no build was used.

## What I learned

- The hit policy is a design decision: UNIQUE says an overlap is a bug, FIRST says the order is the logic, COLLECT says every match counts.
- A table that lists only the bad cases approves by omission, because a null never fits a rule. Make the approval the rule that needs everything, and end the table with a catch-all that hands over to a person.
- Boundaries are where the policy lives: test each side of every edge, and sweep a range that must be a partition.
- A decision id is part of its interface: no dashes, so a dependent decision can read it.
- A business rule task lets the process stay about the flow while the numbers live in a table people can read and change.

## Not verified yet

Everything that needs the engine: deploying the files; whether Camunda's own engine agrees with the stand-in on every sample; what it does when no UNIQUE or FIRST rule fits, with a missing input variable, with a null in `min` or `max` and with a wrong type; decimal arithmetic (the stand-in uses floats); `deployment` binding for files deployed apart; the evaluation endpoint's permission and its failure message in a non-error answer; opening the models in Camunda Modeler. The details are in the notes.
