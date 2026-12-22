# Day 26: compensation, error propagation, escalation, cancellation: an order that can be cancelled and refunded

Snapshot of the day 26 work. The cumulative copies live in `bpmn/`, `docs/`, `docs/diagrams/`, `tools/` and `tests/`. Both models are new: the order process `order-with-cancellation` and the refund process `payment-refund` that it calls as a compensation handler. Nothing from an earlier day is carried over except what the tests cross-check and the shared tools: the day 5 and day 14 models (the day 14 model is where the charge step's job type and error code come from), the BPMN validator (which grew today, see below), the FEEL stand-in, the day 7 client (`camunda_ops.py`) and the day 24 message helper (`publish_payment_message.py`) are copied from `bpmn/` and `tools/`.

Full notes, including what was and was not verified, live once, in [docs/day26_cancellation_refund.md](../docs/day26_cancellation_refund.md); this folder holds no second copy. The finance limit of 500 in the refund model is made up for the exercise.

## What was built

- `day26_order_cancellation.bpmn`: an embedded subprocess "Prepare order" (reserve the stock, charge the payment, pack the order) is the window in which the customer can cancel. Compensation boundary events on the reserve and charge tasks point, by association, at their handlers (`release-inventory`, and a call activity that starts the refund process). A refused payment and a cancel (an interrupting event subprocess, message `order-cancel-requested`, key `= orderId`) each throw compensation from inside the subprocess and leave it with an error end event that the subprocess's boundary events catch. A failed shipment throws compensation from the process scope, which reaches into the completed subprocess.
- `day26_payment_refund.bpmn`: an embedded subprocess "Issue the refund" with a gateway on `= refundAmount > 500`. A large refund throws the escalation `LARGE_REFUND`, caught by a non-interrupting boundary event that tells finance while the refund goes on. A refused refund (`REFUND_REJECTED`) goes to the user task "Refund by hand" for `finance-operations`.
- `cancel_order.py`: starts an order, asks it to cancel (correlates the message, exit code 2 when nobody was waiting), starts a refund on its own, and terminates an instance the hard way (needs `--yes`, and compensates nothing). All commands take `--dry-run`.
- `validate_bpmn.py`: a copy. It learned the compensation rules (one association from each compensation boundary event to a handler, no flows on handlers, one boundary event per activity, a valid `activityRef`, no broadcast into an empty scope), the escalation rule (every static throw has a catcher in the same process) and a stricter rule (a compensation throw event needs an outgoing flow).
- `feel_subset.py`, `camunda_ops.py`, `publish_payment_message.py`: copies, unchanged today.
- `day05_payment_timeout.bpmn`, `day14_order_fulfillment.bpmn`: copies, kept so the tests can cross-check the message name and the charge step.
- `diagrams/`: both processes, rendered with bpmn-js 18.33.1 in headless Chromium.
- `tests/test_cancellation_refund.py`: the validator rules with small broken models, the contract between the models and the script, the script (a fake client and a loopback HTTP server), and a stand-in walk through compensation, errors and escalation that is **not** Camunda's engine.

## How to open or run it

- Open `day26_order_cancellation.bpmn` and `day26_payment_refund.bpmn` in Camunda Modeler.
- Without a cluster, from inside this folder: `python validate_bpmn.py *.bpmn`, `python -m pytest -q` (needs pytest), `python cancel_order.py cancel ORD-1001 --dry-run`, and `python cancel_order.py refund PAY-1001-1 --order-id ORD-1001 --amount 700 --currency EUR --dry-run`.
- With a cluster, deploy both files in one call (`python camunda_ops.py deploy day26_payment_refund.bpmn day26_order_cancellation.bpmn`), start an order with `cancel_order.py start`, stand in for the workers with `camunda_ops.py activate` and `complete-job`, and try a cancel, a refused payment and a failed shipment. The commands are in the notes. **Documented, not executed.**
- Nothing here was run against a live cluster, and the compensation was not run in Camunda's engine. The target is Camunda 8.10 and no build was used.

## What I learned

- Compensation undoes work that **completed**. It is not a rollback of work in flight, and it is not what a hard cancel of the instance does.
- Where compensation is thrown decides what it reaches: from inside the scope about to be left it sees the completed siblings, from outside a terminated scope it sees none.
- An error stops a path and must be caught, an escalation lets the path go on and does nothing when nobody listens, compensation undoes. The silent one needs a static check.
- A compensation handler can be a process, which makes the undo reusable and testable, but the undo itself cannot be undone and its errors do not travel back.
- The model itself says when an order may be cancelled: the subprocess is the window.

## Not verified yet

Everything that needs the engine: deploying the files; whether Camunda's engine agrees with the stand-in walk; what happens when a cancel arrives while the compensation runs; whether an escalation crosses a call activity; what a failing call activity handler does; the answer of the correlation endpoint for an unknown key; the cancellation endpoint's 409 and 504 cases; opening the models in Camunda Modeler. Known gaps by design: a payment that is in flight when the cancel arrives is not refunded, and handlers must be idempotent. The details are in the notes.
