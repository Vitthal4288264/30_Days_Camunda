# Day 11: calling a payment API from a job worker

Snapshot of the day 11 work. It builds on day 10, so the day 10 Maven project is copied here with the day 11 changes applied. The cumulative copy of the project lives in `java/`, the notes also in `docs/`. This folder is a Maven project of its own.

## What was built

- `src/main/java/.../payment/`: a payment client over HTTP and JSON (JDK `HttpClient`, Jackson), with request checks, settings and an exception. No Spring or Camunda types.
- `src/main/java/.../spring/PaymentJobs.java`: a `@JobWorker` for the job type `process-payment`. Approved and declined complete the job; a failed call fails it.
- `src/main/java/.../spring/PaymentConfiguration.java`: builds the client from the `payment.api.*` properties.
- `src/main/resources/application.yaml`: the new worker's timeout and job limit, and the API's URL and timeout.
- `day11_order_payment.bpmn` (picture in `diagrams/`): charge, then route on `paymentStatus`.
- `day09_customer_validation.bpmn`: the model of the other worker in this application, unchanged.
- `payment_stub.py`: a made-up payment API for local use (Python standard library).
- `src/test/java/`: the client against a real local HTTP server, the request rules, the worker and the wiring.
- `day11_payment_api.md`: contracts, design decisions, what is verified, sources.

## How to run it

From inside this folder, with JDK 21:

```bash
mvn -q test      # needs Maven Central, no cluster

python3 payment_stub.py      # terminal 1, listens on 127.0.0.1:8089

# terminal 2, needs a running cluster with the two models deployed; documented, not executed
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication
```

The day notes show how to deploy the models and start instances from the repository root.

## What I learned

- A decline is a result for the process to route on; a failed call is a fault, and nobody knows whether the charge happened.
- Jobs are delivered at least once, so the charge carries an idempotency key built from the order.
- On JDK 21 the HTTP request timeout did not stop a body that stalled after the headers, so the client bounds the whole call itself.
- Jackson's defaults read `"status": 0` as the first enum constant, here `APPROVED`. The client turns that off.
- Job timeout, jobs held, threads and HTTP timeout have to be chosen together.

## Not verified yet

`mvn test` did not run where this was written (Maven Central is blocked there). 30 of the 32 new Java tests ran locally with older JUnit and Jackson jars from Ubuntu, with stand-ins for the starter and Spring annotations in the worker test; the 2 wiring tests did not run. For the result with the real libraries see the `java` job in the repository's GitHub Actions. The Spring Boot application was never started, and nothing was run against a Camunda cluster.
