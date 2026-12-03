# Day 7: deploying, running and troubleshooting the week 1 loan approval

**Plan topic:** deployments, process instances, Operate, incidents and retries.
**Assignment:** deploy and troubleshoot a complete workflow.
**Model:** `bpmn/day07_loan_approval_week1.bpmn` (process id `loan-approval-week1`)
**Script:** `tools/camunda_ops.py`
**Runbook:** [day07_troubleshooting_runbook.md](day07_troubleshooting_runbook.md)

**Docs read:** the pages under Sources, all marked version 8.10 on docs.camunda.io, read on 2026-12-04 (Asia/Kolkata).

**Build targeted:** Camunda 8.10.x. The 8.10 release notes give 13 October 2026 as the 8.10 minor release date and list patch changelogs up to 8.10.12 (26 November 2026), so the alpha builds I noted on earlier days are no longer the newest thing on that page. **Nothing was run against any build.** Everything below that needs a cluster is written down, not executed.

## What I built

The week 1 deliverable: one loan application process that uses what days 3 to 6 covered. Two checks run in parallel, a script task turns the score into a risk band, an exclusive gateway routes, a person reviews under a reminder and a deadline, the applicant gets an offer that expires, and the payout can be rejected for a business reason.

![The week 1 loan approval model rendered with bpmn-js](diagrams/day07_loan_approval_week1.png)

It is a new model with its own process id, so `loan-approval` from day 4 and `conditional-routing` from day 6 stay as they were. The routing idea comes from day 6, the offer and its three answers from day 4, and the boundary events from day 5.

## Elements and job types

| Element | Type | Detail |
|---------|------|--------|
| Loan application received | none start event | Expects the variables below |
| Start both checks, Both checks done | parallel gateways | split and join |
| Check credit score | service task | job type `check-credit-score`, 3 retries, input and output mappings |
| Verify identity | service task | job type `verify-identity`, 3 retries, output `identityVerified` |
| Classify risk | script task | FEEL expression from day 6, result in `riskBand` |
| Which route? | exclusive gateway | two conditions and a default flow |
| Rejected by checks | none end event | high risk or identity not verified |
| Underwriter review | Camunda user task | `candidateGroups` `underwriters`, two boundary timers |
| Reminder due | boundary timer, non-interrupting | cycle, default `R3/P1D` |
| Remind underwriter, Reminder sent | service task and end event | job type `remind-underwriter`, 3 retries |
| Review deadline | boundary timer, interrupting | duration, default `P5D`, moves the work to the senior review |
| Senior underwriter review | Camunda user task | `candidateGroups` `senior-underwriters` |
| Approved? | exclusive gateway | two conditions, **no default flow** |
| Rejected by underwriter | none end event | |
| Send loan offer | service task | job type `send-loan-offer`, 3 retries |
| Applicant response? | event-based gateway | waits for one of the next three |
| Applicant accepts | message catch event | message `loan-offer-accepted` |
| Applicant declines | message catch event | message `loan-offer-declined` |
| Offer window over | timer catch event | duration, default `P14D` |
| Pay out loan | service task | job type `disburse-loan`, **5 retries**, output `payoutReference` |
| Payout rejected | boundary error event | error code `PAYOUT_REJECTED` |
| Loan paid out, Closed: payout rejected, Offer declined, Offer expired | none end events | the remaining outcomes |

Two merge gateways without names bring the two reviews, and the two ways to an offer, back together.

## The variable contract

| Variable | Type | Comes from | Notes |
|----------|------|------------|-------|
| `applicationId` | string | start | correlation key of both messages |
| `application` | context: `applicantName`, `loanAmount` (number), `employmentType` | start | |
| `reviewReminderCycle` | ISO 8601 repeating interval | start, optional | shortens Reminder due |
| `reviewDeadline` | ISO 8601 duration | start, optional | shortens Review deadline |
| `offerValidity` | ISO 8601 duration | start, optional | shortens Offer window over, and is passed to the offer worker |
| `creditScore`, `creditBureau` | number, string | output mappings of Check credit score | the worker returns `creditReport` |
| `identityVerified` | boolean | output mapping of Verify identity | the worker returns `identity.verified` |
| `riskBand` | `"low"`, `"medium"`, `"high"`, `"unknown"` | Classify risk | |
| `approved` | boolean | completion of either review task | read by Approved? |
| `payoutReference` | string | output mapping of Pay out loan | the worker returns `payout.transactionId` |

## Routing rules

Conditions are evaluated in XML order, and the default flow is taken when none is fulfilled.

| Gateway | Flow | Condition |
|---------|------|-----------|
| Which route? | to Rejected by checks | `= riskBand = "high" or identityVerified = false` |
| Which route? | straight to the offer | `= riskBand = "low" and identityVerified = true and not(application.employmentType = "self-employed") and is defined(application.loanAmount) and application.loanAmount <= 10000` |
| Which route? | default, to Underwriter review | none |
| Approved? | Yes | `= approved = true` |
| Approved? | No | `= approved = false` |

## Timers

| Event | Expression | Default | Short value for a try-out |
|-------|-----------|---------|---------------------------|
| Reminder due | `=get or else(reviewReminderCycle, "R3/P1D")` | three reminders, one a day | `R2/PT1M` |
| Review deadline | `=get or else(reviewDeadline, "P5D")` | five days | `PT5M` |
| Offer window over | `=get or else(offerValidity, "P14D")` | fourteen days | `PT10M` |

The timer page says a timer expression may be static or FEEL, is evaluated when the catch event is activated, and must give an ISO 8601 string or a temporal value. So the short values have to be in the instance **before** the instance reaches the waiting element, which is why they are start variables. It also says a timer never fires early but may fire late. A non-interrupting boundary timer may be a duration, a cycle or a date; an interrupting one a duration or a date.

## Design choices worth remembering

- **Approved? has no default flow on purpose.** If a review is completed without a boolean `approved` (a missing variable, or the string `"yes"`), a default flow would quietly reject or approve a loan. Without one the instance should stop with an incident that a person can fix. The price is an incident for a simple input slip.
- **A missing `identityVerified` goes to a person.** The auto route needs `identityVerified = true`, the reject route needs `= false`, and anything missing falls to the default flow.
- **The deadline escalates instead of rejecting.** An applicant should not lose a loan because nobody looked at it.
- **Defaults live in the model.** `get or else` keeps the production values in one place and lets a test run shorten them without a second copy of the model.
- **Business rejection and technical failure are different things.** "The bank refuses this payout" is the BPMN error `PAYOUT_REJECTED` and has a modelled path. "The bank is unreachable" is a failed job with retries, and an incident when they run out. Pay out loan has more retries (5) than the others because I would rather wait than ask a person.
- **Workers must be idempotent.** The job workers page says a job whose activation times out is handed out again without using up a retry, so work can happen twice. For `disburse-loan` that means paying twice unless the worker uses `reference` to detect a repeat.

## Deployments, versions and instances

- A deployment is a `POST /v2/deployments` with one or more files as `resources` parts of a multipart body. The page describes it as atomic. The answer carries a deployment key and, for each process, its id, version and definition key.
- Deploying a changed model creates a new version. Instances that are already running stay on their version by default, new ones use the latest. Moving a running instance is a migration, through the REST API or Operate.
- An instance is started with `POST /v2/process-instances`, here by process id without a version, which means the latest. The answer carries the `processInstanceKey`.
- The search endpoints are **eventually consistent**: something that just happened may take a moment to show up.

## The script

`tools/camunda_ops.py` uses only the Python standard library. It reads its settings from the environment (names are the script's own, see `.env.example`):

| Variable | Meaning |
|----------|---------|
| `CAMUNDA_REST_URL` | base URL including `/v2`, default `http://localhost:8080/v2` |
| `CAMUNDA_USERNAME`, `CAMUNDA_PASSWORD` | basic authentication, when it is turned on |
| `CAMUNDA_ACCESS_TOKEN` | bearer token, wins over the two above |

The authentication page says Camunda 8 Run and Docker Compose have no authentication by default, Helm uses basic authentication by default, and SaaS needs an OIDC bearer token. The script does not fetch tokens; that is day 8's subject.

It validates BPMN files before sending them, retries only the `503` with `RESOURCE_EXHAUSTED` in its title (backpressure, which the deploy page says to retry after a backoff), never follows a redirect, and prints keys you need for the next command.

## How to run it (documented, not executed)

I have not run any of the steps in this section against a live cluster. Only `deploy --dry-run` works without one, and that I did run.

1. Download Camunda 8 Run for 8.10 from `https://downloads.camunda.cloud/release/camunda/c8run/8.10/`, unpack it and start it with `./start.sh` (or `./c8run start`). `./shutdown.sh` stops it. Operate is at `http://localhost:8080/operate`.
2. From the repo root, check the connection and deploy:

```bash
python tools/camunda_ops.py deploy --dry-run   # validates, sends nothing
python tools/camunda_ops.py topology           # does the API answer?
python tools/camunda_ops.py deploy             # sends the week 1 model
```

3. Save this as `start.json`. The amount is above the automatic limit, so the application goes to a person. The three timer values are short ones for a try-out.

```json
{ "applicationId": "A-7001",
  "application": { "applicantName": "Ada", "loanAmount": 18000, "employmentType": "employed" },
  "reviewReminderCycle": "R2/PT1M",
  "reviewDeadline": "PT5M",
  "offerValidity": "PT10M" }
```

```bash
python tools/camunda_ops.py start --variables @start.json
```

4. Stand in for the workers. Save these job results as `credit.json`, `identity.json` and `payout.json`:

```json
{ "creditReport": { "score": 720, "bureau": "ExampleBureau" } }
```

```json
{ "identity": { "verified": true } }
```

```json
{ "payout": { "transactionId": "T-1" } }
```

Each `activate` prints a `jobKey`. Put it where `$JOB_KEY` stands.

```bash
python tools/camunda_ops.py activate check-credit-score
python tools/camunda_ops.py complete-job $JOB_KEY --variables @credit.json
python tools/camunda_ops.py activate verify-identity
python tools/camunda_ops.py complete-job $JOB_KEY --variables @identity.json
```

5. Be the underwriter. Wait a minute first if you want to see a reminder. Complete the task before the five minutes are up, or it moves to the senior review, which is completed the same way with its own key. Every reminder that fired is its own `remind-underwriter` job on a side path, and the instance stays active until each of them is completed too.

```bash
python tools/camunda_ops.py tasks --instance $INSTANCE_KEY
python tools/camunda_ops.py activate remind-underwriter          # only after a reminder fired
python tools/camunda_ops.py complete-job $JOB_KEY
python tools/camunda_ops.py complete-task $USER_TASK_KEY --variables '{"approved": true}'
```

6. Send the offer, accept it as the applicant, pay out. The publish call keeps the message for an hour (`timeToLive` is in **milliseconds**, and the API default is 0), so it is not lost if it arrives a moment early.

```bash
python tools/camunda_ops.py activate send-loan-offer
python tools/camunda_ops.py complete-job $JOB_KEY
python tools/camunda_ops.py publish loan-offer-accepted A-7001 --ttl-ms 3600000
python tools/camunda_ops.py activate disburse-loan
python tools/camunda_ops.py complete-job $JOB_KEY --variables @payout.json
python tools/camunda_ops.py instances                            # the instance should be gone from the active list
```

When something does not behave like this, go to the [runbook](day07_troubleshooting_runbook.md).

## What I learned

- Deploying is the easy part. Most of troubleshooting is knowing what an instance is **waiting for**: a job nobody activates, a user task nobody completed, a message that never matched, or an incident.
- Only the last of those shows up as an incident. A process with no worker running can look healthy.
- Resolving a job incident is two steps through the API, give the job retries and then resolve. Resolving says "try again", it does not check that the cause is gone.
- A failed job with variables writes them only to the task's local scope. A completed job merges them upwards. An error thrown by a worker puts its variables at the scope of the catch event.
- A timer expression is read when the element is activated, so a timer has to be configured by variables that exist by then.
- The unit of a message's time-to-live is milliseconds. That closes an open point from day 5.

## Questions answered (from the day 1 list)

- **1. What is the difference between a BPMN model and the engine that runs it?** The model is a file. Deploying it gives the engine a versioned process definition, and each instance is one execution of one version that the engine keeps state for.
- **2. What does Zeebe do?** It is the workflow engine inside Camunda 8: it runs instances, creates jobs and hands them to workers, and raises an incident when it cannot go on.
- **6. What happens when a job worker fails?** If it reports a failure with retries left above zero, the job is handed out again, after the retry back off if one was given. At zero or below, an incident is raised and the job waits. If the worker just dies, the activation times out and the job is reassigned without using up a retry. A business problem is reported as a BPMN error instead, which a boundary error event catches; uncaught, it becomes an incident.
- **7. How does Operate help investigate an incident?** On the process instance page the diagram marks the element with the incident, the Incidents tab at the bottom shows the error message, variables can be added or edited, and Retry resolves the incident and triggers another attempt. It does not check that the cause is fixed. The runbook has the steps.
- **From day 3, how is a user task picked up?** Partly. Through the API: search for user tasks in state `CREATED` and complete one with variables. The user tasks page says current Tasklist releases do not use candidate users or groups for visibility or assignment; authorizations decide that. I did not read or try the Tasklist screens.

## What was checked and what was not

- **Checked:** the model passes `tools/validate_bpmn.py`. `tests/test_day07_week1_loan.py` covers its structure, job types, mappings, both gateways, timers, messages, diagram, these docs and the `Day-7` folder.
- **Checked:** the model parses with `bpmn-moddle` 10.4.0 and `zeebe-bpmn-moddle` 2.0.1 without warnings. `bpmnlint` 12.2.0 with `bpmnlint-plugin-camunda-compat` 2.63.1, configuration `camunda-cloud-8-10`, reports no errors and two warnings: the two user tasks have no form definition. This lint run was a one-off and is not in the repo or in CI. bpmn-js 18.33.1 imported the model without warnings in headless Chromium and drew the picture above.
- **Checked, with a caveat:** the model's expressions run through the stand-in in `tools/feel_subset.py`, which is **not** Camunda's FEEL engine. The tests assume that a gateway takes the first true condition and that a `null` condition raises an incident.
- **Checked, with a caveat:** `tools/camunda_ops.py` is tested against a fake HTTP server on this machine. The tests show what it sends and how it reacts to answers I made up from the API pages. Every command shown in this doc and the runbook is checked to be accepted by its argument parser.
- **Not verified:** anything on a live cluster, including whether the engine accepts the deployment, timers firing, message correlation, job activation, incidents, the error boundary event, Operate, and the Camunda 8 Run steps above.
- **Not verified:** opening the file in Camunda Modeler itself. As on earlier days the model has no `modeler:executionPlatform` attributes, so Modeler may ask which platform it targets.
- **Not verified:** whether the first firing of the reminder cycle is one interval after the task starts. The try-out values assume it.
- **Not verified:** authentication against a cluster with authorizations turned on, and the permissions each call needs there.

## Sources

Read on 2026-12-04 (Asia/Kolkata), docs version 8.10.

- [8.10 release notes](https://docs.camunda.io/docs/reference/announcements-release-notes/8100/8100-release-notes/)
- [Create deployment](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-deployment/)
- [Create process instance](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-process-instance/)
- [Search process instances](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/search-process-instances/)
- [Activate jobs](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/activate-jobs/)
- [Complete job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/complete-job/)
- [Throw error for job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/throw-job-error/)
- [Search user tasks](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/search-user-tasks/)
- [Complete user task](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/complete-user-task/)
- [Publish message](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/publish-message/)
- [REST API authentication](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/orchestration-cluster-api-rest-authentication/)
- [Job workers](https://docs.camunda.io/docs/components/concepts/job-workers/)
- [Incidents](https://docs.camunda.io/docs/components/concepts/incidents/)
- [Service tasks](https://docs.camunda.io/docs/components/modeler/bpmn/service-tasks/)
- [Timer events](https://docs.camunda.io/docs/components/modeler/bpmn/timer-events/)
- [User tasks](https://docs.camunda.io/docs/components/modeler/bpmn/user-tasks/)
- [FEEL: boolean functions](https://docs.camunda.io/docs/components/modeler/feel/builtin-functions/feel-built-in-functions-boolean/)
- [Versioning process definitions](https://docs.camunda.io/docs/components/best-practices/operations/versioning-process-definitions/)
- [Camunda 8 Run: install and start](https://docs.camunda.io/docs/self-managed/quickstart/developer-quickstart/c8run/install-start/)
- [Camunda 8 Run: configuration](https://docs.camunda.io/docs/self-managed/quickstart/developer-quickstart/c8run/configuration/) (search excerpt only)

The gateway, message event and error event behaviour comes from the pages listed on days 4 and 5.
