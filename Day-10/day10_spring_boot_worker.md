# Day 10: the customer validation worker as a Spring Boot application

**Plan topic:** Spring Boot integration, worker configuration, dependency injection.
**Assignment:** build a Spring Boot worker application.
**Project:** `java/` (Maven, Java 21), growing from days 8 and 9.
**Model:** none new. The worker serves the day 9 model, `bpmn/day09_customer_validation.bpmn` (process id `customer-validation`), because the job type is the same.

**Docs read:** on 2026-12-07 (Asia/Kolkata). The three docs.camunda.io pages under Sources are marked version 8.10. The annotation classes were read from the `stable/8.10` branch of `camunda/camunda` on GitHub, which may be ahead of the 8.10.13 release.

**Build targeted:** `io.camunda:camunda-spring-boot-starter:8.10.13`, the same patch version as the Java client from day 8 and 9. Maven Central lists 8.10.13 for the starter, and its published pom depends on **Spring Boot 4.1.3**, so `spring-boot-starter:4.1.3` is added to match. The 8.10 docs say the default starter artifact bundles Spring Boot 4.1.x and is also compatible with 4.2.x; Maven Central already has Spring Boot 4.2.0, which I did not use.

**Verification, plainly:**

- **`mvn test` did not run where this was written.** The sandbox's proxy answered the request for Maven Central with HTTP 403 (`CONNECT tunnel failed`), the same as on days 8 and 9. I did not look for another route to the jars.
- **The Spring Boot application itself was never started**, and nothing was run against a Camunda cluster.
- What did run:
  - `python3 tools/validate_bpmn.py` and `pytest -q`: all 15 models in `bpmn/` and `Day-*/` pass the validator, and 393 tests pass, 10 of them new (`tests/test_day10_spring_worker.py`).
  - The new Java sources and tests compiled with `javac` 21 against **hand-written stand-ins**: the four starter annotations (same attributes as the source I read), SLF4J, a few Spring classes and JUnit's assertions. The 10 new tests (`CustomerValidationJobsTest`, `SpringWiringTest`) then ran in a small runner of my own, with a fake `AnnotationConfigApplicationContext` that only does constructor injection and `@Bean` methods. That checks my own logic. It says nothing about real Spring, real JUnit or the real starter.
  - The tests from days 8 and 9 were not re-run locally. They need the real client.
- The real check is the `java` job in GitHub Actions for this commit. For comparison, the `checks` workflow, which contains that job, concluded `success` for the day 9 commit (`46d89a5`) against the real jars. The result for this commit was not known when this was written.

## What I built

The day 9 worker again, as a Spring Boot application. The rules (`CustomerValidator`) and the job contract did not change.

| File under `java/src/` | Role |
|------|------|
| `main/java/.../spring/SpringWorkerApplication.java` | `@SpringBootApplication` and `main`. Waits until the context is closed |
| `main/java/.../spring/WorkerConfiguration.java` | registers `CustomerValidator` as a bean |
| `main/java/.../spring/CustomerValidationJobs.java` | the `@JobWorker` method, with the validator injected through the constructor |
| `main/resources/application.yaml` | connection mode and per-worker settings |
| `test/java/.../spring/CustomerValidationJobsTest.java` | the method called directly, plus the annotations the starter reads |
| `test/java/.../spring/SpringWiringTest.java` | dependency injection in a plain Spring context, and `awaitClose` |

Also changed: `pom.xml` (see below) and `java/.env.example` (a Spring section, all commented out).

### Day 9 and day 10 side by side

| | Day 9 (plain Java) | Day 10 (Spring Boot starter) |
|---|---|---|
| Who builds the client | `CamundaClientFactory` from my `EnvironmentSettings` | the starter, from `camunda.client.*` properties |
| Who opens the worker | `CustomerValidationWorker.open(client)` | the starter, for every `@JobWorker` method on a bean |
| Handler | `JobHandler.handle(JobClient, ActivatedJob)` | any method; parameters are injected |
| Variables read | `fetchVariables("customer")` plus a map lookup | `@Variable(name = "customer") Map<String, Object>`; only that variable is fetched |
| Completion | `newCompleteCommand(job).variables(..).send().join()` | return a `Map`; auto-complete is on by default |
| Failure | throw, the client fails the job | throw, the client fails the job (same default) |
| Timeout, jobs held | builder calls in code | `camunda.client.worker.override.validate-customer.*` in `application.yaml` |
| Shutdown | my shutdown hook closes worker and client | Spring's shutdown hook closes the context |
| Environment variables | day 8 names, read by my code | Spring Boot's rule, see below |

## The job contract

Unchanged: job type `validate-customer`, input variable `customer` (an object), output variables `customerValid` and `customerValidationErrors`. The day 9 notes have the rules and the failure cases. A rule broken is a result (the method returns it); a missing `customer` is a fault (the method throws and the client fails the job with one retry fewer).

The Spring class takes its constants from the day 9 worker, so there is one source for the names. A Python test checks them against the model.

The worker name differs on purpose: `customer-validation-spring` here, `customer-validation-java` on day 9, so Operate shows which application worked a job.

## Configuration

`application.yaml` sets two things:

```yaml
camunda:
  client:
    mode: self-managed          # http://localhost:8080 (REST) and http://localhost:26500 (gRPC)
    worker:
      override:
        validate-customer:      # the job type or the worker name
          timeout: PT30S
          max-jobs-active: 10
```

- **Mode.** The self-managed mode file in the starter sets only the mode and the two localhost addresses. No `auth` block is set, because the starter picks the authentication method from the properties that are present (username or password means basic; client id or secret means OIDC; nothing means none). A fixed `auth.method: none` in the file would take that choice away from the environment.
- **Worker settings.** The starter's defaults are timeout `PT5M` and `max-jobs-active` 32, with one execution thread. The override restores the numbers I chose on day 9, 30 seconds and 10 jobs. The property reference says the override key is "the job type or worker name"; the docs' own examples key it by method name. I used the job type.
- **Environment variables.** Spring Boot's rule: take the property name, upper-case it, drop the dashes, replace each dot with an underscore. So `camunda.client.rest-address` is `CAMUNDA_CLIENT_RESTADDRESS` and `camunda.client.auth.client-id` is `CAMUNDA_CLIENT_AUTH_CLIENTID`. **The variables of the plain Java client from day 8 (`CAMUNDA_REST_ADDRESS`, `CAMUNDA_CLIENT_ID`, `CAMUNDA_GRPC_ADDRESS`) do not apply to the starter**, which the docs say explicitly. `java/.env.example` lists both sets; the Spring ones are commented out because I did not check how the starter treats an empty value.
- **Addresses** must include the scheme (`http://`), or the docs warn of a `NullPointerException`.

## Dependency injection

`CustomerValidator` has no Spring annotation, because the day 9 worker uses the same class and it should stay free of framework types. `WorkerConfiguration` registers it with a `@Bean` method. `CustomerValidationJobs` is a `@Component` with one constructor, so Spring passes the bean in. A unit test does the same by hand with `new CustomerValidationJobs(new CustomerValidator())`, which is why no cluster or context is needed to test the logic.

`@SpringBootApplication` scans its own package and below, so the application class sits in `...camunda30.spring` and the plain classes of days 8 and 9 stay out of the context. A test checks that the annotated classes live below the application class.

## Dependencies

| Change in `java/pom.xml` | Why |
|--------------------------|-----|
| `camunda-spring-boot-starter` 8.10.13 added | the starter; it brings `camunda-client-java` too, which stays declared because days 8 and 9 use it directly |
| `spring-boot-starter` 4.1.3 added | the starter's published pom lists `spring-boot` and `spring-boot-autoconfigure` but no logging; this one adds Logback and YAML support (its own pom lists logging, autoconfigure, `jakarta.annotation-api` and SnakeYAML) |
| `slf4j-simple` removed | Logback is now the SLF4J provider, and two providers on the classpath would conflict. Spring Boot's default logging expects Logback; I did not test what exactly goes wrong with two |
| Spring Boot BOM **not** imported | importing it would manage versions of libraries such as Jackson and the HTTP client, and might replace the versions the Camunda client was built with. The starter's own published versions are kept. This is my reasoning, not something I tested |

`exec.mainClass` stays `ConnectionCheck`. Pick the Spring application with `-Dexec.mainClass=...`.

## How to run it

Tests (needs access to Maven Central, no cluster):

```bash
cd java
mvn -q test
```

Checks that need no Maven:

```bash
python tools/validate_bpmn.py
pytest -q
```

Against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](day07_deploy_and_troubleshoot.md) and deploy the day 9 model, then:

```bash
python tools/camunda_ops.py deploy bpmn/day09_customer_validation.bpmn

# terminal 1: the Spring Boot worker
cd java
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication

# terminal 2, from the repo root: a valid customer
python tools/camunda_ops.py start --process-id customer-validation \
  --variables '{"customer": {"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}}'
```

Expected: one log line per job, `job ... handled, customerValid=true`. Do not run this worker and the day 9 `WorkerApp` at once against the same job type unless you want them to share the jobs.

With basic authentication turned on:

```bash
export CAMUNDA_CLIENT_AUTH_USERNAME=<user>
export CAMUNDA_CLIENT_AUTH_PASSWORD=<password>
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication
```

## What the tests cover

- `CustomerValidationJobsTest`: the returned variables for a valid and for an invalid customer, that no customer values leak into the result, that a missing customer throws, the names shared with the model, and (by reflection) the `@JobWorker` and parameter annotations the starter reads at startup.
- `SpringWiringTest`: the validator bean is injected into the worker bean in a plain `AnnotationConfigApplicationContext`; the beans sit below the application class; `awaitClose` returns when the context closes and at once for a closed one.
- `tests/test_day10_spring_worker.py` (Python, reads the files as text): the job type in the model, the day 9 worker and the Spring class agree; `application.yaml` repeats the day 9 timeout and job limit, selects self-managed mode and holds no credentials; the pom uses the starter and no longer has `slf4j-simple`; the Spring variables in `.env.example` stay commented out; the Day-10 snapshot matches `java/`.

No test starts the starter's auto-configuration. That would create a client and open a worker, and I could not run it here. Camunda Process Test comes on day 14.

## What I learned

- The Camunda Spring Boot Starter replaced the Spring Zeebe SDK in 8.8. It sits on the Camunda Java client, uses REST by default, and reads `camunda.client.*` properties. The getting-started page says the Spring Zeebe SDK will be removed in 8.10.
- A `@JobWorker` method on any bean is enough. The job type is the method name unless `type` is set; I set it, so renaming the method cannot silently change the contract.
- Variables are fetched by what the method asks for. With `@Variable` parameters only those are fetched. With an `ActivatedJob` parameter the implicit detection is switched off, and only an explicit `fetchVariables` list (or `fetchAllVariables = true`) counts.
- Auto-complete is on by default: the returned map becomes the completion variables, and the method must finish its work synchronously. For manual completion set `autoComplete = false`, or the two completions race.
- An exception other than the starter's `BpmnError` and `JobError` falls back to the client's default: retries minus one, back-off zero. Day 12 uses the two controlled ones.
- The defaults (5 minute timeout, 32 jobs, one thread) are quite different from what I picked on day 9. Operational settings belong in properties, so they can be changed per environment without a build.
- The same plain class can serve two applications. Keeping `CustomerValidator` annotation-free is what made the Spring version a thin shell.
- The starter's published pom has no logging in it. A Spring Boot application needs `spring-boot-starter` as well, and the old `slf4j-simple` has to go.
- A Spring Boot application with no web server has nothing to keep `main` busy. I did not check whether the Camunda client's threads are daemon threads, so `main` waits for the context to close instead of depending on it.
- 8.10.12 changed which JSON mapper the starter uses when Spring Boot has configured one, with `camunda.client.use-bare-object-mapper` to keep the old behaviour (deprecated, removed in 8.11). This worker returns booleans and text only, so it is not affected, but later days with dates may be.

## Questions answered

**Where does the `CamundaClient` come from?** The starter creates it from the properties and exposes it as a bean. Inject it with `@Autowired CamundaClient` (or a constructor parameter) when a bean needs to send commands. This worker does not need it.

**How do I tune one worker without changing code?** `camunda.client.worker.override.<job type or worker name>.*`, or the matching environment variable or system property.

**Why a separate configuration class for the validator?** So the validator stays a plain class. Putting `@Component` on it would tie the day 9 code to Spring.

**Can I still test without Spring?** Yes. The worker method takes plain arguments, so the unit test calls it directly.

## Not covered or not verified

- The application was never started: whether the `@Variable` conversion, the override key `validate-customer`, auto-completion and the shutdown behave as described is from the docs and the annotation sources, not from a run.
- That a missing `customer` arrives as `null` rests on `optional = true` in the annotation source and on a GitHub issue about the starter; I did not read the resolver code. What happens for a `customer` that is not an object was not checked.
- Whether the override key works as the job type as well as the worker name: the property reference says both; the docs' examples show the method name.
- `@Deployment` (deploying the model at start-up), `@VariablesAsType`, `@CustomHeaders`, job streaming, Actuator metrics and multi-client setups exist in the starter and are not used. `@Deployment` is skipped because `tools/camunda_ops.py` already deploys and a second copy of the model in `src/main/resources` would be a third copy in the repo.
- Spring Boot 4.2.x is documented as compatible; I pinned 4.1.3.
- No executable jar or Dockerfile yet: day 14.
- Concurrency (`execution-threads`, handler threads) and idempotency with side effects: day 13.

## Sources

- [Camunda Spring Boot Starter: getting started](https://docs.camunda.io/docs/apis-tools/camunda-spring-boot-starter/getting-started/)
- [Camunda Spring Boot Starter: configuration](https://docs.camunda.io/docs/apis-tools/camunda-spring-boot-starter/configuration/)
- [Camunda Spring Boot Starter: properties reference](https://docs.camunda.io/docs/apis-tools/camunda-spring-boot-starter/properties-reference/)
- Starter source on the `stable/8.10` branch: [JobWorker](https://github.com/camunda/camunda/blob/stable/8.10/clients/camunda-spring-boot-starter/src/main/java/io/camunda/client/annotation/JobWorker.java), [Variable](https://github.com/camunda/camunda/blob/stable/8.10/clients/camunda-spring-boot-starter/src/main/java/io/camunda/client/annotation/Variable.java), [JobKey](https://github.com/camunda/camunda/blob/stable/8.10/clients/camunda-spring-boot-starter/src/main/java/io/camunda/client/annotation/JobKey.java), [self-managed mode](https://github.com/camunda/camunda/blob/stable/8.10/clients/camunda-spring-boot-starter/src/main/resources/modes/self-managed.yaml)
- Maven Central: [camunda-spring-boot-starter 8.10.13 pom](https://repo1.maven.org/maven2/io/camunda/camunda-spring-boot-starter/8.10.13/camunda-spring-boot-starter-8.10.13.pom), [available starter versions](https://repo1.maven.org/maven2/io/camunda/camunda-spring-boot-starter/maven-metadata.xml), [spring-boot-starter 4.1.3 pom](https://repo1.maven.org/maven2/org/springframework/boot/spring-boot-starter/4.1.3/spring-boot-starter-4.1.3.pom), [available Spring Boot versions](https://repo1.maven.org/maven2/org/springframework/boot/spring-boot-dependencies/maven-metadata.xml)
- [GitHub issue on `@Variable` and null values in the starter](https://github.com/camunda/camunda/issues/28116) (seen as a search snippet only)
- [Spring Boot: externalized configuration](https://docs.spring.io/spring-boot/reference/features/external-config.html) (linked from the Camunda page for the environment variable rule)
