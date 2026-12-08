# Day 12: payment failure handling

**Plan topic:** error handling, retries, timeouts, BPMN error events.
**Assignment:** implement payment failure handling.
**Project:** `java/` (Maven, Java 21), growing from days 8 to 11.
**Model:** `bpmn/day12_payment_failures.bpmn` (process id `order-payment`, the day 11 process with an error path).

The payment API is still **made up**, and `tools/payment_stub.py` stands in for it. What its status codes mean is this project's choice. A real provider documents its own.

**Docs and source read:** on 2026-12-09 (Asia/Kolkata). The docs.camunda.io pages under Sources are for version 8.10; the three Java files are at the `8.10.13` tag.

**Build targeted:** `camunda-spring-boot-starter` and `camunda-client-java` **8.10.13**, Spring Boot 4.1.3. No dependency changed today.

**Verification, plainly:**

- **`mvn test` did not run where this was written.** Maven Central is blocked there, as on days 8 to 11.
- What did run locally:
  - 66 Java tests: the `payment` package, `PaymentJobsTest` and `PaymentFailureOverHttpTest`, with JDK 21 and Ubuntu's `junit5` 5.10.1 and Jackson 2.14 packages, older than the versions in the pom. The two worker tests also needed hand-written stand-ins for the starter's annotations, SLF4J and `@Component`, and for `CamundaError`, `JobError` and `BpmnError`. The last three follow the 8.10.13 source but are not the real classes.
  - `python3 tools/validate_bpmn.py` and `pytest -q`.
- **Not run locally:** `PaymentWiringTest`, the Spring and worker tests of days 8 to 10, and anything with the real starter.
- **The Spring Boot application was never started**, and nothing was run against a Camunda cluster. So no retry, back-off, incident or error event described here has been observed on an engine.
- The real check is the `java` job in GitHub Actions for this commit; its result was not known when this was written. For the record, that job passed for the day 11 commit (`24eb0fa`) with 90 tests, none skipped.
- No preview picture of the model was rendered. Open the file in Camunda Modeler to see it.

## What I built

| File | Change |
|------|------|
| `java/src/main/java/.../payment/PaymentFailurePolicy.java` | new: which reaction a failure gets, and the back-off |
| `java/src/main/java/.../spring/PaymentJobs.java` | throws `BpmnError` or `JobError` instead of letting exceptions through |
| `java/src/main/resources/application.yaml` | `retry-backoff` for failures nobody planned for |
| `bpmn/day12_payment_failures.bpmn` | error boundary event on "Charge payment", ending at "Order needs review" |
| `tools/payment_stub.py` | `--fail-first` and `--delay-first` to simulate trouble |
| `java/src/test/`, `tests/test_day12_payment_failures.py` | tests for all of the above |

## Four outcomes of one task

| What happened | What the worker does | What follows |
|---|---|---|
| The API approved or declined | completes the job | the gateway routes on `paymentStatus`, as on day 11 |
| The API refused the charge: `409`, `422` | throws the BPMN error `PAYMENT_REJECTED` | the boundary event interrupts the task; "Order needs review" |
| It may work later: no response, `408`, `429`, `5xx`, an unusable `2xx` | fails the job, one retry fewer, with back-off | the same task is tried again; an incident when no retries are left |
| Setup or data is wrong: any other status (`400`, `401`, `403`, `404`, redirects), a broken `order` | fails the job with **0** retries | an incident at once |

Anything else the method throws (a bug, for example) gets the default handling: one retry fewer, with the configured back-off.

**The retry timeline** with `retries="3"` in the model:

```
attempt 1 fails -> 2 retries left -> wait 10 s
attempt 2 fails -> 1 retry left   -> wait 60 s
attempt 3 fails -> 0 retries left -> incident
```

**Three different waits** that are easy to confuse:

| Setting | Value | Meaning |
|---|---|---|
| `payment.api.timeout` | `PT10S` | how long one HTTP call may take |
| job `timeout` | `PT60S` | how long the job belongs to this worker. The docs say a job that times out is handed out again and **no retry is used up** |
| retry back-off | 10 s, 60 s | how long a failed job waits before it can be activated again |

## Design decisions

**A decline is not an error.** It is a result the task is expected to produce, so the gateway handles it. The BPMN error is for "no result can be produced for this order as it stands". This follows the distinction between results and exceptions on Camunda's best practices page.

**An outage is not a BPMN error either.** The 8.10 error events page suggests handling technical reactions with retries and incidents and keeping them out of the diagram. After the last attempt an incident is the right place: nobody knows whether money moved, so a person should look before anything else happens.

**Zero retries for what a retry cannot fix.** A wrong token or a missing amount gives the same answer every time. Failing with 0 retries raises the incident immediately. For a broken `order`, the data can be corrected and the incident resolved, which a BPMN error would not allow.

**The back-off depends on the retries left.** `CamundaError.jobError` accepts a function. The docs say it receives the retries value that will be sent, so the method needs no `ActivatedJob` parameter, which would switch off the implicit variable filtering (day 10 notes). Retries stay `null`, which the docs say means "the job's retries minus one".

**Retrying is safe only because of the key.** A timed-out call may have charged the customer. Every attempt carries `Idempotency-Key: order-<orderId>`, and `--delay-first` shows the case: the first call times out, the second gets the recorded payment back. A real provider must honour the key for this to hold.

**The error carries one variable.** The boundary event has an output mapping for `paymentFailureReason` (here only the status line), so the person reviewing the order can see why.

**Error messages.** The docs say the stack trace of a `JobError` becomes the job's error message, and its cause is visible in Operate. The messages this code writes hold status codes and field names, no token, body or order values. The causes come from the JDK, and I have not reviewed every message it can produce.

## How to run it

Tests (needs Maven Central, no cluster and no payment system):

```bash
cd java
mvn -q test
```

Checks that need no Maven:

```bash
python tools/validate_bpmn.py
pytest -q
```

The whole process against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](day07_deploy_and_troubleshoot.md), then:

```bash
# terminal 1: the stub, with one of the switches below
python tools/payment_stub.py --fail-first 2

# terminal 2: deploy and run the application
python tools/camunda_ops.py deploy bpmn/day12_payment_failures.bpmn bpmn/day09_customer_validation.bpmn
cd java
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication

# terminal 3, from the repo root
python tools/camunda_ops.py start --process-id order-payment \
  --variables '{"order": {"orderId": "A-2001", "customerId": "C-1001", "amount": 100, "currency": "INR"}}'
```

The day 11 and day 12 files share the process id `order-payment`. Deploy only the day 12 file: `start` then uses that latest version. Running the day 12 worker against the day 11 model would turn `PAYMENT_REJECTED` into an incident, because nothing there catches it.

Scenarios to try. Restart the stub between them or use a new `orderId`, because it remembers keys.

| Stub | Order | Expected |
|---|---|---|
| `--fail-first 2` | any valid order | two `503`s, waits of about 10 s and 60 s, then "Order paid" |
| `--fail-first 3` | any valid order | an incident after the third attempt |
| `--delay-first 15` | any valid order | a timeout after 10 s, then "Order paid" with one charge |
| no switch | start `A-2001` with amount 100, then again with amount 200 | the second instance gets `409` and ends at "Order needs review" |
| `PAYMENT_API_TOKEN=x` set for the stub only | any valid order | `401`, an incident at once |
| no switch | an order without `amount` | an incident at once, no call to the stub |

To clear the last incident, correct the variable and then resolve:

```bash
python tools/camunda_ops.py incidents
python tools/camunda_ops.py set-variables <processInstanceKey> \
  --variables '{"order": {"orderId": "A-2002", "customerId": "C-1001", "amount": 100, "currency": "INR"}}'
python tools/camunda_ops.py resolve <incidentKey> --job <jobKey> --retries 3
```

## What the tests cover

- `PaymentFailurePolicyTest`: the reaction for each kind of status and for no response, and the back-off values.
- `PaymentJobsTest`: which error is thrown, with which retries, back-off, code, variables and cause; no call for a broken order.
- `PaymentFailureOverHttpTest`: the real HTTP client against a local server that never answers, and one that answers `409`.
- `tests/test_day12_payment_failures.py`: error code and variable name match between model and worker; the boundary event; diagram information; the back-off setting; both stub switches; the `Day-12` snapshot.

## What I learned

- The useful question about a failure is "what would change the outcome?": waiting, the process, or a person. Each answer is a different command to the engine.
- A BPMN error and a failed job are different things. The error moves the process along a modelled path; the failure keeps it on the same task.
- Without a back-off, three retries can be spent in moments on an outage that lasts a minute.
- A job timeout is not a failure. It uses no retry, so a worker that is always too slow could repeat the same job without ever raising an incident.
- An uncaught BPMN error is not ignored: the docs say it raises an incident.
- Error boundary events must interrupt, and an error code in the model is a contract with the code, so a test compares the two.

## Questions answered

**What happens when the retries are used up?** An incident. After fixing the cause, give the job retries again and resolve the incident (`camunda_ops.py resolve --job`).

**Why not complete the job with a `paymentFailed` variable?** For an outage that would lose the retries and the incident, and the gateway would need a third path for something that is not a business outcome.

**Could the process give up after a fixed time?** A timer boundary event on the task could (day 5 shows one). I did not add it: interrupting a task while a charge may be in flight needs a reconciliation step, which belongs with compensation on day 26.

**Does the order of the catch events matter if there is also a catch-all?** The 8.10 page says an event with the matching error code wins over a catch-all in the same scope. This model has no catch-all, so an unexpected error code raises an incident.

## Not covered or not verified

- Nothing ran on an engine. The retries-minus-one default, the value passed to the back-off function, the output mapping of the error variables and the incidents are taken from the docs.
- That the `retry-backoff` override applies to the key `process-payment` as written was not observed.
- A `Retry-After` header on `429` or `503` is ignored. There is no jitter and no circuit breaker.
- The back-off values are constants, not configuration.
- A failure to send the complete, fail or error command itself is not handled here.
- An `order` that is not an object may fail before the method runs, and would then get the default handling. Not checked.
- Concurrency and thread settings: day 13. A longer outage still ties up the single execution thread for up to 10 s per call.

## Sources

- [Error events](https://docs.camunda.io/docs/components/modeler/bpmn/error-events/) (8.10): error codes, catching, interrupting, unhandled errors, variables
- [Job workers](https://docs.camunda.io/docs/components/concepts/job-workers/) (8.10): failing jobs, retries, back-off, timeouts
- [Spring Boot Starter configuration](https://docs.camunda.io/docs/apis-tools/camunda-spring-boot-starter/configuration/) (8.10): "React to problems" and "Configure the retry backoff"
- [Dealing with problems and exceptions](https://docs.camunda.io/docs/components/best-practices/development/dealing-with-problems-and-exceptions/) (seen as search excerpts only): results versus errors
- Source at `8.10.13`: [CamundaError](https://github.com/camunda/camunda/blob/8.10.13/clients/camunda-spring-boot-starter/src/main/java/io/camunda/client/exception/CamundaError.java), [JobError](https://github.com/camunda/camunda/blob/8.10.13/clients/camunda-spring-boot-starter/src/main/java/io/camunda/client/exception/JobError.java), [BpmnError](https://github.com/camunda/camunda/blob/8.10.13/clients/camunda-spring-boot-starter/src/main/java/io/camunda/client/exception/BpmnError.java)
