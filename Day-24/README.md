# Day 24: message correlation, an asynchronous payment confirmation

Snapshot of the day 24 work. The cumulative copies live in `bpmn/`, `docs/`, `docs/diagrams/`, `tools/` and `tests/`. The model is new (`payment-confirmation`); it shares job types with the day 5 model (`request-payment`, `cancel-order`), which is copied in unchanged so the folder stands alone and its tests can compare message names and job types. The BPMN validator, the FEEL stand-in and the day 7 client (`camunda_ops.py`, which the script uses) are copied from `tools/`. The day 24 changes to the validator are described below.

Full notes, including what was and was not verified, live once, in [docs/day24_payment_confirmation.md](../docs/day24_payment_confirmation.md); this folder holds no second copy.

## What was built

- `day24_payment_confirmation.bpmn`: after a payment was requested at an outside provider, an event-based gateway waits for whichever comes first: the message `payment-confirmed`, the message `payment-failed` (both correlated on `= paymentId`), or a 30 minute timer. A confirmation is checked against the amount and currency that were asked for; a failure or the timer cancels the order. Both message events map only the variables they expect, so a message cannot replace the order's own variables.
- `publish_payment_message.py`: starts an instance and publishes the two messages through the Orchestration Cluster REST API (`POST /messages/publication`, or `/messages/correlation` with `--correlate`). Defaults: a one hour time to live, so an answer that comes early is kept, and the provider's reference as the message id, so a redelivered web hook is the same message. `--dry-run` shows the request and sends nothing.
- `validate_bpmn.py`: two new rules. A correlation key of a catch event is an expression (starts with `=`); a message start event needs a named message, and a process may not have two message start events with the same name.
- `camunda_ops.py`, `feel_subset.py`: copies, unchanged this day.
- `day05_payment_timeout.bpmn`: the day 5 model, copied unchanged; the tests keep the message names of the two models apart.
- `diagrams/`: the model rendered with bpmn-js 18.33.1 in headless Chromium.
- `tests/test_payment_confirmation.py`: the validator rules with small broken models, the structure of the model, the contract between the script and the model, the script (a fake client and a loopback HTTP server), and a walk through message correlation with a broker written for the tests. The broker is not Camunda.

## How to open or run it

- Open `day24_payment_confirmation.bpmn` in Camunda Modeler.
- Without a cluster, from inside this folder: `python validate_bpmn.py *.bpmn`, `python -m pytest -q` (needs pytest), and for example `python publish_payment_message.py confirmed PAY-1001-1 --provider-reference PSP-8841 --amount 99.90 --currency EUR --dry-run`.
- With a cluster, deploy the model, start an instance with `publish_payment_message.py start`, then publish `confirmed` or `failed` with the same payment id. The commands are in the notes. **Documented, not executed.**
- Nothing here was run against a live cluster. The target is Camunda 8.10, and no build was used.

## What I learned

- A message and a subscription are matched on name and correlation key. The key of the subscription is evaluated once, when the instance enters the catch event; the message can come before or after, and its time to live decides whether an early one is kept.
- The key should name one interaction: one per payment attempt, not one per order, or two instances waiting at once make the choice of receiver arbitrary.
- By default every variable of a message is merged into the process instance. An output mapping on the catch event is how the model decides what it accepts.
- Publishing is fire and forget; only the correlation endpoint says whether an instance took the message, and it does not buffer.
- Events come in through subscriptions and go out through jobs: a message throw event is a job, not a message.

## Not verified yet

Everything that needs the engine: deploying the model; the output mapping on a message catch event behind an event-based gateway; the buffer finding an early message at the gateway; the message id check, and whether a correlated message stays buffered; the HTTP status of a duplicate message id; the 404 of `--correlate`; which of two buffered messages the gateway takes; the FEEL in Camunda's own engine; opening the model in Camunda Modeler. The details are in the notes.
