# Day 8: connecting a Java application to Camunda 8.10

**Plan topic:** Java Camunda 8 client, dependencies, configuration, authentication.
**Assignment:** connect a Java application to Camunda 8.10.
**Project:** `java/` (Maven, Java 21).

**Docs read:** on 2026-12-05 (Asia/Kolkata). The docs.camunda.io pages under Sources are marked version 8.10.

**Build targeted:** `io.camunda:camunda-client-java:8.10.13`. The 8.10 release notes list 8.10.13 (1 December 2026) as the newest patch, and Maven Central has that artifact. The class and method names were checked against the Javadoc that javadoc.io serves as latest, which is **8.10.0-alpha3**, not 8.10.13.

**Verification, plainly:**

- **`mvn test` did not run where this was written.** `mvn -q test` in `java/` and in `Day-8/` failed before compiling because Maven could not resolve `repo.maven.apache.org`; sent through the sandbox's proxy, the same host was refused with HTTP 403. No dependency or plugin could be downloaded.
- The 14 tests in `EnvironmentSettingsTest` were run there with plain `javac` and `java`, using a small temporary stand-in for JUnit's two annotations and assertions. All 14 passed. That is not a JUnit run.
- All Java sources, tests included, compiled against temporary hand-written stand-ins for the client classes, typed from the Javadoc. That catches mistakes in my code, not differences in the real library.
- The tests that need the real client (`CamundaClientFactoryTest`, `ConnectionCheckTest`) have not been run locally at all. The CI workflow now has a `java` job that runs `mvn test` on GitHub Actions; look there for the real result.
- **Nothing was run against a Camunda cluster.**

## What I built

A small application that reads its connection settings from the environment, builds a `CamundaClient`, and asks the cluster for its topology. Later days add job workers to the same project.

| File under `java/src/main/java/io/github/vitthal4288264/camunda30/` | Role |
|------|------|
| `config/EnvironmentSettings.java` | reads and checks the environment variables |
| `config/ConnectionSettings.java` | self-managed or SaaS |
| `config/Authentication.java` | none, basic or OIDC; secrets are masked when printed |
| `config/CamundaClientFactory.java` | turns settings into a `CamundaClient` |
| `config/ConfigurationException.java` | a setup mistake, reported without secret values |
| `ConnectionCheck.java` | `main`: connect, print the topology, exit 0, 1 or 2 |

Why a settings layer when the client already reads the environment itself: it fails before the first request, with the name of the missing variable, and it can be tested without a cluster. It also refuses combinations I would not want to guess about, such as a username and a client secret at the same time.

## Dependencies and versions

| Artifact | Version | Checked at |
|----------|---------|------------|
| `io.camunda:camunda-client-java` | 8.10.13 | Maven Central artifact page, release notes |
| `org.slf4j:slf4j-simple` (runtime) | 2.0.20, the same version as the `slf4j-api` the client declares | Maven Central artifact page |
| `org.junit:junit-bom` and `junit-jupiter` (test) | 6.1.3 | JUnit user guide |
| `maven-compiler-plugin`, `maven-surefire-plugin` | 3.16.0, 3.6.1 | Apache Maven plugin index |
| `exec-maven-plugin` | 3.8.0 | MojoHaus plugin page |

The CI job uses `actions/setup-java@v5` with Temurin 21. GitHub's changelog shows v5 releases; I did not check whether it is the newest major.

## Configuration

Every name below except the last two is a variable the Java client itself reads (from the Javadoc of `CamundaClientEnvironmentVariables`). `java/.env.example` lists them all.

| Variable | Used for |
|----------|----------|
| `CAMUNDA_REST_ADDRESS` | Orchestration Cluster REST address, **without** `/v2`; default here `http://localhost:8080` |
| `CAMUNDA_GRPC_ADDRESS` | gRPC address; default here `http://localhost:26500` |
| `CAMUNDA_BASIC_AUTH_USERNAME`, `CAMUNDA_BASIC_AUTH_PASSWORD` | basic authentication |
| `CAMUNDA_CLIENT_ID`, `CAMUNDA_CLIENT_SECRET` | OIDC client credentials (also used for SaaS) |
| `CAMUNDA_TOKEN_AUDIENCE`, `CAMUNDA_TOKEN_SCOPE` | token audience (required here for OIDC) and optional scope |
| `CAMUNDA_AUTHORIZATION_SERVER_URL`, `CAMUNDA_WELL_KNOWN_CONFIGURATION_URL`, `CAMUNDA_ISSUER_URL` | where to get the token; at least one for OIDC |
| `CAMUNDA_CLUSTER_ID`, `CAMUNDA_CLUSTER_REGION` | SaaS; **these two names are this project's own** |

Which variables are set picks the mode: a cluster id or region means SaaS; otherwise a username or password means basic; otherwise any OIDC variable means OIDC; otherwise no authentication. Blank values count as unset.

## Authentication by distribution

From the REST API authentication page:

| Distribution | Default | Mode to use here |
|--------------|---------|------------------|
| Camunda 8 Run, Docker Compose | none | set nothing |
| Helm | basic | username and password |
| Production self-managed with an identity provider | OIDC | client credentials |
| SaaS | OIDC, required | cluster id, region, client id, client secret |

## How to run it

Tests (needs access to Maven Central, no cluster):

```bash
cd java
mvn -q test
```

Against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](day07_deploy_and_troubleshoot.md); it needs no credentials by default.

```bash
cd java
mvn -q compile exec:java
```

With basic authentication turned on:

```bash
export CAMUNDA_BASIC_AUTH_USERNAME=<user>
export CAMUNDA_BASIC_AUTH_PASSWORD=<password>
mvn -q compile exec:java
```

With an identity provider:

```bash
export CAMUNDA_REST_ADDRESS=https://<your cluster>
export CAMUNDA_GRPC_ADDRESS=https://<your gRPC endpoint>
export CAMUNDA_CLIENT_ID=<client id>
export CAMUNDA_CLIENT_SECRET=<client secret>
export CAMUNDA_TOKEN_AUDIENCE=<audience>
export CAMUNDA_ISSUER_URL=<issuer URL of your realm or tenant>
mvn -q compile exec:java
```

Or copy `java/.env.example` to `java/.env`, fill it in and load it with `set -a; . ./.env; set +a`. `.env` is ignored by git.

On success the program prints one `connecting with ...` line and one `connected: gateway ..., n broker(s), n partition(s), replication factor n` line. Exit code 1 means the request failed, 2 means the settings are wrong.

## What the tests cover

- `EnvironmentSettingsTest`: defaults, each mode, missing and contradictory variables, bad addresses, `/v2` in the REST address, and that no secret appears in printed settings or error messages.
- `CamundaClientFactoryTest`: builds real clients and checks the addresses, the REST preference and the type of credentials provider. SaaS: the derived addresses mention the cluster id and region.
- `ConnectionCheckTest`: runs the real client against a tiny stand-in HTTP server on the loopback interface and checks `GET /v2/topology`, the basic and bearer headers, the token request, a rejected password and the exit codes. The stand-in is not Camunda; its response uses the field names of the client's REST model.

## What I learned

- In 8.10 the library is `camunda-client-java`, the package is `io.camunda.client` and the entry point is `CamundaClient`. The Zeebe client is removed.
- The Camunda Java client talks REST by default. gRPC is opt-in with `preferRestOverGrpc(false)`, and the Javadoc notes that job streaming works only over gRPC.
- Environment variables override values set in code. There are two separate switches: `applyEnvironmentVariableOverrides(false)` on the client builder and `applyEnvironmentOverrides(false)` on each credentials provider builder. I turn both off in the self-managed paths so the checked settings are the ones used.
- The REST address carries no `/v2`. The docs show it without, and the client has a `/v2` constant (`HttpClientFactory.REST_API_PATH`), so I read that as the client appending it. This differs from `CAMUNDA_REST_URL` of the day 7 Python script, which includes it.
- The builder's Javadoc gives `https://0.0.0.0:8080` as its default REST address, while the getting started page speaks of `http://localhost:8080`. Setting both addresses explicitly avoids depending on either.
- A Java record prints all its components. Records that hold a password or secret need their own `toString`.
- Authentication is not authorization: a valid token without the needed permissions gets `403`. The topology endpoint needs no specific permission, which makes it a good first request, and for the same reason success does not show that deploying or working jobs is allowed.
- The official client fetches OIDC tokens itself, caches them and refreshes them when they expire.

## Questions answered

**How does a Java application connect to Camunda 8.10?** Add `camunda-client-java`, build a `CamundaClient` with the REST and gRPC addresses and a credentials provider, send a request, close the client.

**What do I have to configure for a local cluster?** Nothing, with the defaults of Camunda 8 Run and Docker Compose.

**Where does the token URL come from?** The getting started page lists three sources in order of priority: an explicit token URL, the well-known configuration URL, then the issuer URL.

**Is basic authentication fine for production?** The authentication page warns that the password is checked on every request, which limits throughput.

## Not covered or not verified

- Whether the project compiles and passes against the real 8.10.13 jar was not confirmed locally (see Verification above).
- Client authentication with X.509 certificates (mTLS) is not implemented.
- The SaaS environment block on the getting started page uses `CAMUNDA_OAUTH_URL`. The constants in the 8.10.0-alpha3 Javadoc have no variable of that name; they have `CAMUNDA_AUTHORIZATION_SERVER_URL`. I did not find out which 8.10.13 reads. This project relies on neither for SaaS: it uses the cloud builder with cluster id and region.
- I did not check whether the token provider that the SaaS cloud builder creates internally still reads OAuth variables such as the authorization server URL.
- Physical tenants, tenant ids, custom CA certificates and gRPC are not set up here.

## Sources

- [Java client: getting started](https://docs.camunda.io/docs/apis-tools/java-client/getting-started/)
- [Migrate to the Camunda Java Client](https://docs.camunda.io/docs/apis-tools/migration-manuals/migrate-to-camunda-java-client/)
- [REST API authentication](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/orchestration-cluster-api-rest-authentication/)
- [Get cluster topology](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/get-topology/)
- [8.10 release notes](https://docs.camunda.io/docs/reference/announcements-release-notes/8100/8100-release-notes/)
- Javadoc 8.10.0-alpha3: [CamundaClientBuilder](https://javadoc.io/doc/io.camunda/camunda-client-java/latest/io/camunda/client/CamundaClientBuilder.html), [environment variable and field constants](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/constant-values.html), [OAuthCredentialsProviderBuilder](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/impl/oauth/OAuthCredentialsProviderBuilder.html), [BasicAuthCredentialsProviderBuilder](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/impl/basicauth/BasicAuthCredentialsProviderBuilder.html), [Topology](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/api/response/Topology.html)
- [camunda-client-java 8.10.13 on Maven Central](https://central.sonatype.com/artifact/io.camunda/camunda-client-java/8.10.13), [slf4j-simple 2.0.20](https://central.sonatype.com/artifact/org.slf4j/slf4j-simple/2.0.20)
- [JUnit 6.1.3 build support](https://docs.junit.org/6.1.3/running-tests/build-support.html), [Maven plugins](https://maven.apache.org/plugins/), [exec-maven-plugin](https://www.mojohaus.org/exec-maven-plugin/plugin-info.html)
- [setup-java v5.5.0 changelog](https://github.blog/changelog/2026-07-08-setup-java-v5-5-0-signature-verification-kona-jdk-and-maven-fixes) (search result title only)
