# Day 14: testing and deploying the order worker

**Plan topic:** testing, JUnit, Mockito, integration testing, deployment.
**Assignment:** deploy a complete Java-based process. **Committed:** test suite, Dockerfile, run notes.
**Project:** `java/` (Maven, Java 21), growing from days 8 to 13. One application now runs the whole order flow.
**Model:** `bpmn/day14_order_fulfillment.bpmn` (process id `order-fulfillment`): validate the customer, reserve stock, charge the payment, with an end event for every way an order can fail.

The inventory and the payment API are still **made up** (`InMemoryInventory`, `tools/payment_stub.py`). They stand in for the PostgreSQL database and the real payment provider of the final project.

**Docs read:** on 2026-12-11 (Asia/Kolkata), the pages under Sources, all from the 8.10 documentation. The code targets **8.10.13** (`camunda-client-java`, `camunda-spring-boot-starter`, `camunda-process-test-spring`) and Spring Boot 4.1.3, the versions already in the pom. Docker Hub was checked for the image tags the files use, and CI pulled them (see "Verification, plainly").

**Verification, plainly:**

- **Where this was written** Maven Central is refused by the session's network policy (the proxy answers `403`) and there is no Docker daemon. So `mvn test`, `mvn package` and `docker build` did not run there. What did run there:
  - 170 Java tests with JDK 21, compiled with `javac` and run with Ubuntu's JUnit 5 console launcher and Mockito 2.23, against **hand-written stand-ins** for the starter's classes. Of the 170, 25 are new today (`ModelWalkerTest` 12, `OrderFulfillmentFlowTest` 9, `ModelContractTest` 4).
  - Mutation checks on the packaged model: a typo in one job type made 9 tests fail, a wrong gateway value (`"reserved"` for `"RESERVED"`) made 6 fail, a typo in the error code made 2 fail, and with the model restored all 25 passed.
  - `python3 tools/validate_bpmn.py` and `pytest -q` (the numbers are in the commit message of this day).
- **The first GitHub Actions run of this day (commit `8433299`) failed** in `java`, `docker` and `process-tests`, all at one compile error in `ModelWalker`: my stand-in for `BpmnError.getVariables()` returned a `Map`, the real method returns `Object`. Only the real libraries could show that. The next commit fixed it, and changed the Docker build to `-Dmaven.test.skip=true` (see "What I learned").
- **The run for the fix (commit `f079c0c`) passed all four jobs**, which is what I rely on for the rest of this file:
  - `java`: `mvn -B -ntp test` ran **210 tests, 0 failures**, with the real libraries. That includes the 25 new model tests and the Spring wiring tests that could not run locally.
  - `docker`: the image built (this ran `mvn package`, so the `spring-boot-maven-plugin` repackage worked), the container logged `Started SpringWorkerApplication in 2.212 seconds`, kept running, ran as user 10001 with `java` as process 1, and `docker stop` ended it with exit code 143 (SIGTERM reached the JVM).
  - `process-tests`: `mvn -Pintegration test -Dtest='*ProcessTest'` ran **11 tests, 0 failures** (5 in `OrderFulfillmentModelProcessTest`, 6 in `OrderFulfillmentWorkersProcessTest`) against `camunda/camunda:8.10.13`, which Camunda Process Test pulled (442 MB) and started in a container on the runner, in 13 to 18 seconds per class.
  - `bpmn-and-python`: the validator and `pytest -q`.
- **Not run anywhere:** `docker-compose.worker.yaml` (never started), the image against a Camunda cluster of my own, and the worker with its `@Deployment` enabled and no cluster. The engine in the `process-tests` job is a real 8.10.13 engine, but it is the test library's throwaway one, not a cluster I deployed.
- No preview picture of the model was rendered. Open the file in Camunda Modeler to see it.

## What I built

- `bpmn/day14_order_fulfillment.bpmn` (a copy sits in `java/src/main/resources/bpmn/` so the jar carries it): the three earlier workers in one process.
  - `validate-customer`, then a gateway on `customerValid`; the default flow ends in `EndEvent_CustomerRejected`.
  - `reserve-inventory`, then a gateway on `reservationStatus = "RESERVED"`; the default flow ends in `EndEvent_OutOfStock`.
  - `process-payment` with an error boundary event for `PAYMENT_REJECTED` that ends in `EndEvent_NeedsReview`; otherwise a gateway on `paymentStatus = "APPROVED"` leads to `EndEvent_OrderFulfilled`, the default flow to `EndEvent_PaymentDeclined`.
- `.../spring/ProcessDeployment.java`: a configuration class carrying `@Deployment`, so the application deploys the model when it starts.
- `java/pom.xml`: `<finalName>order-worker</finalName>`, the `spring-boot-maven-plugin` with a `repackage` execution and the main class named, and a Maven profile `integration` (below).
- `java/Dockerfile` and `java/.dockerignore`: a two-stage build, a runtime image that runs as user 10001.
- `docker-compose.worker.yaml`: the worker and the payment stub as containers, to start next to the Camunda distribution's own compose file.
- `tools/payment_stub.py`: a `--host` option (default `127.0.0.1`) so the stub can listen on `0.0.0.0` inside a container.
- `.github/workflows/ci.yml`: two new jobs, `docker` and `process-tests`.
- Tests, in `java/src/test/java/.../model/` (run by plain `mvn test`):
  - `ModelWalker`: a small stand-in for an engine. It reads the BPMN file and walks it, calling the real worker classes for each service task. It supports start events, service tasks, exclusive gateways with conditions of the form `= name = literal`, error boundary events with an output mapping, and end events. Anything else makes it throw, so it cannot silently accept a model it does not understand.
  - `ModelWalkerTest`: the walker on a tiny inline model.
  - `OrderFulfillmentFlowTest`: the real workers (real inventory, mocked payment client) through the real model: the happy path, an invalid customer, no stock, a declined payment, a refused charge that becomes a BPMN error, a 503 that fails the job, a broken order that becomes an incident, the same order twice, and an order id reused with other quantities.
  - `ModelContractTest`: the job types in the model equal the `@JobWorker` types, worker names are unique, the boundary error code equals the constant in `PaymentJobs`, and `@Deployment` points at a file that exists and holds the expected process id.
- Tests, in `java/src/integration-test/java/.../integration/` (run only with `-Pintegration`, need Docker):
  - `OrderFulfillmentModelProcessTest`: the model on a real engine with the workers switched off and Camunda Process Test's job-worker mocks answering. This isolates the process from the code.
  - `OrderFulfillmentWorkersProcessTest`: the real workers on a real engine, with the payment client mocked.
  - `ProcessTestApplication`: the minimal Spring Boot application these tests start.

## The test ladder

Each rung catches what the one below it cannot, and costs more:

1. **Unit tests** of plain classes (the inventory, the validators, the payment client against the stub). Fast, no Spring, no Camunda. Days 8 to 13.
2. **Mockito tests** of the workers: the job methods are called directly, the collaborators are mocks. They check what the worker returns and which calls it makes (`InOrder`, `ArgumentCaptor`), not whether the engine will accept it.
3. **Contract tests** (`ModelContractTest`): the model and the code agree on names. The failure this catches is silent in production: a job type typo means no worker ever picks up the job and the instance just waits.
4. **The model walker** (`OrderFulfillmentFlowTest`): the real workers run through the real model file, offline. It is not an engine. It cannot tell me how Zeebe evaluates FEEL or retries, only that the wiring of types, variables and gateway values is consistent.
5. **Camunda Process Test** (`*ProcessTest`): a real engine in a container. This is the only rung that tests the engine's behaviour, and the only one in this list that needs Docker.
6. **A container smoke test** (the `docker` CI job): the image builds, the process starts, it runs as a non-root user, and it stops on SIGTERM.

The ladder is the answer to "how much of this needs a cluster": only rung 5 and the cluster itself. Everything else runs in the normal `mvn test`.

## Design decisions

- **One model for the whole flow.** The earlier models each held one worker's task. The assignment says "a complete process", so day 14 chains them. The older models stay in `bpmn/`.
- **Reserve before pay.** A declined payment therefore leaves the stock reserved: `OrderFulfillmentFlowTest` has a test that shows 8 left after a declined order. That is a known gap, not a feature. Compensation (release the stock when the payment fails) is day 26.
- **The application deploys its own model.** With `@Deployment` on a bean, the starter deploys the file when the application starts, so a fresh cluster plus the container is enough. `camunda.client.deployment.enabled=false` switches it off for a pipeline that deploys elsewhere. What the starter does at startup when the cluster is unreachable is not documented in what I read: unverified.
- **The engine tests are opt-in.** The Camunda Process Test dependency and the extra source folder only exist in the `integration` profile. A missing Docker, or a dependency that does not resolve, cannot break `mvn test` and the `java` job. The cost is that nothing runs them by accident; the `process-tests` job in CI does.
- **A fat jar, not a layered image.** `spring-boot-maven-plugin` with `repackage` makes one jar that `java -jar` runs. Layering the jar for better Docker caching is possible and not done.
- **No secrets in the image.** The addresses and credentials arrive as environment variables when the container starts. `.dockerignore` keeps `.env` out of the build context.
- **Non-root, with the JVM as process 1.** The entry point ends in `exec java ...`, so `docker stop` sends SIGTERM straight to the JVM and Spring Boot's shutdown hook closes the Camunda client. Without `exec`, the shell would be process 1 and could swallow the signal.

## How to run it

From `java/` (or from `Day-14/`, a copy of the same project), with JDK 21:

```bash
mvn -q test                                           # needs Maven Central, no cluster, no Docker

# needs a running Docker daemon: starts a Camunda engine in a container for the tests
mvn -B -Pintegration test -Dtest='*ProcessTest'

mvn -q -DskipTests package                            # builds target/order-worker.jar
```

The image:

```bash
docker build -t order-worker java                    # from the repository root
docker run --rm \
  -e CAMUNDA_CLIENT_RESTADDRESS=http://host.docker.internal:8080 \
  -e CAMUNDA_CLIENT_GRPCADDRESS=http://host.docker.internal:26500 \
  -e PAYMENT_API_BASEURL=http://host.docker.internal:8089 \
  order-worker
```

On Linux, `host.docker.internal` needs `--add-host=host.docker.internal:host-gateway`. Without it, use the compose file below.

Everything in containers, with the lightweight Docker Compose files of the Camunda 8.10 distribution (see the two compose pages under Sources; download `docker-compose.yaml` next to `docker-compose.worker.yaml`):

```bash
docker compose -f docker-compose.yaml -f docker-compose.worker.yaml up -d --build
docker compose logs -f order-worker

# the application deployed the model at startup; start one order (needs the cluster's REST port on localhost:8080)
python3 tools/camunda_ops.py start --process-id order-fulfillment \
  --variables '{"customer": {"customerId": "C-1001", "name": "Asha Rao", "email": "asha@example.com", "country": "IN"}, "order": {"orderId": "F-1001", "customerId": "C-1001", "amount": 1499.5, "currency": "INR", "items": [{"sku": "BOLT-10", "quantity": 2}]}}'

docker compose -f docker-compose.yaml -f docker-compose.worker.yaml down
```

Expected, by the logic of the model and the workers (not observed on an engine): the instance ends at `EndEvent_OrderFulfilled` with `reservationStatus` `RESERVED` and `paymentStatus` `APPROVED`. Starting it twice with the same `orderId` gives the same reservation, the stock is taken once; the stub approves amounts up to its approval limit and declines larger ones, so a large `amount` ends at `EndEvent_PaymentDeclined`.

Documented, not executed. The compose file expects the Camunda service to be called `orchestration`, taken from an example in the 8.10 docs, and not checked by running it. If your file names it differently, change the three places in `docker-compose.worker.yaml` that mention it.

## What I learned

- A hand-written stand-in for a library class passes my own tests and says nothing about the real class. The one compile error of this day was exactly that, and only CI with the real libraries could show it.
- The starter logs a warning for every worker method when the code is compiled without `-parameters`, because it cannot read parameter names. All variables here are named in `@Variable(name = ...)`, so nothing was wrong, but the pom now sets `maven.compiler.parameters` to silence it and to make a missing name visible later.
- `-DskipTests` skips running the tests but still **compiles** them; `-Dmaven.test.skip=true` skips both. The image build uses the second, so a test class can never break the image.
- A test of a workflow has three subjects: the model, the code, and the agreement between them. The agreement is the one that breaks without anyone noticing, and a contract test that compares two files is cheap.
- Mocking a worker with Camunda Process Test and running the real worker answer different questions. The first isolates the model (what does the process do if stock is short?). The second isolates the code (does my worker give the answer the model expects?).
- A stand-in engine is useful only while it refuses what it does not understand. The walker throws on every element it does not handle, so passing tests mean something.
- A unit test that never sees the engine cannot test retries, timers or incidents. I wrote down which scenarios the walker only approximates (a 503 shows as a failed job, not as a retry with back-off).
- A container needs different addresses from a laptop: `localhost` inside a container is the container. The payment stub had to learn `--host 0.0.0.0` for that reason, and its default stays `127.0.0.1`.
- `depends_on` waits for a container to start, not for the service in it to be ready. A restart policy covers the gap, and a health check would be the clean fix.

## Questions answered

**What does Camunda Process Test replace in 8.10?** Zeebe Process Test, which is removed in 8.10. The migration page of the docs lists the changes; this repository never used the old library.

**Why not put the process tests in `src/test` like everything else?** They need Docker. Putting them in a separate source folder that only a profile adds keeps the default build independent of Docker and of one more dependency.

**Why does the test application import classes by name instead of scanning?** The getting-started page of Camunda Process Test says the process application must not rely on `@PostConstruct` or a `CommandLineRunner`, and recommends a minimal test application in another package. `ProcessTestApplication` imports the three job classes, the two configurations and the deployment class.

**How does the packaged application get its model?** `ProcessDeployment` carries `@Deployment(resources = "classpath:bpmn/day14_order_fulfillment.bpmn")`; the file is inside the jar because it sits under `src/main/resources`. A contract test checks that the annotation and the file agree.

**How do I test a failure the engine would retry?** With the walker, I only check the first failure (the job fails and keeps its retries and error message). The retry count and the back-off are the engine's job, so they need rung 5 or a cluster. I did not write that test today.

## Not covered or not verified

- **Never started:** `docker-compose.worker.yaml`. Its service name `orchestration` is taken from an example in the 8.10 docs, and whether a read-only root file system with a tmpfs on `/tmp` is enough for the JVM and its native libraries is untested (the CI container ran without `read_only`).
- **Startup without a cluster** is now observed, but only with the deployment switched off (`CAMUNDA_CLIENT_DEPLOYMENT_ENABLED=false`): the application starts and keeps running, and each job worker logs a warning about a refused connection to `http://localhost:8080` over and over (inside a container `localhost` is the container). What it does with the deployment **enabled** and no cluster, and what it does when the cluster comes up later, is still unknown.
- **Mockito 2.23 locally, 5.24.0 in the pom.** A local copy of the tests used `verifyZeroInteractions` where the repository uses `verifyNoInteractions`, which Mockito 2.23 does not have. CI ran the real versions.
- **Plugin versions:** `spring-boot-maven-plugin` 4.1.3 and `build-helper-maven-plugin` 3.6.0 both resolved in CI. I had not confirmed them beforehand.
- **Docker Hub:** `camunda/camunda:8.10.13`, `maven:3.9-eclipse-temurin-21` and `eclipse-temurin:21-jre` were all pulled in CI.
- **Alpha builds:** some 8.10 pages show alpha builds. The code targets the released 8.10.13 artifacts.
- **The model walker is not an engine.** It supports a tiny part of BPMN and FEEL. Retries, back-off and incidents as the engine handles them are not tested anywhere in this project yet; the process tests do not cover them either.
- **No layered jar, no health check, no Helm chart.** The worker opens no port, so there is nothing for a health check to call; liveness would need an actuator or a heartbeat of some kind, which is a later decision.
- **The stock stays reserved when a payment is declined.** Known, deliberate for now, fixed on day 26.

## Sources

- Camunda Process Test, getting started: https://docs.camunda.io/docs/apis-tools/testing/getting-started/
- Camunda Process Test, utilities (job-worker mocks): https://docs.camunda.io/docs/apis-tools/testing/utilities/
- Camunda Process Test, assertions: https://docs.camunda.io/docs/apis-tools/testing/assertions/
- Camunda Process Test, configuration (Testcontainers runtime): https://docs.camunda.io/docs/apis-tools/testing/configuration/
- Migrating to Camunda Process Test: https://docs.camunda.io/docs/apis-tools/migration-manuals/migrate-to-camunda-process-test/
- Camunda Spring Boot Starter, getting started (deploying process models): https://docs.camunda.io/docs/apis-tools/camunda-spring-boot-starter/getting-started/#deploy-process-models
- Camunda Spring Boot Starter, configuration: https://docs.camunda.io/docs/apis-tools/camunda-spring-boot-starter/configuration/
- Camunda 8 Docker images: https://docs.camunda.io/docs/self-managed/deployment/docker/
- Docker Compose quickstart: https://docs.camunda.io/docs/self-managed/quickstart/developer-quickstart/docker-compose/
- Docker Compose configuration: https://docs.camunda.io/docs/self-managed/quickstart/developer-quickstart/docker-compose/configuration/
- Packaging a Spring Boot application with the Maven plugin: https://docs.spring.io/spring-boot/maven-plugin/packaging.html
- Docker Hub tags of `camunda/camunda` and `maven`: checked with a tag listing, no page to cite.
