# Day 4: gateways and the loan approval workflow

Snapshot of the day 4 work. The cumulative copies live in `bpmn/`, `docs/` and `docs/diagrams/`. This is a new, independent model, so nothing from days 1 to 3 is carried over.

## What was built

- `day04_loan_approval.bpmn`: the loan approval process (`loan-approval`), with 24 elements and 27 sequence flows. It uses all four gateway types:
  - **parallel:** credit score and identity checks run side by side, then join;
  - **inclusive:** collateral and income checks, any combination or none, with a default flow straight to the join;
  - **exclusive:** a risk route (reject, auto-approve, or underwriter review, with the underwriter review as default), the underwriter's decision, and a merge;
  - **event-based:** after the offer, wait for an accept message, a decline message or a 14 day timer.

  It has six service tasks, one Camunda user task (candidate group `underwriters`), two messages correlated on `applicationId`, five end events with different outcomes, and diagram information, so it opens in a modeler.
- `day04_loan_approval.md`: the notes. What each gateway type does according to the 8.10 docs, the conditions and why they are written that way, the variable contract, why an event-based gateway fits the offer step, questions answered, what is not verified, and sources.
- `diagrams/day04_loan_approval.png`: the model rendered with bpmn-js 18.33.1 in headless Chromium.
- Repo-wide changes: `tools/validate_bpmn.py` now also checks default flows, event-based gateways and message correlation keys (tests in `tests/test_validate_bpmn.py`), and `tests/test_day04_loan_approval.py` covers the model, its routing rules, its diagram and this folder.

## How to open or run it

- Open `day04_loan_approval.bpmn` in Camunda Modeler. Click a gateway to see its default flow, and a catch event to see its message name or timer.
- Running it needs a cluster, workers for six job types, a person for the review task and something that publishes the offer messages. Deploying is day 7, workers day 9, messages day 24. Nothing here was run against a live cluster.
- From the repo root: `python tools/validate_bpmn.py` and `pytest -q`.

## What I learned

- Exclusive picks one flow, and needs a default flow or the engine raises an incident when nothing matches. Inclusive picks every flow that matches, and its join waits only for the flows that were actually started.
- An event-based gateway is for decisions made by the outside world (a message, a timer), not by data already in the instance.
- Writing mutually exclusive conditions means the order of flows in the XML cannot change the outcome.
- A default flow from an inclusive split straight to its join means "no extra work" without a placeholder task.

## Not verified yet

- Opening the file in Camunda Modeler itself, and any behaviour that needs the engine: deployment, the inclusive join, message correlation and the timer.
- What a gateway condition does when a variable is missing.
- The routing tests use a small Python stand-in for the FEEL subset used here, not Camunda's FEEL engine.

No build was used. The 8.10 docs mention alpha builds; I will name the build on day 7 when something is deployed.
