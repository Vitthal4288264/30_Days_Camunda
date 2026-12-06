# Day 10: the customer validation worker as a Spring Boot application

Snapshot of the day 10 work. It builds on day 9, so the day 9 Maven project is copied here with the day 10 changes applied, and the day 9 model is copied too because this worker serves it. The cumulative copy of the project lives in `java/`, the notes also in `docs/`. This folder is a Maven project of its own.

## What was built

- `src/main/java/.../spring/SpringWorkerApplication.java`: `@SpringBootApplication` and `main`; it waits until the context is closed.
- `src/main/java/.../spring/WorkerConfiguration.java`: registers the day 9 `CustomerValidator` as a bean.
- `src/main/java/.../spring/CustomerValidationJobs.java`: a `@JobWorker` method for the job type `validate-customer`, with the validator injected through the constructor and the `customer` variable injected with `@Variable`.
- `src/main/resources/application.yaml`: self-managed mode, and the worker's timeout and job limit under `camunda.client.worker.override`.
- `src/test/java/.../spring/`: the worker method called directly, the annotations the starter reads, and dependency injection in a plain Spring context.
- `pom.xml`: adds `camunda-spring-boot-starter` 8.10.13 and `spring-boot-starter` 4.1.3, removes `slf4j-simple`.
- `.env.example`: a Spring section with the variable names Spring Boot expects, all commented out.
- `day09_customer_validation.bpmn`: the model this worker serves, unchanged.
- `day10_spring_boot_worker.md`: configuration, side-by-side with day 9, what is verified, sources.

## How to run it

From inside this folder, with JDK 21:

```bash
mvn -q test      # needs Maven Central, no cluster

# needs a running cluster with the model deployed; documented, not executed
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication
```

The day notes show how to deploy the model and start instances from the repository root.

## What I learned

- A `@JobWorker` method on a bean replaces the day 9 code that built the client, opened the worker and completed the job.
- Settings such as timeout and job limit are properties (`camunda.client.worker.override...`), not code. The starter's defaults (5 minutes, 32 jobs) differ from my day 9 choices.
- The starter reads Spring property names, so the day 8 environment variables do not apply. Spring Boot's rule: upper case, no dashes, dots become underscores.
- Keeping the validator free of Spring annotations let the same class serve both applications.

## Not verified yet

`mvn test` did not run where this was written: the sandbox refused Maven Central (HTTP 403). The new code was compiled and its 10 new tests were run only against hand-written stand-ins for Spring, JUnit and the starter's annotations, which checks my logic and nothing about the real libraries. For the result with the real libraries see the `java` job in the repository's GitHub Actions. The Spring Boot application was never started, and nothing was run against a Camunda cluster.
