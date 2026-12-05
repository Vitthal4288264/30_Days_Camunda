# Day 9: a customer validation job worker in Java

**Plan topic:** job workers, job types, activation, completion and variables.
**Assignment:** implement a customer validation worker.
**Project:** `java/` (Maven, Java 21), growing from day 8.
**Model:** `bpmn/day09_customer_validation.bpmn` (process id `customer-validation`).

**Docs read:** on 2026-12-06 (Asia/Kolkata). The docs.camunda.io pages under Sources are marked version 8.10.

**Build targeted:** `io.camunda:camunda-client-java:8.10.13`, unchanged from day 8. Class and method names were checked against the Javadoc that javadoc.io offers for **8.10.0-alpha3**; it did not offer 8.10.13.

**Verification, plainly:**

- **`mvn test` did not run where this was written.** The sandbox's proxy refuses `repo.maven.apache.org` with HTTP 403, so Maven could not download anything.
- 39 tests were run there another way: the new day 9 tests and the day 8 settings tests, with Ubuntu's packaged JUnit (console launcher 1.9.1) and **Mockito 2.23.0**, compiled against temporary hand-written stand-ins for the client interfaces and for `CamundaClientFactory`. All passed. That checks my logic, **not** the real library, and not the versions in `pom.xml`.
- `CamundaClientFactoryTest` and `ConnectionCheckTest` were not run there.
- The real check is the `java` job in GitHub Actions for this commit. For comparison, that job passed for the day 8 commit (`9386364`) with 23 tests against the real jar.
- The model imported into bpmn-js 18.33.1 with the Zeebe moddle without warnings. It was not opened in the desktop Modeler or deployed.
- **Nothing was run against a Camunda cluster.**

## What I built

A worker for the job type `validate-customer`, an application that runs it, and a small process that produces such jobs.

![The customer validation model rendered with bpmn-js](diagrams/day09_customer_validation.png)

| File under `java/src/main/java/io/github/vitthal4288264/camunda30/` | Role |
|------|------|
| `validation/CustomerValidator.java` | the business rules, no Camunda types |
| `validation/ValidationResult.java` | the list of errors; empty means valid |
| `worker/CustomerValidationWorker.java` | the `JobHandler`, and how the worker is opened |
| `WorkerApp.java` | `main`: connect, open the worker, wait until stopped |

In `pom.xml`: `mockito-core` 5.24.0 for tests ([Maven Central](https://central.sonatype.com/artifact/org.mockito/mockito-core)), `slf4j-api` declared directly because the worker logs, and `exec.mainClass` turned into a property so either program can be started.

## The job contract

**Job type:** `validate-customer`, set on the service task with `zeebe:taskDefinition`, 3 retries.

**Input variable:** `customer`, an object. It is the only variable the worker fetches.

| Field | Rule |
|-------|------|
| `customerId` | text, not blank |
| `name` | text, not blank |
| `email` | text with one `@` and a dot in the domain, no spaces. A shape check, not proof the address exists |
| `country` | two-letter ISO 3166 code in upper case, from the JDK's list |

**What the worker does**

| Situation | Command | Result |
|-----------|---------|--------|
| All rules met | complete | `customerValid` = `true`, `customerValidationErrors` = `[]` |
| A rule broken | complete | `customerValid` = `false`, every error listed |
| `customer` missing or not an object | none from my code: the handler throws | the client fails the job with one retry fewer; at zero an incident is raised |

The split is deliberate. A bad email address is an answer the process can act on, so the gateway routes it to **Customer rejected**. A process instance without a customer object is broken input that a person has to repair.

Error messages name the field and never repeat the value, so personal data is not copied into a second variable or into the log.

## Worker settings

| Builder call | Value | Meaning |
|--------------|-------|---------|
| `jobType` | `validate-customer` | which jobs to ask for; case-sensitive |
| `name` | `customer-validation-java` | recorded on the activated job |
| `timeout` | 30 s | how long an activated job is reserved for this worker |
| `maxJobsActive` | 10 | how many jobs the worker holds at once |
| `fetchVariables` | `customer` | keeps the activation response small |

Poll interval, request timeout and backoff are left at the client's defaults. The numbers 30 s and 10 are my starting choices, not recommendations from the docs; day 13 looks at concurrency.

## How to run it

Tests (needs access to Maven Central, no cluster):

```bash
cd java
mvn -q test
```

Model check, no cluster:

```bash
python tools/validate_bpmn.py bpmn/day09_customer_validation.bpmn
python tools/camunda_ops.py deploy --dry-run bpmn/day09_customer_validation.bpmn
```

Against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](day07_deploy_and_troubleshoot.md), then:

```bash
python tools/camunda_ops.py deploy bpmn/day09_customer_validation.bpmn

# terminal 1: the worker
cd java
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.WorkerApp

# terminal 2, from the repo root: one valid and one invalid customer
python tools/camunda_ops.py start --process-id customer-validation \
  --variables '{"customer": {"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}}'
python tools/camunda_ops.py start --process-id customer-validation \
  --variables '{"customer": {"customerId": "C-1002", "name": "Ola Nordmann", "email": "ola", "country": "NO"}}'
```

The worker should log one line per job. To see the failure path, start an instance with `--variables '{}'` and look at `python tools/camunda_ops.py incidents` after the retries are used up.

The Java application reads `CAMUNDA_REST_ADDRESS` (no `/v2`) and the other names in `java/.env.example`. The Python script reads its own `CAMUNDA_REST_URL` (with `/v2`).

## What the tests cover

- `CustomerValidatorTest`: each rule, several errors at once, wrong types, and that errors do not echo values.
- `CustomerValidationWorkerTest`, with a mocked client: the variables sent on completion for a valid and an invalid customer, no completion when `customer` is unusable, a rejected completion reaching the caller, and the builder settings used by `open`.
- `WorkerAppTest`: wrong settings end the program with code 2 before a worker is opened.
- `tests/test_day09_customer_validation.py`: the model's job type and gateway variable match the constants in the Java worker.

Mocks show which commands the worker issues. They say nothing about how a cluster answers them.

## What I learned

- A service task only creates a job and waits. The job type is the whole contract between model and worker, so a typo means jobs that nobody picks up. That is why a test compares the two.
- A worker polls for up to `maxJobsActive` jobs. Per the Java client page, once the number of unhandled jobs drops below 30% of that, it asks for more; after a poll with nothing it waits for the poll interval, and after a failed poll it backs off.
- Completion variables are merged into the process instance from the task's scope upwards, unless an output mapping says otherwise. This model has none, so the gateway can read `customerValid` directly.
- If a handler throws, the Java client fails the job by itself, lowers the retries by one and uses the stack trace as the error message. So exception messages end up where operators read them, another reason to keep personal data out.
- Delivery is at least once. A job that is not completed within its timeout can go to another worker, and the late completion is rejected. Validation has no side effects, so running it twice is harmless.
- The timeout starts when the job is activated, not when my code starts on it. Time spent queued in the worker counts, which ties `maxJobsActive` to `timeout`.
- With REST long polling, a client that is closed while a request is open can still activate jobs, which then stay locked until their timeout ends.

## Questions answered

**What is a job type?** A name on the task in the model that workers use to ask for its jobs. It can be a fixed text or a FEEL expression.

**How does a worker return a result?** It sends a complete command with variables. `send()` returns a future, and `join()` waits for the cluster's answer, so a rejected completion surfaces as an exception.

**Should invalid business data fail the job?** Not here. Failing is for work that could not be done; retrying a bad email address cannot help.

**Do I need a cluster to test a worker?** Not for its decisions and the commands it issues. Behaviour that depends on the engine does need one, or Camunda Process Test (day 14).

## Not covered or not verified

- Explicit fail commands with a retry backoff, and BPMN errors: day 12. Spring Boot: day 10. Concurrency and idempotency with side effects: day 13.
- Job streaming and job leasing are not used.
- How many threads the client uses for handlers by default was not checked.
- The Java client page shows `newJobWorker()` in its metrics examples and `newWorker()` elsewhere. The 8.10.0-alpha3 Javadoc of `CamundaClient` lists `newWorker()`, which this project uses.
- What the client does when failing an already reassigned job was not checked.

## Sources

- [Java client: job worker](https://docs.camunda.io/docs/apis-tools/java-client/job-worker/)
- [Job workers (concepts)](https://docs.camunda.io/docs/components/concepts/job-workers/)
- [Service tasks](https://docs.camunda.io/docs/components/modeler/bpmn/service-tasks/)
- Javadoc 8.10.0-alpha3: [JobHandler](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/api/worker/JobHandler.html), [JobClient](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/api/worker/JobClient.html), [JobWorkerBuilderStep3](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/api/worker/JobWorkerBuilderStep1.JobWorkerBuilderStep3.html), [JobWorker](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/api/worker/JobWorker.html), [ActivatedJob](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/api/response/ActivatedJob.html), [CompleteJobCommandStep1](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/api/command/CompleteJobCommandStep1.html), [FinalCommandStep](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/api/command/FinalCommandStep.html), [CamundaClient](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/CamundaClient.html)
