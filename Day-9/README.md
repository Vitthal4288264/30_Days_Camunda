# Day 9: customer validation job worker

Snapshot of the day 9 work. It builds on day 8, so the day 8 Maven project is copied here with the day 9 changes applied. The cumulative copy lives in `java/`, the model also in `bpmn/`, the notes also in `docs/`. This folder is a Maven project of its own.

## What was built

- `src/main/java/.../validation/`: the customer rules, free of Camunda types.
- `src/main/java/.../worker/CustomerValidationWorker.java`: works the job type `validate-customer` and completes jobs with `customerValid` and `customerValidationErrors`.
- `src/main/java/.../WorkerApp.java`: runs the worker until stopped.
- `src/test/java/`: rule tests, worker tests with a mocked client, and the day 8 tests.
- `day09_customer_validation.bpmn` (preview in `diagrams/`): a process with one service task for the worker and a gateway on its result.
- `day09_customer_validation_worker.md`: job contract, settings, how to run, what is verified, sources.
- `pom.xml`: adds Mockito 5.24.0 for tests and a property to choose the program `exec:java` runs.

## How to run it

From inside this folder, with JDK 21:

```bash
mvn -q test      # needs Maven Central, no cluster

# needs a running cluster with the model deployed; documented, not executed
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.WorkerApp
```

The day notes show how to deploy the model and start instances from the repository root.

## What I learned

- The job type is the contract between model and worker.
- An invalid customer is a result (complete the job). Broken input is a fault (let the handler throw, the client fails the job).
- Job delivery is at least once, and the job timeout runs while a job waits inside the worker.

## Not verified yet

`mvn test` did not run where this was written: the sandbox refused Maven Central (HTTP 403). The new tests and the day 8 settings tests passed there with older packaged JUnit and Mockito against stand-ins for the client interfaces. For the result with the real library see the `java` job in the repository's GitHub Actions. Nothing was run against a Camunda cluster.
