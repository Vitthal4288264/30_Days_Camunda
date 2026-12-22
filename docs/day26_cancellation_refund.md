# Day 26: compensation, error propagation, escalation and cancellation: an order that can be cancelled and refunded

**Plan topic:** compensation, transaction patterns, error propagation, escalation, cancellation.
**Assignment:** implement order cancellation and refund. **Committed:** a cancellation and refund model.
**Models:** `bpmn/day26_order_cancellation.bpmn` (process id `order-with-cancellation`) and `bpmn/day26_payment_refund.bpmn` (process id `payment-refund`, called by the first as a compensation handler). **Script:** `tools/cancel_order.py`. **Validator:** `tools/validate_bpmn.py` learned the compensation and escalation rules.

**Docs read:** the pages under Sources, read on 2026-12-23 (Asia/Kolkata). Each one begins with "Version: 8.10". Nothing was deployed, so no build is targeted; I did not check which patch or alpha build the 8.10 pages track.

**The numbers in the model are made up.** The finance limit of 500 above which a refund is escalated is a value I chose to have something to test. It is not a policy.

**Verification, plainly:**

- Both models pass `tools/validate_bpmn.py`, which learned two rule groups today (compensation, escalation) and one stricter rule (a compensation throw event must have an outgoing flow). 89 tests in `tests/test_day26_cancellation_refund.py` pass, 30 more in `tests/test_day26_repo.py` check the notes, the pictures and the snapshot, one existing test in `tests/test_validate_bpmn.py` and the snapshot checks in `tests/test_day25_repo.py` had to change because the validator grew (explained at the end), and the whole suite is 1,238 tests. The same 89 run from inside the `Day-26` folder.
- Both models import into `bpmn-moddle` 10.4.0 with `zeebe-bpmn-moddle` 2.1.0 without warnings, where the called element and the job types read back as real Zeebe properties. Both render without warnings in bpmn-js 18.33.1 (the pictures below, which I looked at). That is not Camunda Modeler.
- **Nothing was run against a Camunda cluster, and nothing ran in Camunda's engine.** The tests contain a stand-in, `Walk`, that moves a token through the models by the rules of the 8.10 pages as I read them (compensation, error propagation, escalation, interrupting event subprocess, call activity). **It is not the engine.** Where the pages are silent I wrote "my reading". A passing test shows that the models do what these notes say, not that a cluster agrees.
- The script was run with `--dry-run`, with a fake client and against a fake HTTP server on the loopback interface. That shows what it sends and says nothing about how a cluster answers.
- **Mutation check:** I broke the models, the script and the validator 16 ways, restored the files each time, and ran the tests of the day. Each change made at least one test fail (see the section near the end).

## What I built

An order is prepared (the stock is reserved, the payment is charged, the order is packed) and then handed to a carrier. Until the order is prepared the customer can cancel it. A cancellation, a refused payment and a failed shipment each end in a different state, and each one undoes exactly the steps that had completed.

![The order with cancellation and refund process rendered with bpmn-js](diagrams/day26_order_cancellation.png)

### The order process

- **"Prepare order (the customer can still cancel)"** is an embedded subprocess, and it is the *window* in which a cancellation is possible. It holds three tasks in a row: "Reserve inventory" (job `reserve-inventory`), "Charge payment" (job `process-payment`, the same job type and error code as the day 14 order model) and "Pack order" (job `pack-order`).
- **Compensation boundary events** are attached to the reserve and charge tasks. Each is joined by an association (not a sequence flow) to its handler, an activity marked `isForCompensation="true"`: "Release inventory" (job `release-inventory`) for the reservation, and the call activity "Refund payment" for the charge. Packing has no handler: nothing to give back in this model.
- **A refused payment.** "Charge payment" has an error boundary event for `PAYMENT_REJECTED`. It leads to a compensation throw event "Undo completed steps" and then to an error end event that throws `ORDER_REJECTED`. The subprocess has an error boundary event for `ORDER_REJECTED`, which leads to "Tell the customer the payment failed" and the end "Order rejected".
- **A cancellation.** The subprocess contains an event subprocess "Customer cancels" with an interrupting message start event, message name `order-cancel-requested`, correlation key `= orderId`. It runs "Record cancellation" (job `record-cancellation`), then a compensation throw event, then an error end event that throws `ORDER_CANCELLED`. The subprocess has an error boundary event for that code, which leads to "Confirm cancellation to the customer" and the end "Order cancelled".
- **A failed shipment.** After the subprocess, "Hand over to carrier" (job `ship-order`) has an error boundary event for `SHIPMENT_FAILED`. It leads to a compensation throw event in the *process* scope, which reaches into the already completed subprocess and undoes the reservation and the charge, then to "Tell the customer the shipment failed" and the end "Order failed and refunded". The normal path ends in "Order shipped".

Every end event has a different name, so Operate's history shows how an instance ended.

### The refund process

![The payment refund process rendered with bpmn-js](diagrams/day26_payment_refund.png)

`payment-refund` is the reusable child process the order calls as its compensation handler. It can also be started on its own (`cancel_order.py refund`). It reads four variables: `paymentId`, `orderId`, `refundAmount` and `currency`.

- An embedded subprocess "Issue the refund" holds an exclusive gateway "Above the finance limit?". The condition `= refundAmount > 500` leads to an **escalation throw event** with the code `LARGE_REFUND`; the default flow, "within the limit", goes straight to "Issue refund at the provider" (job `issue-refund`). The escalation path joins the same task afterwards, so the refund is still issued.
- A **non-interrupting escalation boundary event** on the subprocess catches `LARGE_REFUND` and runs "Tell finance about a large refund" (job `notify-large-refund`) on a second path while the refund goes on.
- "Issue refund at the provider" has an error boundary event for `REFUND_REJECTED`, which leads to the user task "Refund by hand" for the candidate group `finance-operations`. A refused refund is a business event that a person settles. Without that boundary, an error end event or a job error nobody catches would raise an incident, and the page says a user cannot resolve an incident that sits on an error end event.

### Variables and job types

| Job type | Where | What the worker would do |
|---|---|---|
| `reserve-inventory`, `release-inventory` | order | take and give back the stock of the order |
| `process-payment` | order | charge `paymentId` for `amount`; throws `PAYMENT_REJECTED` when the provider says no (same worker as day 14) |
| `pack-order`, `ship-order` | order | pack, hand over; `ship-order` may throw `SHIPMENT_FAILED` |
| `record-cancellation` | order, event subprocess | note the cancellation and its reason (`cancelReason`) |
| `send-cancellation-confirmation`, `send-payment-rejection-notice`, `send-shipment-failure-notice` | order | tell the customer |
| `issue-refund` | refund | refund `paymentId` for `refundAmount`; may throw `REFUND_REJECTED` |
| `notify-large-refund` | refund | tell finance |

The order starts with `orderId`, `paymentId`, `amount` and `currency`. The call activity hands the child exactly four variables (`paymentId`, `orderId`, `amount` renamed to `refundAmount`, `currency`) and takes nothing back: `propagateAllParentVariables="false"`, `propagateAllChildVariables="false"`, no output mappings. The binding is `bindingType="deployment"`, which I read as "the version deployed with this one".

None of the workers exist in this repo for this process (the job types are documented, not built). Day 14 has Java workers for the charge step, and day 19 a Python one.

## How compensation works, as I read the 8.10 pages

- A compensation boundary event is attached to an activity and points, through an association, at a **handler**, an activity with the compensation marker. The handler is not part of the normal flow: it has no sequence flows in or out, and the boundary event has no outgoing flow.
- Compensation runs when a **compensation throw event** (an intermediate throw event or an end event) is reached. It invokes the handlers of the activities of its scope that **completed**, including those of completed embedded subprocesses and subprocesses nested in them. It does **not** invoke the handler of an activity that is still active, was terminated or never ran, and not those inside a terminated subprocess.
- The handlers run all at once, in no promised order, unless the throw event names one activity with `activityRef`. Each activity may have one compensation boundary event. A handler of a multi-instance activity runs once. Compensation stops at a call activity: it does not reach into the child instance.
- A handler may be an embedded subprocess, a call activity or a multi-instance activity, may be interrupted (the instance is cancelled, a terminate end event, an interrupting event subprocess), and has input and output mappings.
- A throw event in an *event subprocess* broadcasts in the scope around the event subprocess.

## Design choices worth remembering

**Compensation is thrown from inside the subprocess.** A cancel interrupts the subprocess. If the compensation were thrown after leaving the terminated subprocess, the handlers inside would not be invoked, because a terminated scope is not compensated. So the event subprocess lives in the same scope as the steps it has to undo, and it throws compensation first, then leaves with an error that the outer boundary event turns into a normal exit. I used error end events to carry the outcome out, not a plain end: a plain end event would finish the interrupting event subprocess, which (my reading of BPMN, the pages do not spell it out) completes the subprocess around it normally, and the process would carry on to "Hand over to carrier" with a cancelled order.

**The window is the subprocess, and the shipment is outside it.** Once the order is prepared the event subprocess has no subscription, so a cancel message finds nobody. The script says so with exit code 2 (a 404 from the correlation endpoint, which I read as "too late, or no such order"). Whether to allow a cancel after packing is a business choice. If it were allowed, it would need a new handler for "Pack order" and a bigger window.

**A throw event for a failed shipment, outside the subprocess.** The subprocess has completed by then, so it is not terminated, and a broadcast from the process scope reaches into it and invokes the handlers of its completed steps. The tests check that the reservation is released and the charge is refunded, and that an order that was already rejected or cancelled is not undone a second time by a later error (it cannot be: those paths end).

**The refund is a call activity, and it is a handler.** A refund is a process of its own (it can escalate, wait for a person, be started by support without an order), so the order calls it instead of holding it inside. The price: compensation does not follow into a call activity, so the refund itself cannot be compensated, and a refund that failed for a technical reason is an incident in the child, which the order process does not know about. The input mapping is narrow on purpose: with `propagateAllParentVariables="false"`, the child sees four variables and not the whole order.

**Escalation, not an error, for a large refund.** An escalation is for a thing that needs attention while the work goes on. The page says the path that threw it continues, and the catching boundary event may be non-interrupting. An uncaught escalation raises **no incident** and the instance goes on, so a typo in the code fails silently. That is why the validator learned to check that every escalation throw event with a static code has a catcher in the same process. An *error* is for "this path cannot go on", and the refund model uses one, `REFUND_REJECTED`, caught right next to the task that raises it.

**Why the escalation is caught inside the refund process.** The page says an escalation is caught by the nearest enclosing flow scope that has a matching boundary event or event subprocess. It does not say in the part I read whether a call activity passes an escalation to its parent, so the model does not depend on that: the throw and the catch are in the same process. Whether a parent could catch it is **not verified**.

**A user task for a refused refund.** The alternative was an incident, where an operator retries. A refusal from the provider is not a defect, it is a case a finance person handles.

**Cancel uses correlate, not publish.** A cancel for an order that is not in the window should fail, not wait: a buffered message would sit until its time to live ran out and could cancel a later order that reuses the number. The script uses `POST /messages/correlation`, which does not buffer.

**Hard cancel is a different thing.** `terminate` calls `POST /process-instances/{key}/cancellation`, which removes the instance. It does **not** compensate: a cancelled instance does not run compensation handlers (my reading of the pages; the cancellation page does not mention compensation, and the compensation page lists what triggers it). So the script wants `--yes` and prints that nothing is undone. The page also says a child instance cannot be cancelled this way (409), and that the call needs the `CANCEL_PROCESS_INSTANCE` permission when authorization is on.

## Known gaps, on purpose

- **A payment in flight is not refunded by a cancel.** If the cancel arrives while "Charge payment" is active, the task is terminated and only completed activities are compensated. If the provider already took the money, the order is cancelled and the money is not given back. A real process would have to look at the provider afterwards, or have the cancel wait for the active step. The test `test_a_cancel_while_the_payment_is_in_flight...` pins this behaviour so it is not forgotten.
- **Handlers must be idempotent.** Compensation may run again after a retry. Nothing here enforces it: it is for the workers.
- **A late cancel can interrupt a running compensation.** While the handlers of a rejection run, the event subprocess is still listening. A cancel at that moment terminates the running handlers (the page says handlers can be interrupted this way).
- **An unknown error from the refund child** travels up to the order and nobody catches it there, so it would become an incident in the order. The walk test records this.
- **The finance limit** is made up.
- **No transaction subprocess and no cancel events.** The coverage page lists "Cancel" in its table with no link to a page, where "Compensation" has one, and I found no page about transaction subprocesses. The markdown of the page cannot show the green highlight that says "executable", so this is **my reading**: they are not supported for execution, and the model uses compensation plus an interrupting event subprocess to get the same shape.

## The script

`tools/cancel_order.py` has four commands, all with `--dry-run`:

```bash
python tools/cancel_order.py start ORD-1001 --payment-id PAY-1001-1 --amount 99.90 --currency EUR --dry-run
python tools/cancel_order.py cancel ORD-1001 --dry-run              # message order-cancel-requested, key ORD-1001, variable cancelReason
python tools/cancel_order.py refund PAY-1001-1 --order-id ORD-1001 --amount 700 --currency EUR --dry-run
python tools/cancel_order.py terminate 2251799813685249 --yes --dry-run   # the hard way, no compensation
```

`start` starts `order-with-cancellation` with the four variables, `cancel` correlates the message (default reason `CUSTOMER_REQUEST`; exit code 2 when nobody was waiting), `refund` starts `payment-refund` on its own with its four variables, and `terminate` refuses to run without `--yes`. Order ids and reason codes are checked (no blanks, no spaces, a length limit). It reads its settings from the same environment variables as `camunda_ops.py` and holds no secret. It uses the day 7 client and the day 24 message helper.

## What the validator learned

- **Compensation.** A compensation boundary event has exactly one association to a handler, and no outgoing flow. The handler is an activity marked `isForCompensation`, is the target of exactly one such association, and has no sequence flows. At most one compensation boundary event per activity. The marker belongs to activities only. A throw event's `activityRef` must name an activity of the same scope that has a compensation boundary event. A broadcast in a scope with nothing to undo is reported (an event subprocess counts as the scope around it).
- **Escalation.** A throw event with a static code needs a catching boundary event, event subprocess start event or catch-all in the same process. Codes that are expressions are skipped (my rule, because it cannot be known statically).
- **Stricter than before:** the "no outgoing flow" exemption used to cover every compensation *event*. Now it covers compensation *boundary* events only, so a compensation throw event with no way on is a dead end and is reported. That exposed one existing test that built an orphan handler: the handler is now wired by a boundary event and an association.

## How to open and run it

- Open both `.bpmn` files in Camunda Modeler. Start with the order, click the compensation boundary events and their handlers, then the event subprocess.
- Without a cluster, from the repo root:

  ```bash
  python tools/validate_bpmn.py
  pytest -q
  python tools/cancel_order.py cancel ORD-1001 --dry-run
  python tools/camunda_ops.py deploy --dry-run bpmn/day26_payment_refund.bpmn bpmn/day26_order_cancellation.bpmn
  ```

- With a local cluster (**documented, not executed**): deploy both files in one call (the `deployment` binding looks for the child in the same deployment, my reading; I did not verify it). Start an order with `cancel_order.py start`, then use `camunda_ops.py activate` and `complete-job` to stand in for the workers (`reserve-inventory`, `process-payment`, `pack-order`), and look at Operate. Try the three outcomes: send the cancel while the instance waits at "Pack order" (compare with the walk: stock released, refund child started, the order ends in "Order cancelled"); throw `PAYMENT_REJECTED` from the `process-payment` job with `camunda_ops.py throw-error`; throw `SHIPMENT_FAILED` from `ship-order`. For a refund, start `payment-refund` with 700 and look for the finance path. Any difference from these notes is the first real observation of how the engine and my reading differ.
- Credentials for a secured cluster come from environment variables, see `.env.example`.

## What I learned

- Compensation is the undo of work that **completed**. It is not a rollback of work in flight, and it is not what a hard cancel does. Deciding which of the three a business needs comes first.
- Where the compensation is thrown decides what it reaches. From inside a scope that is about to be left it sees the siblings; from outside a terminated scope it sees nothing.
- Error, escalation and compensation are three different signals: an error stops the path and must be caught or becomes an incident, an escalation lets the path go on and silently does nothing when nobody listens, and compensation undoes what was done. Silent ones need a static check, which is why the validator checks escalations.
- A compensation handler can be a process. That makes the undo reusable and testable on its own, and the price is that the undo itself cannot be undone and its errors do not travel back.
- A cancel is a message with a business key, so the model itself says in which phase an order may be cancelled: the subprocess is the window.
- The honest list of gaps (a payment in flight, an interrupted compensation, idempotent handlers) is part of the design, not an afterthought.

## Questions answered

- **What is compensation?** Running the undo activities (handlers) of steps that completed, when a compensation throw event is reached.
- **What does a compensation throw event reach?** The handlers of completed activities in its scope, nested completed subprocesses included. It does not reach active, terminated or never-run activities, or a terminated subprocess, and it stops at call activities.
- **In which order do handlers run?** All at once, with no promised order, unless `activityRef` names one.
- **How does an error travel?** From the throw (an error end event or a job's error) up to the nearest enclosing boundary event or event subprocess with that code, through scopes and call activities. Uncaught, it is an incident.
- **And an escalation?** It is for non-critical things: the path goes on, the nearest enclosing catcher may be non-interrupting, and uncaught means no incident.
- **How do I cancel an order?** Send the cancel message with the order id as correlation key while the order is in the window (the subprocess). Cancelling the instance does not undo anything.
- **What is a transaction pattern here?** The saga: a sequence of local steps, each with an undo, and an error or a cancel that triggers the undo of the completed ones.

## What was checked and what was not

- **Checked:** both models with the BPMN validator; the new validator rules with small broken models, the page examples and each rule's edge (an unwired handler, two handlers, a handler in the normal flow, a compensation boundary with a flow, two boundaries on one activity, a bad `activityRef`, a broadcast with nothing to undo, an escalation nobody catches, a misspelt code); the contract between the models and the script and between the two models (process ids, message name and key, variable names, job types, error codes, mappings); distinct end names; diagram information for every node, flow and association; the script (a fake client, dry runs, a loopback server); the stand-in walk over the happy path, a refused payment, a cancel during each step, a cancel after the order is prepared, a cancel for another order, a failed shipment, and the refund limit on both sides (500 and 500.01); the pictures looked at; both models imported into the moddle libraries.
- **Mutation check:** I changed the models, the script and the validator 16 ways: the two handlers swapped, the cancel key set to `paymentId`, the finance limit 5000, a handler without its marker, the child seeing every parent variable, the release job renamed, the cancel start event non-interrupting, the escalation boundary event interrupting, an error code typo, the script buffering the cancel, the script's wrong message name, `terminate` without `--yes`, the refund variable renamed, the compensation rules switched off, the escalation rule switched off, and the throw event exempt from the flow rule again. Each change made at least one test fail (1 to 15 tests).
- **Not verified, needs a cluster:** deploying the two files (and in which order); whether Camunda's engine agrees with the walk on every scenario; what the engine does when a cancel arrives while the compensation runs; whether the handlers' order matters in practice; whether an escalation crosses a call activity; what happens to a call activity handler that fails; the exact answer of the correlation endpoint for an unknown key (I read a 404 as "nobody waiting"); the cancellation endpoint's 409 and 504 cases; opening the models in Camunda Modeler.
- **Not built, deliberately:** the workers (the job types are documented); a transaction subprocess or cancel events (see above); a compensation for "Pack order" or the shipment; a timeout on the cancel window; partial refunds; tenants; and a real refund policy.
- **Changed from earlier days:** `tools/validate_bpmn.py` grew, and its stricter flow rule made `test_compensation_handler_may_have_no_flows` in `tests/test_validate_bpmn.py` fail, so I rewrote its model (a handler wired by a compensation boundary and an association). The Day-25 snapshot copy of the validator is no longer byte-identical to the current one, so `tests/test_day25_repo.py` no longer compares the two bytes; a new test there loads the old copy and checks that it still agrees with the current one on the day 25 model.

## Sources

Read on 2026-12-23 (Asia/Kolkata), docs version 8.10.

- [Compensation events](https://docs.camunda.io/docs/components/modeler/bpmn/compensation-events/)
- [Compensation handler](https://docs.camunda.io/docs/components/modeler/bpmn/compensation-handler/)
- [Error events](https://docs.camunda.io/docs/components/modeler/bpmn/error-events/)
- [Escalation events](https://docs.camunda.io/docs/components/modeler/bpmn/escalation-events/)
- [Terminate events](https://docs.camunda.io/docs/components/modeler/bpmn/terminate-events/)
- [Event subprocess](https://docs.camunda.io/docs/components/modeler/bpmn/event-subprocesses/)
- [Call activities](https://docs.camunda.io/docs/components/modeler/bpmn/call-activities/)
- [BPMN coverage](https://docs.camunda.io/docs/components/modeler/bpmn/bpmn-coverage/)
- [Cancel process instance (REST API)](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/cancel-process-instance/)
