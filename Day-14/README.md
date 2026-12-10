# Day 14: testing and deploying the order worker

Snapshot of the day 14 work. It builds on day 13, so the day 13 Maven project is copied here with the day 14 changes applied. The cumulative copy of the project lives in `java/`, the notes also in `docs/`. This folder is a Maven project and a Docker build context of its own.

## What was built

- `day14_order_fulfillment.bpmn` (also under `src/main/resources/bpmn/`, so the jar carries it): validate the customer, reserve stock, charge the payment, with an end event for each way an order can fail. Open it in Camunda Modeler.
- `src/main/java/.../spring/ProcessDeployment.java`: `@Deployment` on a configuration class, so the application deploys the model at startup.
- `pom.xml`: the jar is named `order-worker`, the `spring-boot-maven-plugin` repackages it into one runnable jar, and the Maven profile `integration` adds Camunda Process Test and the folder `src/integration-test/java`.
- `Dockerfile`, `.dockerignore`: a two-stage image that runs the worker as user 10001, with the JVM as process 1. No credentials inside.
- `docker-compose.worker.yaml`: the worker and the made-up payment API as containers, to start next to the Camunda distribution's compose file. Documented, not executed.
- `payment_stub.py`: now takes `--host`, so a container can make it listen on `0.0.0.0`. The default stays `127.0.0.1`.
- `.env.example`: the settings for a container, all commented out.
- `src/test/java/.../model/`: `ModelWalker` (a small stand-in for an engine that runs the real workers through the real model file), its own test, `OrderFulfillmentFlowTest` (nine scenarios) and `ModelContractTest` (job types, error code and deployment agree between model and code). Run by plain `mvn test`.
- `src/integration-test/java/`: two Camunda Process Test classes and their test application. They need Docker and run only with the profile.
- `day09_customer_validation.bpmn`, `day12_payment_failures.bpmn`, `day13_order_processing.bpmn`: the models of the single workers, unchanged.
- `day14_testing_and_deployment.md`: the test ladder, design decisions, what is verified and what is not, sources.

## How to run it

From inside this folder, with JDK 21:

```bash
mvn -q test                                          # needs Maven Central, no cluster, no Docker
mvn -B -Pintegration test -Dtest='*ProcessTest'      # needs a Docker daemon: Camunda Process Test starts an engine
mvn -q -DskipTests package                           # target/order-worker.jar
docker build -t order-worker .                       # the image
```

Documented, not executed: the whole thing in containers, with the lightweight `docker-compose.yaml` of the Camunda 8.10 distribution next to `docker-compose.worker.yaml`:

```bash
docker compose -f docker-compose.yaml -f docker-compose.worker.yaml up -d --build
```

The day notes show how to start an order; their commands are meant to be run from the repository root.

## What I learned

- A workflow has three things to test: the model, the code, and the names and values they share. The shared ones break silently, so a contract test that compares them is cheap and valuable.
- Mocking the workers isolates the model; running the real workers isolates the code. Both are needed, and neither is the engine.
- A stand-in engine is only trustworthy if it refuses what it does not understand.
- Inside a container `localhost` is the container. Addresses become service names, and the payment stub had to learn to listen on all addresses.
- `depends_on` waits for a container to start, not for the service in it to be ready.

## Checks that ran, and the ones that did not

Where this was written: `python3 tools/validate_bpmn.py`, `pytest -q`, and 170 Java tests with JDK 21 against hand-written stand-ins for the Camunda classes (Maven Central is blocked there and there is no Docker daemon).

In GitHub Actions, for the fix commit of this day (`f079c0c`), all four jobs passed: `java` ran 210 tests with the real libraries, `docker` built the image and started the container (non-root, `java` as process 1, exit code 143 on `docker stop`), and `process-tests` ran 11 Camunda Process Test tests against a `camunda/camunda:8.10.13` engine that the test library started. The first run of the day (`8433299`) had failed on one compile error in `ModelWalker`; the notes say what it was.

Did **not** run anywhere: `docker-compose.worker.yaml`, the image against a Camunda cluster of my own, and the worker with its deployment enabled and no cluster. See the day notes for the details and the list of unverified points.
