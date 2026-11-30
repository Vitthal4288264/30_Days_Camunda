# Day 4: gateways and the loan approval workflow

**Plan topic:** gateways: exclusive, parallel, inclusive, event-based.
**Assignment:** build a loan approval workflow.
**Model:** `bpmn/day04_loan_approval.bpmn` (process id `loan-approval`)

**Docs read:** the pages under Sources, all marked version 8.10 on docs.camunda.io, read on 2026-12-01 (Asia/Kolkata). Nothing was deployed, so no build is targeted. The 8.10 pages I opened call it the latest docs version; I did not check which patch or alpha build they track.

## What I built

A loan application goes through a few automatic checks, gets routed by risk, optionally waits for an underwriter, and ends with an offer that the applicant can accept, decline or let expire. Every gateway type from today's topic has a job to do, and none is there just to be there.

![The loan approval model rendered with bpmn-js](diagrams/day04_loan_approval.png)

| Stage | Gateway | What it decides |
|-------|---------|-----------------|
| 1 | **Start both checks** / **Both checks done** (parallel) | Credit score and identity run side by side. The join waits until both are done. |
| 2 | **Extra checks needed?** / **Extra checks done** (inclusive) | Collateral and income checks are independent extras. Any combination can apply, including none. |
| 3 | **Risk route?** (exclusive) | Exactly one of three routes: reject, auto-approve, or send to an underwriter. |
| 4 | **Approved?** (exclusive) | The underwriter's answer: on to the offer, or reject. |
| 5 | Unnamed exclusive merge | Joins the auto-approved path and the underwriter-approved path before the offer. |
| 6 | **Applicant response?** (event-based) | Waits for whichever happens first: an accept message, a decline message, or 14 days. |

## Elements and job types

| Element | Type | Detail |
|---------|------|--------|
| Loan application received | none start event | |
| Check credit score | service task | job type `check-credit-score` |
| Verify identity | service task | job type `verify-identity` |
| Assess collateral | service task | job type `assess-collateral` |
| Verify income | service task | job type `verify-income` |
| Underwriter review | Camunda user task (`zeebe:userTask`) | candidate group `underwriters` |
| Send loan offer | service task | job type `send-loan-offer` |
| Applicant accepts | message catch event | message `loan-offer-accepted` |
| Applicant declines | message catch event | message `loan-offer-declined` |
| 14 days pass | timer catch event | duration `P14D` |
| Pay out loan | service task | job type `disburse-loan` |
| Loan disbursed, Offer declined, Offer expired, Rejected by checks, Rejected by underwriter | none end events | five different outcomes, so history shows why an instance ended |

## The four gateway types, as I understand them from the 8.10 pages

**Parallel (AND).** A split takes every outgoing flow. A join waits until every incoming flow has been taken. The docs note that "concurrent" here does not mean parallel threads: all records of one process instance go through the same partition. Parallel gateways have no conditions, and mine have none.

**Exclusive (XOR).** A split takes exactly one flow. All flows but one need a condition, and the one without must be set as the gateway's default flow. The docs say conditions are evaluated in BPMN XML order and the first fulfilled one wins. If none is fulfilled and there is no default, the engine creates an incident. Leaving a condition empty does not make a flow the default: the gateway's `default` attribute does. Used as a join, an exclusive gateway only passes tokens through, it does not wait for the others.

**Inclusive (OR).** A split takes every flow whose condition is fulfilled, so one, several or all. With more than one outgoing flow, every flow needs a condition, except an optional default flow that is taken only when nothing else matches. If nothing matches and there is no default, you get an incident, same as exclusive. A join merges when all its incoming flows have been taken at least once, or when no other path can still reach it. That second rule is what lets a join wait for "whatever was started" without knowing in advance how many branches were taken.

**Event-based.** At least two outgoing flows, each to an intermediate catch event of type timer, message or signal. The instance waits at the gateway. The first event that fires wins, and the others can no longer fire.

## The rules I wrote down

The conditions are FEEL expressions that start with `=`. All of them use variables that must exist when the gateway is reached.

| Gateway | Flow | Condition |
|---------|------|-----------|
| Extra checks needed? | to Assess collateral | `= secured` |
| Extra checks needed? | to Verify income | `= employmentType = "self-employed" or loanAmount > 25000` |
| Extra checks needed? | **default**, straight to the join | none |
| Risk route? | to Rejected by checks | `= creditScore < 500 or identityVerified = false` |
| Risk route? | auto-approve, to the merge | `= creditScore >= 700 and identityVerified = true and loanAmount <= 10000` |
| Risk route? | **default**, to Underwriter review | none |
| Approved? | approved, to the merge | `= approved` |
| Approved? | **default**, to Rejected by underwriter | none |

Two design choices worth remembering:

- **Mutually exclusive conditions on the risk gateway.** Since the order of evaluation is a detail of how the XML is written, I made the reject and auto-approve conditions impossible to be true together (reject needs a score under 500 or a failed identity check, auto-approve needs a score of 700 or more and a passed one). The test suite checks this over a grid of scores, identity results and amounts. Anything in between, including every large loan, falls to the default and goes to a person.
- **The inclusive default goes straight from split to join.** "No extra checks" is a flow between the two gateways with no task in it, so there is no placeholder task. By the join rules above it should merge as soon as nothing else can reach it. That follows from the docs; I have not run it.

## The variable contract

Nothing sets variables yet. These are what the model expects. Mapping variables properly is day 6.

| Variable | Type | Comes from |
|----------|------|------------|
| `applicationId` | string | Start of the instance. Used as the correlation key for both offer messages. |
| `loanAmount` | number | Start of the instance |
| `secured` | boolean | Start of the instance |
| `employmentType` | string, for example `"self-employed"` | Start of the instance |
| `creditScore` | number | Result of the `check-credit-score` job |
| `identityVerified` | boolean | Result of the `verify-identity` job |
| `approved` | boolean | Result of the Underwriter review user task |

The variables page says a task's result is merged into the process instance, and that without an output mapping the whole result propagates. The two parallel checks write different variable names, so they cannot overwrite each other. Variable names are case-sensitive and `kebab-case` is not allowed, so I used `camelCase` throughout.

## The offer: why an event-based gateway

After the offer is sent, nothing in the process decides what happens next, the outside world does. That is the case for an event-based gateway, as opposed to an exclusive gateway, which decides from data that already exists. Three things can happen:

- a message named `loan-offer-accepted` is published, and the instance continues to Pay out loan;
- a message named `loan-offer-declined` is published, and the instance ends as Offer declined;
- 14 days pass (`P14D`), and the instance ends as Offer expired.

Both messages carry the correlation key expression `= applicationId`. The docs say the expression is evaluated when the event is activated, must give a string or a number, and that to correlate a message you publish it with that name and the same key value. For application `"A-1001"` the publisher sends the name `loan-offer-accepted` with the key `A-1001`. I did not publish anything. Publishing messages is day 24.

For timers, the docs say a timer never fires before its due date but may fire later under load.

## Questions answered (from the day 1 list)

- **3. How does an instance move from one element to the next?** Along sequence flows, and gateways decide which flows. Parallel takes all, exclusive takes the first match or the default, inclusive takes every match or the default, event-based waits for an event.
- **5. How do variables pass between tasks?** Partly: results of jobs and messages are merged into the instance and gateway conditions read them. Input and output mappings are day 6.
- Still open for day 7: 6 (what happens when a job worker fails) and 7 (how Operate helps with an incident).

## How to open and run it

- Open `bpmn/day04_loan_approval.bpmn` in Camunda Modeler. Click each gateway and check the default flow in the properties panel, and click the catch events to see the message names and the timer.
- Deploying needs a cluster, six job types, someone to complete the review task and something to publish the messages. None of that exists yet: workers are day 9, deployment day 7, messages day 24. Nothing was run against a live cluster.
- From the repo root: `python tools/validate_bpmn.py` and `pytest -q`.

## What was checked and what was not

- **Checked:** the model passes the structural validator, which today also checks gateway rules (a default flow must leave its gateway and carry no condition, an event-based gateway needs two or more flows to timer, message or signal catch events, a message catch event needs a named message with a correlation key). Both the new rules and the model have tests. bpmn-js 18.33.1 imported the model without warnings in headless Chromium and drew the picture above. bpmn-js is the library Camunda Modeler's canvas is built on, but it is not Camunda Modeler.
- **Checked, with a caveat:** the routing tests run the model's own conditions through a small Python stand-in that understands only the comparisons, `and`, `or` and literals used here. It tests my reading of the rules, not Camunda's FEEL engine. The real check is a process test against the engine, which comes with Camunda Process Test later.
- **Not verified:** opening the file in Camunda Modeler itself, and anything that needs a cluster (deployment, whether the engine accepts the model, token movement, the inclusive join behaviour, the timer and the message correlation).
- **Not verified:** what a condition does when one of its variables is missing. The docs page I read covers "no condition fulfilled", not "variable absent". The tests always set every variable.
- **Not verified:** how Tasklist captures `approved` when a user task has no form. Same open point as day 3, to settle with forms.
- **Not verified:** the model has no `modeler:executionPlatform` attributes, for the reason given on day 3. The conditions use `xsi:type="bpmn:tFormalExpression"` and the timer duration has none, both copied from the shapes in the docs' XML examples.
- **A docs slip, noted for later:** the inclusive gateway page says "disjunction (`and`) or conjunction (`or`)". That has the words the wrong way round, since `and` is the conjunction. The example expressions on the page are fine, and I used the usual meaning.

## Sources

Read on 2026-12-01 (Asia/Kolkata), docs version 8.10.

- [Exclusive gateways](https://docs.camunda.io/docs/components/modeler/bpmn/exclusive-gateways/)
- [Parallel gateways](https://docs.camunda.io/docs/components/modeler/bpmn/parallel-gateways/)
- [Inclusive gateways](https://docs.camunda.io/docs/components/modeler/bpmn/inclusive-gateways/)
- [Event-based gateways](https://docs.camunda.io/docs/components/modeler/bpmn/event-based-gateways/)
- [Message events](https://docs.camunda.io/docs/components/modeler/bpmn/message-events/)
- [Timer events](https://docs.camunda.io/docs/components/modeler/bpmn/timer-events/)
- [Variables](https://docs.camunda.io/docs/components/concepts/variables/)
