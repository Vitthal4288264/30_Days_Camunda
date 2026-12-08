# Day 12: payment failure handling

Snapshot of the day 12 work. It builds on day 11, so the day 11 Maven project is copied here with the day 12 changes applied. The cumulative copy of the project lives in `java/`, the notes also in `docs/`. This folder is a Maven project of its own.

## What was built

- `src/main/java/.../payment/PaymentFailurePolicy.java`: decides whether a failed call is retried later, refused, or needs an operator, and how long to wait.
- `src/main/java/.../spring/PaymentJobs.java`: throws the starter's `BpmnError` (`PAYMENT_REJECTED`) or `JobError` (retries and back-off, or zero retries for an immediate incident). A decline still completes the job.
- `src/main/resources/application.yaml`: `retry-backoff` for unplanned failures of `process-payment`.
- `day12_payment_failures.bpmn`: the order payment process with an error boundary event. Open it in Camunda Modeler.
- `day09_customer_validation.bpmn`: the model of the other worker in this application, unchanged.
- `payment_stub.py`: the made-up payment API, now with `--fail-first` and `--delay-first`.
- `src/test/java/`: the policy, the errors the worker throws, and the worker against a local server that hangs or refuses.
- `day12_payment_failures.md`: outcomes, retry timeline, scenarios to try, what is verified, sources.

## How to run it

From inside this folder, with JDK 21:

```bash
mvn -q test      # needs Maven Central, no cluster

python3 payment_stub.py --fail-first 2      # terminal 1, listens on 127.0.0.1:8089

# terminal 2, needs a running cluster with the two models deployed; documented, not executed
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication
```

The day notes show how to deploy the models, start instances and clear an incident from the repository root.

## What I learned

- Ask what would change the outcome of a failure: waiting, the process, or a person.
- A BPMN error moves the process along a modelled path; a failed job stays on the same task.
- Retries need a back-off, or an outage uses them all at once.
- Retrying a charge is safe only because of the idempotency key.
- A job timeout uses no retry.

## Not verified yet

`mvn test` did not run where this was written (Maven Central is blocked there). 66 Java tests ran locally with older JUnit and Jackson jars from Ubuntu and stand-ins for the starter classes. For the result with the real libraries see the `java` job in the repository's GitHub Actions. The Spring Boot application was never started, and nothing was run against a Camunda cluster.
