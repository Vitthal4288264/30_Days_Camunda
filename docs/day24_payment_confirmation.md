# Day 24: message correlation: an asynchronous payment confirmation

**Plan topic:** message correlation, correlation keys, message subscriptions, event-driven architecture.
**Assignment:** build an asynchronous payment confirmation process.
**Model:** `bpmn/day24_payment_confirmation.bpmn` (process id `payment-confirmation`). **Script:** `tools/publish_payment_message.py`.

**Docs read:** the pages under Sources, read on 2026-12-21 (Asia/Kolkata). Each one begins with "Version: 8.10". Nothing was deployed, so no build is targeted; I did not check which patch or alpha build the 8.10 pages track.

**Verification, plainly:**

- The model passes the repo's structural validator, which learned two message rules today (see below). The 97 tests in `tests/test_day24_payment_confirmation.py` pass, 17 more in `tests/test_day24_repo.py` check the notes, the picture and the snapshot, one new test in `tests/test_day23_repo.py` covers the changed validator, and the whole suite is 862 tests. The same 97 run from inside the `Day-24` folder.
- The model imports into `bpmn-moddle` 10.4.0 with `zeebe-bpmn-moddle` 2.1.0 without warnings, and the subscriptions, the output mappings and the timer read back as real Zeebe properties. It renders in bpmn-js 18.33.1 without warnings (the picture below). That is not Camunda Modeler.
- **Nothing was run against a Camunda cluster.** What the engine does is taken from the docs pages, or marked "my reading". The tests contain a message broker and a walk through the model written by me; they follow the pages and the model's own settings, and they are not the engine.
- The script was run with `--dry-run` and against a fake HTTP server on the loopback interface. That shows what the real client sends. It says nothing about how a cluster answers.
- The FEEL in the model (a comparison with `and`, a string literal, plain variable reads) was run in the repo's FEEL stand-in, not in Camunda's FEEL engine.

## What I built

An order has been placed and a payment was asked for at an outside provider. The provider answers later, in its own time, by calling a web hook. A small service behind the hook turns that call into a message. The process waits for the message, and for a deadline.

![The payment confirmation model rendered with bpmn-js](diagrams/day24_payment_confirmation.png)

| What happens first | Message or timer | Then | Ends |
|---|---|---|---|
| The provider confirms the full amount | `payment-confirmed` | mark the order paid, publish an `order-paid` event for other systems | "Order paid" |
| The provider confirms another amount or currency | `payment-confirmed` | flag the payment for a person to look at | "Flagged: paid amount differs" |
| The provider reports a failure | `payment-failed` | cancel the order (reason `PAYMENT_FAILED`) | "Cancelled: payment failed" |
| Neither comes in 30 minutes | timer `PT30M` | cancel the order (reason `PAYMENT_TIMEOUT`) | "Cancelled: payment timed out" |

An event-based gateway, "Which comes first?", holds the three catch events side by side. When the first one fires, the others are gone.

## How message correlation works, as I read the 8.10 pages

- A message is never sent to an instance. A **subscription** holds a message name and a correlation key. It is opened when an instance enters a catch event, and the key expression is evaluated **at that moment**; changing the variable later does not change the subscription. It is closed when the element, or its scope, is left.
- A **published** message that matches an open subscription is correlated. If none matches, it is **buffered** for its time to live (TTL), or discarded when the TTL is 0. A new subscription looks in the buffer first, and the first message published wins (a queue).
- A message is correlated **once per process** (per BPMN process id, all versions together). If several subscriptions of one process match, one of them gets it, and the page says there is no guarantee which. Subscriptions of different processes all get it. That is why message names are shared knowledge: this model uses `payment-confirmed` and `payment-failed`, and the day 5 model uses other names.
- A **message id** makes a message unique: a message is rejected when one with the same name, the same correlation key and the same id is still buffered. Without an id nothing is checked.
- The **correlation key** is an expression that must give a string or a number. The message must carry the same value. An empty key is a special case in the page's table, so the script refuses an empty payment id.
- By default **all message variables** are merged into the process instance. With an output mapping on the catch event only the mapped ones are (the variables page says the same, and lists message catch events among the events that can have output mappings).
- **Publishing is fire and forget.** Correlating (a second endpoint) tells you at once whether an instance took the message, and does not buffer.
- A message **throw** event (or message end event) is not a message: it creates a job, like a service task. Something outside has to do the publishing. So the outbound half of an event-driven design is a job worker.

## Design choices worth remembering

**One key per payment attempt, not per order.** The messages page names a trap: if several instances wait on the same name and key, the engine picks one and nobody can tell which, and it recommends a unique key per interaction. An order can have more than one payment attempt, so the key here is the expression `= paymentId` (a value such as `PAY-1001-1`: order, attempt), which the order system hands to the provider as its own reference. Day 5 used `orderId`, which is fine only while an order has one attempt at a time.

**Event-based gateway, not a receive task with boundary events.** Day 5 waited on a receive task and hung a timer and a cancel message on it as boundary events. Here the three outcomes are equals, and "the first one wins" is exactly what the gateway says. The two shapes behave alike for a single message; the receive task is the one to use when the wait has to carry boundary events or the activity is something more than waiting.

**The time to live is the answer to a race.** The provider can call back before the instance has reached the gateway: the `request-payment` job may still be running. A message published then, with TTL 0, is discarded, the instance waits 30 minutes and cancels an order that is already paid. The tests walk through this. The script's default TTL is one hour, longer than the 30 minute window. A very long TTL has its own price (a buffered message waits for any later subscription with the same key), which the per-attempt key keeps harmless.

**The message id is the provider's reference.** Webhooks are delivered at least once, so the same event can arrive twice. The script builds `payment-confirmed:<provider reference>` as the message id, so a redelivery is the same message and is rejected while the first is buffered. A redelivery cannot start `mark-order-paid` twice in any case: the gateway's subscriptions are closed as soon as the first message is taken, and a message is correlated only once to a process.

**An output mapping on both message events.** The confirmation maps `providerReference`, `paidAmount` and `paidCurrency` and nothing else. Without it, a message that also carried `amount` would **replace the order's own amount** in the process instance, and the check "paid amount = ordered amount" would compare a number with itself. The tests do exactly that: with the mapping a rogue `amount` is ignored and the order is flagged; without it, a wrong payment is marked paid.

**Check the amount and the currency in the process.** The provider confirms something was paid; the model compares it with what was asked (`= paidAmount = amount and paidCurrency = currency`). A default flow takes everything else, including a missing value.

**Local `cancelReason`.** Both cancellations use the day 5 job type `cancel-order`. An input mapping gives each its reason as a local variable of the task, so it never lands in the process instance and the two branches cannot disagree.

**`order-paid` is published by a job.** "Publish order-paid event" is a service task of type `publish-order-paid`. A message end event would be a job too (see above), with a job type of its own. I used the plain task because the 8.10 pages I read show no XML for a throw event, and I did not want to write one from memory. What the worker publishes (Kafka, a queue, another Camunda message) is outside this model.

## Job types and variables

| Job type | Element | Worker today |
|---|---|---|
| `request-payment` | Request payment | none (the same type as day 5) |
| `mark-order-paid` | Mark order paid | none |
| `publish-order-paid` | Publish order-paid event | none |
| `flag-payment-mismatch` | Flag payment for review | none |
| `cancel-order` | Cancel order, Cancel unpaid order | none (the same type as day 5) |

| Variable | Set by | Used by |
|---|---|---|
| `orderId`, `paymentId`, `amount`, `currency` | the client, at start (`start` command of the script) | `paymentId` is the correlation key; `amount` and `currency` are the check |
| `providerReference`, `paidAmount`, `paidCurrency` | the `payment-confirmed` message, through the output mapping | the check, the workers |
| `providerReference`, `failureReason` | the `payment-failed` message, through the output mapping | the workers |
| `cancelReason` | input mapping of the two cancel tasks, local | the `cancel-order` worker |

## The publish-message script

`tools/publish_payment_message.py`, standard library only, built on the day 7 client in `tools/camunda_ops.py` (same settings from the environment, see `.env.example`).

```bash
python tools/publish_payment_message.py start PAY-1001-1 --order-id ORD-1001 --amount 99.90 --currency EUR
python tools/publish_payment_message.py confirmed PAY-1001-1 --provider-reference PSP-8841 --amount 99.90 --currency EUR
python tools/publish_payment_message.py failed PAY-1001-1 --provider-reference PSP-8841 --reason CARD_DECLINED
```

- Add `--dry-run` to any of them to see the request and send nothing. No cluster is needed.
- `confirmed` and `failed` publish with `POST /messages/publication`: name, correlation key, `timeToLive` (default one hour, `--ttl-ms`), `messageId` (default `<name>:<provider reference>`, `--message-id`) and the variables the model maps. A TTL of 0 prints a warning, for the race above.
- `--correlate` uses `POST /messages/correlation` instead: no buffer, and the answer says at once whether an instance took the message. The page lists no TTL and no message id for it, so the script refuses both options with `--correlate`. Exit code 2 means a 404 came back, which I read as "no instance was waiting" (the page says only "Not found").
- The amount is read as a decimal and written as a JSON number exactly as typed. One that a double would round is refused, in the spirit of the day 11 rule that money is never rounded.
- The payment id, the order id, the provider reference, the message id, the currency and the reason are checked before anything is sent. The payment id may not be empty, nor start or end with a space, and is at most 256 characters, the lower of the two limits on the messages page (32,768 with Elasticsearch or OpenSearch, 256 with an RDBMS).
- **What I do not know:** the HTTP status of a rejected duplicate message id. The publish page lists 200, 400, 500 and 503 and does not say which one a duplicate gets. The script shows whatever the cluster answers and exits with 1.
- When authorization is on, the publish page asks for the `MESSAGE` `CREATE` permission. Nothing here set that up.

The day 7 `camunda_ops.py publish` command still works and does the same thing for any message, with the TTL and the variables you give it, but not the message id. This script exists for the checks and the defaults.

## What the validator learned

- A message used by a catch event (intermediate, boundary, receive task, event subprocess start) needs a `correlationKey` that **starts with `=`**. Without it the text is a fixed value, not an expression such as `= orderId`. The page calls the key an expression and shows it so everywhere. A constant key is possible in principle; I refuse it because in nearly every model it is a forgotten `=`. That is my reading.
- A message **start** event needs a known message with a name, and the message start events of one process need **unique names** (the page says each of them must have a unique message name).

Each rule has a small broken model in the tests, and the examples from the message events page (start event, catch event, boundary event) pass together.

## How to open and run it

- Open `bpmn/day24_payment_confirmation.bpmn` in Camunda Modeler. Click a message event and look at its message, the correlation key and the output mapping.
- Without a cluster, from the repo root: `python tools/validate_bpmn.py`, `pytest -q`, `python tools/camunda_ops.py deploy --dry-run bpmn/day24_payment_confirmation.bpmn` and the script with `--dry-run` as above (the dry runs send nothing).
- With a local cluster (**documented, not executed**):

  ```bash
  python tools/camunda_ops.py deploy bpmn/day24_payment_confirmation.bpmn
  python tools/publish_payment_message.py start PAY-1001-1 --order-id ORD-1001 --amount 99.90 --currency EUR
  python tools/camunda_ops.py activate request-payment          # stands in for the worker; then complete-job KEY
  python tools/publish_payment_message.py confirmed PAY-1001-1 --provider-reference PSP-8841 --amount 99.90 --currency EUR
  ```

  Then look at the instance in Operate: the subscriptions should be gone and the instance should wait at "Mark order paid". Try the other paths: `failed`, a wrong amount, no message for 30 minutes, and a confirmation published **before** you complete `request-payment` (the buffer), once with the default TTL and once with `--ttl-ms 0`.
- Credentials for a secured cluster come from environment variables, see `.env.example`.

## What I learned

- Message correlation is a meeting of two parties that do not know each other: a **subscription** (name and key, fixed when the instance arrives) and a **message** (name and key, buffered or not). They need not arrive in order; the TTL decides whether an early message waits.
- The correlation key is a design decision: it should name one interaction, so one subscription. A key shared by many instances only works until two run at once.
- A message carries data into a process, and by default **all** of it. An output mapping on the catch event is how the process says which part it trusts.
- Idempotency has two layers: the message id stops a redelivered webhook at the door, and "once per process" stops a second correlation. This model would survive a duplicate even without either: once the first message is taken, the gateway is gone.
- An asynchronous wait needs a deadline. The timer is not a nicety: without it a lost message leaves an instance waiting for ever.
- Event-driven in and event-driven out are not symmetric: events come in through subscriptions, and go out through jobs.

## Questions answered

- **What is a correlation key?** The value that ties a message to the instances waiting for it: the instance's subscription holds the evaluated key, the message carries the same text.
- **What if the message arrives before the instance waits?** With a TTL above 0 it is buffered and found by the new subscription. With TTL 0 it is gone.
- **What if two messages match?** The first published one is taken.
- **What if the same message is delivered twice?** With the same id while the first is buffered, the second is rejected. A process takes one message once.
- **How do I know a message was received?** Publishing does not say. The correlation endpoint does, at the price of no buffering.
- **Message or signal?** A message has one recipient and a key; a signal reaches every listener (the message events page).

## What was checked and what was not

- **Checked:** the structural validator on all models; the tests of this day (the two new rules with broken models and the page's examples, the structure and mappings of the model, the contract between the script and the model, the script with a fake client and with a loopback server, and the walk); a mutation check by hand; the picture looked at; the model imported into `bpmn-moddle` with the Zeebe descriptor.
- **Mutation check:** I broke the model five ways, the script five ways, and switched off each of the validator's two new rules, and restored the files after: removed the output mappings of the confirmation, keyed `payment-failed` on `orderId`, changed the timer to `PT45M`, checked the amount only, swapped the cancel reasons; TTL default 0, message id without the name, a renamed variable, `--correlate` accepting a TTL, a dry run that sends; the correlation key rule and the start event rule switched off. Each change made at least two tests fail (4, 4, 5, 2, 2, 7, 3, 10, 2, 3, 3 and 2).
- **Not verified, needs a cluster:** deploying the model; that the engine takes the output mapping of a message catch event in an event-based gateway as I read it; the buffer finding an early message at the gateway; the message id check (and whether a correlated message stays buffered, which the stand-in assumes: my reading); the HTTP status of a duplicate; `--correlate` and its 404; which of two matching buffered messages an event-based gateway takes (not on the pages, not tested); the timer racing a message that arrives at the same instant; an incident when the key is not a string or a number (my reading); the FEEL in Camunda's own engine; opening the model in Camunda Modeler.
- **Not built, deliberately:** a message **start** event (a process started by an `order-placed` message, with the correlation key as the idempotency guard); signals; a message throw event; the business ID that 8.10 adds to messages (it only matters to message start events and uniqueness); tenants; a **reconciliation path for a confirmation that comes after the timeout**. The tests show that case: the cluster accepts and buffers the message, nothing takes it, the order stays cancelled and the money has arrived. In a real system a second process or a message event subprocess must catch it and start a refund. That is day 26 territory (cancellation and refund).
- **Changed from earlier days:** `tools/validate_bpmn.py` grew, so the day 23 snapshot copy is no longer byte-identical to it. `tests/test_day23_repo.py` now checks that the old copy still loads and agrees with the current one on the day 23 models, as the day 22 test did when day 23 grew the stand-in.

## Sources

Read on 2026-12-21 (Asia/Kolkata), docs version 8.10.

- [Messages (correlation, buffering, TTL, uniqueness)](https://docs.camunda.io/docs/components/concepts/messages/)
- [Message events](https://docs.camunda.io/docs/components/modeler/bpmn/message-events/)
- [Event-based gateway](https://docs.camunda.io/docs/components/modeler/bpmn/event-based-gateways/)
- [Publish message (REST API)](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/publish-message/)
- [Correlate message (REST API)](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/correlate-message/)
- [Variables (scopes, output mappings on events)](https://docs.camunda.io/docs/components/concepts/variables/)
