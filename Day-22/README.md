# Day 22: reusable customer onboarding with call activities and subprocesses

Snapshot of the day 22 work. The cumulative copies live in `bpmn/`, `docs/`, `docs/diagrams/`, `tools/` and `tests/`. The models are new (`customer-onboarding`, `identity-verification`) and call the day 9 model (`customer-validation`), which is copied in unchanged so the folder stands alone. The BPMN validator and the FEEL stand-in are copied from `tools/` because the tests use them. The day 22 validator changes are described below.

Full notes, including what was and was not verified: [day22_onboarding_subprocesses.md](day22_onboarding_subprocesses.md).

## What was built

- `day22_customer_onboarding.bpmn`: the parent. Call activities for "Validate customer" and "Verify identity", a decision on the result, an embedded subprocess "Open account" with a local error event subprocess, and three process-level event subprocesses: withdrawal (message, interrupting), contact details update (message, non-interrupting) and a 72 hour deadline (timer, interrupting).
- `day22_identity_verification.bpmn`: the reusable child. One job, then "Identity verified" or an error end event with the code `IDENTITY_REJECTED`, which the parent catches on its call activity.
- `day09_customer_validation.bpmn`: the day 9 process, called as it is.
- `diagrams/`: both new models rendered with bpmn-js 18.33.1 in headless Chromium.
- `validate_bpmn.py`: five new rule groups for call activities, call targets, embedded subprocess start events, event subprocesses and message start events of event subprocesses.
- `tests/test_onboarding_models.py`: the new validator rules, the structure of the models, the diagram information, and a stand-in walk through parent and child. The stand-in is not the Camunda engine.

## How to open or run it

- Open the three `.bpmn` files in Camunda Modeler.
- Without a cluster, from inside this folder: `python validate_bpmn.py *.bpmn` and `python -m pytest -q` (needs pytest).
- With a cluster, deploy the three models in **one** deployment (the identity call uses the `deployment` binding) and start `customer-onboarding` with a `customer` object and a `documentType`. The commands, written for the repo root, are in the notes. **Documented, not executed.**
- Nothing here was run against a live cluster. The target is Camunda 8.10, and no build was used.

## What I learned

- A call activity starts a second process instance. What goes in and what comes back is decided by mappings and two switches, and narrowing both is clearer than the defaults.
- An event subprocess is a boundary event that sits inside the scope, so it can watch every step and read the scope's local variables.
- An error can cross a call activity from the called process to a boundary event on the caller (per the 8.10 error events page). For escalation across the same boundary the page says nothing, so I did not rely on it.
- Interrupting or not is the real design choice: a withdrawal stops everything, a contact update stops nothing.

## Not verified yet

Everything that needs the engine: the `deployment` binding, the child's variables coming back, the error crossing the call, an interrupting event subprocess ending a running call activity and its child, the 72 hour timer, message correlation into an event subprocess, and the embedded subprocess completing after its error event subprocess. Also opening the models in Camunda Modeler itself. The details are in the notes.
