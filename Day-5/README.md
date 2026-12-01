# Day 5: events and the payment timeout workflow

Snapshot of the day 5 work. The cumulative copies live in `bpmn/`, `docs/` and `docs/diagrams/`. This is a new, independent model, so nothing from days 1 to 4 is carried over.

## What was built

- `day05_payment_timeout.bpmn`: the payment timeout process (`payment-timeout`), with 15 elements and 10 sequence flows. After an order is placed it requests payment and then waits in a **receive task** for the message `payment-received`. Four boundary events can pull the instance off the main path:
  - **timer, non-interrupting**, cycle `R2/PT10M`: send a payment reminder while the wait continues;
  - **timer, interrupting**, duration `PT30M`: stop waiting, cancel the unpaid order;
  - **message, interrupting**, `order-cancelled-by-customer`: stop waiting, end as cancelled by the customer;
  - **error, interrupting**, code `PAYMENT_REJECTED`, on the Verify payment task: end as closed because the payment was rejected.

  It has four service tasks (job types `request-payment`, `verify-payment`, `send-payment-reminder`, `cancel-order`), two messages correlated on `orderId`, five end events with different outcomes, and diagram information, so it opens in a modeler.
- `day05_payment_timeout.md`: the notes. The six event kinds as I read them in the 8.10 docs, the rules for boundary events, why boundary events rather than an event-based gateway, the race between requesting payment and waiting for it (publish with a time-to-live), questions answered, what is not verified, and sources.
- `diagrams/day05_payment_timeout.png`: the model rendered with bpmn-js 18.33.1 in headless Chromium.
- Repo-wide changes: `tools/validate_bpmn.py` now also checks boundary events, timers, error, signal and escalation references, and receive tasks (tests in `tests/test_validate_bpmn.py`), and `tests/test_day05_payment_timeout.py` covers the model, its timers, its diagram and this folder.

## How to open or run it

- Open `day05_payment_timeout.bpmn` in Camunda Modeler. Click each boundary event: the timer ones show a duration or cycle, the message one a message name, the error one an error code. A dashed ring means non-interrupting.
- Running it needs a cluster, workers for four job types and something that publishes the messages. Deploying is day 7, workers day 9, publishing messages day 24. Nothing here was run against a live cluster.
- From the repo root: `python tools/validate_bpmn.py` and `pytest -q`.

## What I learned

- Only an activity can carry boundary events, so "wait for a message and also react to a timer" needs a receive task, not an intermediate catch event.
- Interrupting and non-interrupting is one attribute, `cancelActivity="false"`. A reminder should be non-interrupting, a timeout interrupting. An interrupting timer cannot be a cycle, and an error boundary event is always interrupting.
- A message that arrives before anything is waiting for it is discarded, unless it was published with a time-to-live above zero. A fast payment callback is a real example.
- A signal reaches every listener, a message reaches one. Payments belong to one order, so a message is the right tool.
- An error is for a business reaction you model. A technical failure is for retries and incidents.

## Not verified yet

- Opening the file in Camunda Modeler itself, and any behaviour that needs the engine: the receive task with boundary events, timers firing and being cancelled, message buffering, the error being caught, and the instance completing after the reminder branch.
- Whether the first firing of a repeating timer is one interval after activation. The timeline tests assume it.
- Whether the boundary timers are cancelled when the wait completes. I inferred it, I did not find a sentence for it.

No build was used. The 8.10 docs mention alpha builds; I will name the build on day 7 when something is deployed.
