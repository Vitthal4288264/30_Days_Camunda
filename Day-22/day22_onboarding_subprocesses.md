# Day 22: call activities, embedded subprocesses and event subprocesses: customer onboarding

**Plan topic:** call activities, embedded subprocesses, event subprocesses.
**Assignment:** design reusable customer onboarding processes.
**Models:** `bpmn/day22_customer_onboarding.bpmn` (process id `customer-onboarding`), `bpmn/day22_identity_verification.bpmn` (process id `identity-verification`), and the day 9 model `bpmn/day09_customer_validation.bpmn` (process id `customer-validation`), reused as it is.

**Docs read:** the pages under Sources, all marked version 8.10 on docs.camunda.io, read on 2026-12-19 (Asia/Kolkata). Nothing was deployed, so no build is targeted. The 8.10 pages call themselves the latest docs; I did not check which patch or alpha build they track.

**Verification, plainly:**

- The models pass the repo's structural validator, which learned five new rules today (see below). 70 new tests pass: 54 on the validator rules and the models, 16 on the notes, the pictures, the progress records and the `Day-22` snapshot. The whole suite is 640 tests.
- Both new models import into `bpmn-moddle` 10.4.0 with `zeebe-bpmn-moddle` 2.1.0 without warnings, and the call activity attributes are read as real Zeebe properties, not left over as unknown attributes. They render in bpmn-js 18.33.1 without warnings (the pictures below). That is not Camunda Modeler.
- **Nothing was run against a Camunda cluster.** Every statement about what the engine does comes from the docs pages, or is marked as my reading.

## What I built

A customer registers. The onboarding process checks the customer, checks identity, and opens the account. It can also be withdrawn, be told about new contact details, or time out, at any moment.

![The customer onboarding model rendered with bpmn-js](diagrams/day22_customer_onboarding.png)

| Process | Role | Called from |
|---------|------|-------------|
| `customer-onboarding` | The parent. Owns the order of the steps and the three things that can happen at any time. | Started by a client |
| `identity-verification` | New and reusable: one job, then either "verified" or a business error. | Call activity "Verify identity" |
| `customer-validation` | Day 9, **unchanged**. The same `validate-customer` job type, so the Java worker of day 9 and the Python worker of day 16 serve it as before. | Call activity "Validate customer" |

![The identity verification model rendered with bpmn-js](diagrams/day22_identity_verification.png)

## The three constructs, as I understand them from the 8.10 pages

| | Embedded subprocess | Call activity | Event subprocess |
|---|---|---|---|
| What it is | A group of elements inside the same process | A call to another process, which runs as its **own instance** | A subprocess that is **started by an event**, not by a sequence flow |
| Where it is defined | In the parent model | In a separate model, so other processes can call it too | In the parent model, at process level or inside an embedded subprocess |
| Start | Exactly one none start event | The called process's none start event (other start events are ignored) | Exactly one start event: timer, message, error, signal or escalation |
| Ends | When its last element completes | When the called instance completes | When its own flow ends |
| Variables | New scope in the same instance. Local variables are dropped when it completes, unless an output mapping hands them on. | New instance, new scope. What goes in and what comes back is set by mappings and two switches. | Sits inside the scope, so it can read and change the scope's local variables. Its own local variables are dropped unless mapped out. |
| Boundary events | Yes | Yes | Not applicable: it is the event handler |

Three details I would have guessed wrong:

- A **collapsed** subprocess is only a way of drawing. The page says to use a call activity when you want a reusable process, and that the drill-down link of a collapsed subprocess cannot point at another process.
- An interrupting event subprocess ends **all** active instances of its scope, including non-interrupting event subprocesses that are still running. A non-interrupting one may fire again and again; an interrupting one only once. And once an event subprocess has fired, its scope does not complete until that event subprocess is done.
- With a call activity, the data crosses a real boundary. By default everything the call activity can see goes into the child (`propagateAllParentVariables`), and everything the child holds comes back (`propagateAllChildVariables`). Both are on unless switched off.

## Design choices worth remembering

**Call activity or embedded subprocess?** The two checks (customer, identity) are call activities because other processes will want them too: an order process could call identity verification for a large order. "Open account" is an embedded subprocess because it makes sense only inside onboarding. It is a group of steps that I want one boundary around, and, below, one local event handler inside.

**A narrow data contract.** Both call activities set `propagateAllParentVariables="false"` and map in exactly what the child needs. That is a choice, not a docs recommendation. The reason is privacy: the identity check receives `customerId` and `documentType`, not the e-mail address or name. The output mappings do the same on the way back: the validation call returns `customerValid` and `customerValidationErrors`, the identity call returns `identityVerified` and `identityCheckId`, and nothing else the children happened to write (the tests plant such variables and check they stay behind). One trap from the page: if you switch off `propagateAllChildVariables` and also define no output mapping, **nothing** comes back. I kept that flag on and narrowed with output mappings, as the page advises.

**Two binding types on purpose.** "Validate customer" uses the default, `latest`: the day 9 process is shared and may be re-deployed on its own schedule. "Verify identity" uses `deployment`, the version deployed together with the calling process, so a running onboarding keeps calling the identity process it shipped with. The cost is that both models have to be in **one deployment**, which the deploy command below does. The docs link a best practice page on choosing the binding type; I did not read it, so this choice is not backed by it.

**Business error across the call.** The identity process ends in an **error end event** with code `IDENTITY_REJECTED`; the parent has an error **boundary event** with the same code on the call activity. The error events page says that when an instance was created by a call activity, an error can also be caught in the calling parent instance, which is what I rely on. The variables page says an error end event does not propagate variables through output mappings, and the error events page describes passing variables with an error only for the throw-error client command of a job. So I model the parent as learning "rejected" and nothing more. I did **not** use an escalation across the call: the escalation page says only that an escalation is caught by the nearest parent flow scope and does not mention call activities, so I could not confirm it works across an instance boundary. A test checks the two error codes agree, because a typo there would not be flagged by the validator and would only surface as an incident at run time.

**Why event subprocesses for the three "any time" cases.** A withdrawal can arrive while the customer is being validated, while identity is being checked, or in the middle of opening the account. A boundary event covers one activity; I would need one on every step, and none for the gaps between them. An event subprocess watches the whole scope for as long as the scope is active.

| Event subprocess | Trigger | Interrupting? | What it does | Ends as |
|---|---|:-:|---|---|
| Applicant withdraws | message `onboarding-withdrawn` | yes | Cancel onboarding (`cancel-onboarding`); everything else in the instance is terminated first | Onboarding withdrawn |
| Applicant updates contact details | message `contact-details-updated` | no | Update contact details (`update-contact-details`); the main flow carries on, and it can fire repeatedly | Contact details updated |
| Onboarding deadline | timer, duration `PT72H` | yes | Escalate stuck onboarding (`escalate-onboarding`); everything else is terminated first | Onboarding timed out |
| Account already exists (inside "Open account") | error `ACCOUNT_ALREADY_EXISTS` | yes (an error one must be) | Link existing account (`link-existing-account`) | Account linked |

**Messages.** Both message names are unique and correlate on `= customer.customerId`. The message page exempts a message from needing a correlation key only when it is used by message start events of a process. I read the start event of an event subprocess as not being one, because it waits inside a running instance and needs a key to find it, so I gave both a key and made the validator ask for one. That is my reading, not a sentence from the page.

**The local event subprocess.** The error page says an error is caught by the first matching event going up the scope hierarchy, so `ACCOUNT_ALREADY_EXISTS` thrown by "Create account" is caught by the event subprocess inside "Open account" before it could reach anything in the parent. After "Link existing account" I expect the embedded subprocess to complete and the instance to go on to "Customer onboarded", skipping the welcome message. The docs I read say the scope waits for the event subprocess to finish; they do not spell out that the outgoing flow is then taken, so this is **my reading**. It is also a business question: should someone with an existing account get a welcome message? The stand-in walk in the tests encodes my reading and a test says so in a comment.

**Variables inside "Open account".** The subprocess has an input mapping that creates a **local** `welcomeAddress` from `customer.email`, and no output mapping, so the address disappears when the subprocess completes. "Create account" writes `accountId` with no output mapping, and the variables page says such a result travels up to the parent scope as soon as the task completes, not when the subprocess does. Both are in the tests.

## Job types and variables

| Job type | Element | Worker today |
|---|---|---|
| `validate-customer` | in `customer-validation` | Java (day 9, 10) and Python (day 16) |
| `check-identity-documents` | Check identity documents | none yet |
| `create-account` | Create account | none yet |
| `send-welcome-message` | Send welcome message | none yet |
| `link-existing-account` | Link existing account | none yet |
| `cancel-onboarding` | Cancel onboarding | none yet |
| `update-contact-details` | Update contact details | none yet |
| `escalate-onboarding` | Escalate stuck onboarding | none yet |

| Variable | Set by | Used by |
|---|---|---|
| `customer` (object: `customerId`, `name`, `email`, `country`) | the client, at start | validation call; message correlation key; `welcomeAddress` |
| `documentType` | the client, at start | identity call |
| `customerValid`, `customerValidationErrors` | `validate-customer`, mapped out of the call | the "Customer valid?" gateway |
| `identityVerified`, `identityCheckId` | `check-identity-documents`, mapped out of the call; `identityVerified` also drives the child's own gateway | the parent's later steps |
| `accountId` | `create-account` or `link-existing-account` | later steps; visible in the parent at once |

## What the validator learned

The validator in `tools/validate_bpmn.py` had no rules for these elements, and an event subprocess would have been reported as having no incoming flow. New rules, each with a small broken model in `tests/test_day22_onboarding.py`:

- **Call activity:** needs `zeebe:calledElement` with a `processId`; `bindingType` must be `latest`, `deployment` or `versionTag`, and `versionTag` needs its tag; the two propagate flags are `true` or `false`.
- **Call targets:** a static `processId` must be defined by some model in the repo (`bpmn/` or a `Day-*` snapshot). An expression cannot be resolved without running, so it is skipped.
- **Embedded subprocess:** exactly one start event, and it is a none start event.
- **Event subprocess:** no sequence flow in or out; exactly one start event, a timer, message, error, signal or escalation event; an error one must be interrupting; no two error (or escalation) event subprocesses with the same code, or two catch-alls, in one scope; a timer start is checked like any timer. I did **not** carry over the boundary rule that an interrupting timer may not be a cycle, because the event subprocess page does not state it (its one timer example is an interrupting duration).
- **Message start of an event subprocess:** held to the same name and correlation key rule as other message catch events (my reading, above).

## How to open and run it

- Open the three `.bpmn` files in Camunda Modeler. Click "Verify identity" and look at the called element and the mappings; click the dashed start events of the event subprocesses to see which are interrupting.
- Without a cluster, from the repo root: `python tools/validate_bpmn.py`, `pytest -q`, and `python tools/camunda_ops.py deploy --dry-run bpmn/day09_customer_validation.bpmn bpmn/day22_identity_verification.bpmn bpmn/day22_customer_onboarding.bpmn`. The dry run does not send anything.
- With a local cluster (**documented, not executed**): deploy the three files in one request (drop `--dry-run`), then
  `python tools/camunda_ops.py start --process-id customer-onboarding --variables '{"customer": {"customerId": "C-100", "name": "Asha Rao", "email": "asha@example.com", "country": "IN"}, "documentType": "PASSPORT"}'`.
  Start the day 9 worker for `validate-customer`. The other seven job types have no worker yet; stand in for them with `activate` and `complete-job` of the same script, as on day 7. Complete `check-identity-documents` with `{"identityVerified": true, "identityCheckId": "ID-1"}`, or with `{"identityVerified": false}` to see the child end with its error.
- Withdraw an instance: `python tools/camunda_ops.py publish onboarding-withdrawn C-100 --ttl-ms 3600000`. The key is the customer's `customerId`. Send `contact-details-updated` the same way to see the non-interrupting handler. When the subscription of an event subprocess opens is something I have not checked, so publish with a time-to-live as on day 5.
- Credentials for a secured cluster come from environment variables, see `.env.example`.

## What I learned

- A call activity is a **second process instance** with its own variables, not a box on the canvas. That is why the mappings matter, and why a boundary event on it can end the child too.
- Data crossing a call activity is easiest to reason about when both directions are narrowed explicitly. The defaults pass everything, both ways.
- An event subprocess is a boundary event that lives inside the scope instead of on its edge. That is what lets it cover every step, and read the scope's local variables.
- "Interrupting" decides what happens to the rest of the scope. For a withdrawal I want everything stopped; for a contact update I want nothing stopped. Same trigger type, opposite choice.
- A rule in the docs I would have missed: an error boundary event or error event subprocess must be interrupting.

## Questions answered

- **When do I pick a call activity over an embedded subprocess?** When another process might want the same steps, or when it should be deployed and versioned on its own. Otherwise a subprocess, with a collapsed view for readability.
- **What does a call activity give back to its caller?** By default everything the child holds; with output mappings only the mapped variables; with the child-variable switch off and no mapping, nothing.
- **Can an error travel from a called process to its caller?** Yes, per the error events page, and I used that. Escalation across the same boundary: not confirmed by the page, so not used.
- **What does an interrupting event subprocess do to the rest of the process?** It terminates every active instance of its scope, other event subprocesses included.
- **Where do variables set inside a subprocess end up?** Task results go up to the parent scope as soon as the task completes. Local variables made by input mappings stay inside and are dropped when the scope is left.

## What was checked and what was not

- **Checked:** the structural validator on all models (50 files after today, counting the `Day-*` snapshot copies), the tests of this day, and a mutation check by hand: I broke the models five ways (a different error code in the parent, the parent-variable switch back on, a message without its key, a call to a process nobody defines, an event subprocess without a trigger) and each time at least two tests failed, restoring the files after. The stand-in walk follows the models and applies the mappings as the pages describe; it is **not** the engine.
- **Checked, with a caveat:** the diagram information. Tests check every element and flow has a shape or edge, and every child is drawn inside its subprocess. bpmn-js drew them without warnings. I looked at the pictures; I did not open the files in Camunda Modeler.
- **A test of an earlier day changed.** The day 7 snapshot test demanded that `Day-7/validate_bpmn.py` be byte-identical to `tools/validate_bpmn.py`, which cannot stay true once the validator grows. It now keeps the exact comparison for the other copied files and instead checks that the day 7 copy of the validator still runs and gives the same verdict as the current one on the day 7 model. A snapshot is the work as of its day, so I did not rewrite the old copy.
- **Not verified, needs a cluster:** deploying the three models together and the `deployment` binding resolving the child; the child instance being created and its variables coming back as mapped; the error crossing the call and being caught by the boundary event; an interrupting event subprocess terminating a running call activity **and the child instance under it** (the call activity page says this for a boundary event; I assumed the same for an event subprocess); the 72 hour timer being armed when the instance starts (the timer page I read describes timer start events of processes, not of event subprocesses, so I relied on the event subprocess page); message correlation into an event subprocess and the correlation key requirement; the embedded subprocess completing after its error event subprocess.
- **Not used, deliberately:** the 8.10 business ID setting of call activities. Without it, a child inherits its parent's business ID if the parent has one. The models set none.
- **Not read:** the best practice page on resource binding types, and the Operate view of call activities (day 28).

## Sources

Read on 2026-12-19 (Asia/Kolkata), docs version 8.10.

- [Call activities](https://docs.camunda.io/docs/components/modeler/bpmn/call-activities/)
- [Embedded subprocess](https://docs.camunda.io/docs/components/modeler/bpmn/embedded-subprocesses/)
- [Event subprocess](https://docs.camunda.io/docs/components/modeler/bpmn/event-subprocesses/)
- [Error events](https://docs.camunda.io/docs/components/modeler/bpmn/error-events/)
- [Escalation events](https://docs.camunda.io/docs/components/modeler/bpmn/escalation-events/)
- [Message events](https://docs.camunda.io/docs/components/modeler/bpmn/message-events/)
- [Timer events](https://docs.camunda.io/docs/components/modeler/bpmn/timer-events/)
- [Variables (scopes, propagation by element, mappings)](https://docs.camunda.io/docs/components/concepts/variables/)
