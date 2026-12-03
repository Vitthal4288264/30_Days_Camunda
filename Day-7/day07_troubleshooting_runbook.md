# Day 7: troubleshooting runbook for the week 1 loan approval

For process `loan-approval-week1`. The model and how to run it are in [day07_deploy_and_troubleshoot.md](day07_deploy_and_troubleshoot.md).

**Not verified:** nothing in this runbook has been run against a live cluster. It is written from the 8.10 docs pages under Sources. Where the docs did not settle something, it says so.

Run the commands from the repo root. Replace `$INSTANCE_KEY`, `$INCIDENT_KEY`, `$JOB_KEY` and `$USER_TASK_KEY` with keys the commands print.

## First checks

```bash
python tools/camunda_ops.py topology                              # does the API answer at all?
python tools/camunda_ops.py instances --with-incidents            # which instances have an incident?
python tools/camunda_ops.py incidents --instance $INSTANCE_KEY    # what is it, on which element, which job?
python tools/camunda_ops.py jobs --instance $INSTANCE_KEY         # is a job waiting, failed or done?
python tools/camunda_ops.py tasks --instance $INSTANCE_KEY        # is it waiting for a person?
```

Searches are eventually consistent, so repeat one before concluding that something is missing. `instances` lists active instances only.

## Where is it stuck?

| What you see | Likely cause | Section |
|--------------|--------------|---------|
| Incident of type `JOB_NO_RETRIES` | a worker failed the job until no retries were left | 1 |
| Incident at Approved? | the review gave no boolean `approved` | 2 |
| Incident when a review or the offer wait begins | a timer variable that is not ISO 8601 | 3 |
| No incident, a job just sits there | no worker for that job type | 4 |
| No incident, waiting at Applicant response? | the message did not correlate, or was never published | 5 |
| Incident of type `UNHANDLED_ERROR_EVENT` | a worker threw an error code nothing catches | 6 |
| The same incident on every instance | the model is wrong | 7 |
| The script prints `error:` | connection, credentials or a bad request | 8 |

## 1. A job ran out of retries

An incident is raised when a job is failed with zero or fewer retries left, and the job is not retried until the incident is resolved. To provoke it on Pay out loan (job type `disburse-loan`):

```bash
python tools/camunda_ops.py activate disburse-loan
python tools/camunda_ops.py fail-job $JOB_KEY --retries 0 --message "bank API unreachable"
```

To fix it:

1. Read the error message on the incident and remove the cause.
2. **For a payout, first find out whether the money already moved.** Jobs can be worked on more than once.
3. If a variable is wrong, correct it (see section 2 for the command).
4. Give the job retries and resolve the incident. Through the API these are two calls, and `resolve --job` makes both.
5. Make sure a worker is connected, or activate the job by hand.

```bash
python tools/camunda_ops.py incidents --instance $INSTANCE_KEY
python tools/camunda_ops.py resolve $INCIDENT_KEY --job $JOB_KEY --retries 3
python tools/camunda_ops.py activate disburse-loan
```

If the failure is temporary, the worker should not get this far. It fails the job with retries left and a back off, so the next attempt waits:

```bash
python tools/camunda_ops.py fail-job $JOB_KEY --retries 4 --message "bank API timeout" --backoff-ms 30000
```

8.10 adds job leases. The script does not request one. If a worker did, completing, failing or throwing an error needs its lease token, which the script cannot send. The update job page says an update without a token always applies, so `resolve --job` should still be able to reset retries.

## 2. Approved? has no boolean decision

The review was completed without `approved`, or with something like `"yes"`. The gateway has no default flow, so the instance should stop with an incident. To provoke it:

```bash
python tools/camunda_ops.py complete-task $USER_TASK_KEY --variables '{"approved": "yes"}'
```

Ask the underwriter what the decision was. Do not guess it. Then set the variable and resolve. There is no job here, so no `--job`:

```bash
python tools/camunda_ops.py incidents --instance $INSTANCE_KEY
python tools/camunda_ops.py set-variables $INSTANCE_KEY --variables '{"approved": true}'
python tools/camunda_ops.py resolve $INCIDENT_KEY
```

**Not verified:** which error type the engine reports. The search incidents page lists `CONDITION_ERROR` and `EXTRACT_VALUE_ERROR` among others, and the Operate guide shows a condition that evaluated to `null` listed as an extract value error. A missing variable and a wrong-typed one may not give the same type.

## 3. A timer variable that is not ISO 8601

For example the instance was started with `"reviewDeadline": "5 days"`. A timer expression is evaluated when the element is activated, and the incidents page says a timer expression with the wrong type raises an incident. I expect it when the instance reaches Underwriter review, or Applicant response? for a bad `offerValidity`.

```bash
python tools/camunda_ops.py set-variables $INSTANCE_KEY --variables '{"reviewDeadline": "P5D"}'
python tools/camunda_ops.py resolve $INCIDENT_KEY
```

Useful forms: `PT5M` five minutes, `P5D` five days, `R3/P1D` three times, one day apart (for the reminder).

**Not verified:** the error type, which element the incident sits on, and that resolving after the fix continues the instance. I also infer, from the expression being read at activation, that changing the variable does not move a timer that is already waiting.

## 4. No incident, but nothing happens at a service task

A job waits until a worker for its type asks for it. With no worker there is no failure, so there is no incident, and the instance looks healthy. The same is true after you resolve a job incident with no worker connected: the incident does not come back although the cause may still be there.

```bash
python tools/camunda_ops.py jobs --instance $INSTANCE_KEY
python tools/camunda_ops.py activate send-loan-offer
```

Job types in this model: `check-credit-score`, `verify-identity`, `remind-underwriter`, `send-loan-offer`, `disburse-loan`. They are case-sensitive.

If the main path is finished but the instance is still active, look for `remind-underwriter` jobs. Each reminder that fired runs on its own side path, and the instance cannot complete before they do.

If `activate` returns nothing although a job is listed, another worker may be holding it. It comes back when that activation times out, which does not use up a retry. The script activates for five minutes unless you pass `--timeout-ms`.

## 5. Waiting at Applicant response? although the message was sent

Message correlation needs all of these to fit. Check, in this order:

1. **Name:** `loan-offer-accepted` or `loan-offer-declined`, exactly.
2. **Correlation key:** the value of this instance's `applicationId`, for example `A-7001`.
3. **Time-to-live:** `timeToLive` is in milliseconds and defaults to 0. A message with no time-to-live that arrives before the instance is waiting is discarded.
4. **Too late:** if `offerValidity` has passed, the instance ended as Offer expired and is no longer active.

Then publish the one answer the applicant really gave, one of:

```bash
python tools/camunda_ops.py publish loan-offer-accepted A-7001 --ttl-ms 3600000
python tools/camunda_ops.py publish loan-offer-declined A-7001 --ttl-ms 3600000
```

## 6. A business error nothing catches

Pay out loan catches exactly one error code:

```bash
python tools/camunda_ops.py throw-error $JOB_KEY PAYOUT_REJECTED --message "account closed"
```

That ends the instance as Closed: payout rejected. A different code, or this code thrown on another job, is not caught and raises an incident. From its name I expect the type `UNHANDLED_ERROR_EVENT`, one of the listed values. Fix the worker first.

**Not verified:** whether giving that job retries and resolving lets a worker activate it again. If it does not, cancel the instance (section 7) and handle the application by hand.

## 7. The model itself is wrong

Fix the model and deploy it. That creates a new version. New instances use it; instances already running stay on their version unless they are migrated, in Operate or through the REST API. The script does not migrate.

```bash
python tools/camunda_ops.py deploy
```

Cancelling is the last resort, because a new instance repeats the work from the start, including checks and offers that already went out:

```bash
python tools/camunda_ops.py cancel $INSTANCE_KEY
python tools/camunda_ops.py start --variables @start.json
```

## 8. The script prints an error

| Message | Meaning |
|---------|---------|
| `cannot reach ... Is the cluster running?` | nothing is listening at `CAMUNDA_REST_URL`, or the network refused it |
| `HTTP 401` or `HTTP 403` | credentials are missing or wrong, or the user lacks a permission |
| `did not answer with JSON` | `CAMUNDA_REST_URL` points at something else, such as a web page |
| `HTTP 503 RESOURCE_EXHAUSTED` | backpressure, after the script already retried three times |
| `failed validation` | the BPMN file did not pass `tools/validate_bpmn.py`, nothing was sent |
| `HTTP 404` on a key | most likely a wrong key, or the job, task or instance is already finished |

## The same in Operate

1. Click the process instance key of the instance with the incident. The diagram marks the element.
2. Open the **Incidents** tab in the bottom panel and read the error message.
3. Under Variables, edit or add the variable that is wrong, and save it with the checkmark.
4. Select **Retry** at the top right.

Retry marks the incident as resolved and triggers a retry. It does **not** check that the cause is gone. For a job incident the problem only shows again when a worker next activates the job.

**Not verified:** the guide's example is a gateway incident. I did not find whether Operate's Retry also raises the retries of a failed job, and I have not used these screens myself.

## Retry behaviour in short

| What happens to a job | Result |
|-----------------------|--------|
| failed with retries above zero | handed out again, after the back off if one was given, otherwise at once |
| failed with zero or fewer retries | incident, no further attempt until resolved |
| activation times out | handed out again, retries unchanged |
| error thrown and caught | the boundary event's path is taken |
| error thrown and not caught | incident |

A service task without a `retries` value gets three. This model sets three, and five on Pay out loan.

## Sources

Read on 2026-12-04 (Asia/Kolkata), docs version 8.10.

- [Incidents](https://docs.camunda.io/docs/components/concepts/incidents/)
- [Job workers](https://docs.camunda.io/docs/components/concepts/job-workers/)
- [Operate: resolve incidents and update variables](https://docs.camunda.io/docs/components/operate/userguide/resolve-incidents-update-variables/)
- [Search incidents](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/search-incidents/)
- [Resolve incident](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/resolve-incident/)
- [Search jobs](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/search-jobs/)
- [Update job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/update-job/)
- [Fail job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/fail-job/)
- [Activate jobs](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/activate-jobs/)
- [Throw error for job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/throw-job-error/)
- [Set element instance variables](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-element-instance-variables/)
- [Publish message](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/publish-message/)
- [Cancel process instance](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/cancel-process-instance/)
- [Service tasks](https://docs.camunda.io/docs/components/modeler/bpmn/service-tasks/)
- [Timer events](https://docs.camunda.io/docs/components/modeler/bpmn/timer-events/)
- [Versioning process definitions](https://docs.camunda.io/docs/components/best-practices/operations/versioning-process-definitions/)
