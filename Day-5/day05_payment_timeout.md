# Day 5: events and the payment timeout workflow

**Plan topic:** events: message, timer, signal, error, escalation, boundary events.
**Assignment:** create a payment timeout workflow.
**Model:** `bpmn/day05_payment_timeout.bpmn` (process id `payment-timeout`)

**Docs read:** the pages under Sources, all marked version 8.10 on docs.camunda.io, read on 2026-12-02 (Asia/Kolkata). Nothing was deployed, so no build is targeted. The 8.10 pages I opened call it the latest docs version; I did not check which patch or alpha build they track.

## What I built

An order has been placed and we are waiting for the customer to pay. The instance asks for payment, then waits. While it waits, four things can pull it off the main path: a reminder after a while, a timeout, the customer cancelling, and (once money has arrived) the payment being rejected on verification.

![The payment timeout model rendered with bpmn-js](diagrams/day05_payment_timeout.png)

The waiting step is a **receive task**, not an intermediate message catch event. The docs say the two behave the same, but only the task can carry boundary events, and the boundary events are the point of today.

| Boundary event | On | Kind | Interrupts? | Definition | What happens |
|----------------|----|------|:-----------:|------------|--------------|
| Every 10 min, twice | Wait for payment | timer | no (`cancelActivity="false"`) | cycle `R2/PT10M` | Send payment reminder, then the reminder branch ends. The wait carries on. |
| 30 min pass | Wait for payment | timer | yes | duration `PT30M` | The wait is terminated. Cancel unpaid order, end as Cancelled: payment timed out. |
| Customer cancels | Wait for payment | message | yes | `order-cancelled-by-customer`, key `= orderId` | The wait is terminated. End as Cancelled by customer. |
| Payment rejected | Verify payment | error | yes (the only option) | error code `PAYMENT_REJECTED` | The verification job is terminated. End as Closed: payment rejected. |

## Elements and job types

| Element | Type | Detail |
|---------|------|--------|
| Order placed | none start event | |
| Request payment | service task | job type `request-payment` |
| Wait for payment | receive task | message `payment-received`, correlation key `= orderId` |
| Verify payment | service task | job type `verify-payment` |
| Send payment reminder | service task | job type `send-payment-reminder` |
| Cancel unpaid order | service task | job type `cancel-order` |
| Order paid, Closed: payment rejected, Reminder sent, Cancelled: payment timed out, Cancelled by customer | none end events | five different outcomes, so history shows why an instance ended |

## The six event kinds, as I understand them from the 8.10 pages

| Kind | What it is | Used today? |
|------|-----------|-------------|
| **Message** | One sender, one receiver. A message has a name and the receiver has a correlation key, and both must match. Catch events wait for it (start, intermediate, boundary, receive task). Throw events and message end events are not delivered by the engine: they create a job like a service task, so a worker has to do the sending. | Yes: the receive task and the customer-cancel boundary event. |
| **Timer** | A date, a duration or a cycle, in ISO 8601, as a fixed value or a FEEL expression. A timer never fires early, but it can fire late under load. | Yes: the timeout and the reminder. |
| **Signal** | A broadcast by name only, no correlation key. Every matching subscription fires, across instances and even across processes. | No. A payment belongs to one order, so I want one-to-one. A signal would wake every instance waiting on it. |
| **Error** | A named business failure with an `errorCode`. It is thrown by an error end event, or by a job worker using the throw-error command. It is caught by a boundary event or an event subprocess, and catching always interrupts. If nothing catches it, an incident is raised. | Yes: `PAYMENT_REJECTED` on Verify payment. |
| **Escalation** | Like an error but not critical: execution carries on where it was thrown, and no incident is raised if nobody catches it. A catch event can be made interrupting if you want. | No. It needs a parent scope to escalate to, so it belongs with subprocesses and call activities (day 22). |
| **Boundary event** | A catch event attached to an activity's edge. While the activity runs it is armed. Interrupting ones terminate the activity and take their own flow. Non-interrupting ones (dashed ring, `cancelActivity="false"`) start an extra path and leave the activity running. | Yes, four of them. |

## Rules the docs gave me

- **Timers on boundary events.** An interrupting timer needs a duration or a date. A cycle is allowed only on a non-interrupting one. A non-interrupting timer with a plain duration fires once. With a cycle that has a repeat count, it is scheduled again until the count is used up. That is why the reminder is `R2/PT10M` and not a duration.
- **Error boundary events** must be interrupting. A scope cannot hold two error catch events for the same code, and cannot have two catch-all error events. An error catch event with no error reference catches everything.
- **Message boundary events** on one activity need distinct message names. A subscription is created when the activity is entered and closed when the element or its scope is left.
- **In 8.10 a boundary event's correlation key is evaluated in the activity's own scope.** The docs describe a broker property for the old behaviour. For my `= orderId` this should not matter, since a variable of the instance is visible from inside the activity, but I have not run it.
- **Message variables** are merged into the instance by default. An output mapping on the catch event narrows that. Mappings are day 6.

The validator now checks these rules, see below.

## Design choices worth remembering

- **Why boundary events and not an event-based gateway.** Day 4's offer step used an event-based gateway: the first event wins and the others are dropped. That cannot express "remind the customer and keep waiting". A non-interrupting boundary event can. So: gateway when the outside world makes one exclusive choice, boundary event when something should react while an activity keeps running.
- **The reminder branch ends in its own end event.** The branch has a token of its own. I expect the instance to complete once every token has ended. That is the BPMN rule, but I have not seen the engine do it.
- **The race between Request payment and Wait for payment.** A message is only correlated if a subscription exists. The subscription appears when the receive task is entered, after Request payment completes. A fast payment provider could confirm before that. By the messages page, a message with no open subscription is discarded, unless it was published with a time-to-live above zero: then it is buffered, and a subscription polls the buffer when it opens. So `payment-received` should always be published with a TTL. The page's example sets `timeToLive` to 3600000, which reads as one hour in milliseconds. The page does not state the unit in the text I read, so check the publish message API reference before relying on it.
- **Closing the door after payment.** Once the receive task completes, its three boundary subscriptions and timers are no longer armed. A late `order-cancelled-by-customer` therefore does nothing, or sits in the buffer until its TTL runs out. That follows from the subscription rule above. I did not find a sentence about timers being cancelled when the host completes, so that part is my inference.
- **The customer-cancel path has no stock-release step.** There is nothing reserved yet in this model. Cancellation and refund come properly on day 26.
- **One key for both messages.** Both use `= orderId`. The docs warn that when several instances wait on the same name and key, which one receives the message is arbitrary. So `orderId` must be unique among instances that are active at the same time.

## The variable contract

| Variable | Type | Comes from |
|----------|------|------------|
| `orderId` | string | Start of the instance. Correlation key for both messages. |

The jobs do not yet read or write anything else. A worker that throws `PAYMENT_REJECTED` can pass variables with the error, and an output mapping on the catch event could merge them. Mapping is day 6.

## What a client would do (documented, not executed)

A payment provider callback, published with buffering on. The request shape is the one on the messages page, shown against a local cluster:

```bash
curl -L 'http://localhost:8080/v2/messages/publication' \
  -H 'Content-Type: application/json' -H 'Accept: application/json' \
  -d '{"name": "payment-received", "correlationKey": "order-123", "timeToLive": 3600000}'
```

The customer cancelling is the same call with `"name": "order-cancelled-by-customer"`. The worker for `verify-payment` rejects a payment by sending the throw-error command with the error code `PAYMENT_REJECTED`. Writing that worker is day 12. Authentication for a real cluster is day 8, so none is shown here.

## Questions answered (from the day 1 list)

- **3. How does an instance move from one element to the next?** Along sequence flows, and boundary events add a second way out of an activity: leaving early, or starting a side path.
- **6. What happens when a job worker fails?** Partly. The error events page separates a business reaction, which you model with an error event, from a technical failure, which is handled with retries or an incident. An uncaught error raises an incident on the task. Retries and the fail command are for day 7 and day 12.
- Still open for day 7: 7 (how Operate helps with an incident).

## How to open and run it

- Open `bpmn/day05_payment_timeout.bpmn` in Camunda Modeler. Click each boundary event and check whether it is interrupting, and the timer or message in the properties panel.
- Deploying needs a cluster, workers for four job types and something that publishes the messages. Deploying is day 7, workers day 9, publishing messages day 24. Nothing was run against a live cluster. The 30 minute and 10 minute values are static, so a test run would need shorter ones.
- From the repo root: `python tools/validate_bpmn.py` and `pytest -q`.

## What was checked and what was not

- **Checked:** the model passes the structural validator, which today also checks boundary events (attached to an activity in the same scope, exactly one event definition), timers (exactly one of date, duration or cycle, a static duration must be ISO 8601, an interrupting boundary timer cannot be a cycle), error boundary events (interrupting, error has an error code, no duplicate codes in a scope), signal and message boundary events (distinct names per activity), escalation and signal references, and that a receive task has a message. Each rule has a test with a small broken model. bpmn-js 18.33.1 imported the model without warnings in headless Chromium and drew the picture above. bpmn-js is the library Camunda Modeler's canvas is built on, but it is not Camunda Modeler.
- **Checked, with a caveat:** the timeline tests read the timer values out of the model and run them through a small Python stand-in. They check that every reminder falls before the timeout, and that my reading of the five outcomes holds. The stand-in assumes the first reminder fires one interval after the wait starts. The timer page's examples with an explicit start time say the first firing is at that start time, but I did not find a sentence about the no-start-time case, so that is an assumption.
- **A fixture changed:** an older validator test used a signal event with no signal behind it. The new rule rejects that, because the signal page says a signal must define a name. I gave the fixture a named signal. The test still checks what it did before.
- **Not verified:** opening the file in Camunda Modeler itself, and anything that needs a cluster: deployment, the receive task with boundary events, timers firing and being cancelled, message correlation and buffering, the error being caught, and the instance completing after the reminder branch.
- **Not verified:** the BPMN coverage page. I fetched it, but its table of supported events came back without the tick marks, so I could not confirm from it which boundary events work on a receive task. The message events page does say a receive task can be used together with boundary events, and that is what I relied on.
- **Not verified:** the model has no `modeler:executionPlatform` attributes, for the reason given on day 3. The timer definitions have no `xsi:type`, copied from the shapes in the docs' XML examples.

## Sources

Read on 2026-12-02 (Asia/Kolkata), docs version 8.10.

- [Timer events](https://docs.camunda.io/docs/components/modeler/bpmn/timer-events/)
- [Message events](https://docs.camunda.io/docs/components/modeler/bpmn/message-events/)
- [Receive tasks](https://docs.camunda.io/docs/components/modeler/bpmn/receive-tasks/)
- [Error events](https://docs.camunda.io/docs/components/modeler/bpmn/error-events/)
- [Signal events](https://docs.camunda.io/docs/components/modeler/bpmn/signal-events/)
- [Escalation events](https://docs.camunda.io/docs/components/modeler/bpmn/escalation-events/)
- [Messages (correlation, buffering, TTL)](https://docs.camunda.io/docs/components/concepts/messages/)
- [BPMN coverage](https://docs.camunda.io/docs/components/modeler/bpmn/bpmn-coverage/)
