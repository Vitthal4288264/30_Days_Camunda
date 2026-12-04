# Day 8: connecting a Java application to Camunda 8.10

Snapshot of the day 8 work: the first day of the Java track. It is a new, independent project, so nothing is copied forward from day 7. The cumulative copy lives in `java/`, the notes also in `docs/`. This folder is a Maven project of its own.

## What was built

- `pom.xml`: Java 21, `camunda-client-java` 8.10.13, JUnit 6.1.3.
- `src/main/java/`: settings read and checked from environment variables, three authentication modes for self-managed clusters (none, basic, OIDC client credentials) plus SaaS, a client factory, and `ConnectionCheck`, which asks the cluster for its topology.
- `src/test/java/`: tests for the settings, for the built client's configuration, and for the requests the real client sends to a stand-in HTTP server on the loopback interface.
- `.env.example`: every variable the application reads. No secrets are committed.
- `day08_java_client.md`: configuration table, how to run, what is verified and what is not, sources.

## How to run it

From inside this folder, with JDK 21:

```bash
mvn -q test                # needs Maven Central, no cluster
mvn -q compile exec:java   # needs a running cluster; documented, not executed
```

## What I learned

- The Java client prefers REST, and environment variables override values set in code unless that is switched off, both on the client builder and on the credentials provider builders.
- The REST address is given without `/v2`.
- Records that hold secrets need their own `toString`.
- The topology request is a good first call, but it needs no specific permission, so it proves little about authorization.

## Not verified yet

`mvn test` did not run where this was written: the sandbox refused Maven Central (HTTP 403). The settings tests passed there under a temporary stand-in for JUnit, and the sources compiled against stand-ins for the client classes. For the real result see the `java` job in the repository's GitHub Actions. Nothing was run against a Camunda cluster.
