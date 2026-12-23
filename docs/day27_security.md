# Day 27: securing the Java and Python integrations: OAuth2 clients, RBAC, secrets and tenants

Both tracks already knew how to authenticate (day 8 for Java, day 15 for Python: none, basic or OAuth2 client credentials). Today they learn what an attacker, a typo or a careless deployment can do with those settings, and what the cluster side of the same story looks like: who may call which endpoint, and which tenant a call belongs to.

Target: docs version 8.10, read on 2026-12-24 (Asia/Kolkata). The Python code runs on `camunda-orchestration-sdk` 10.4.6. The Java project targets `io.camunda:camunda-client-java:8.10.13` (day 8); the Javadoc I could read is the one of `8.10.0-alpha3`, so every Java client name below is checked against that alpha and not against 8.10.13. **Nothing was run against a Camunda cluster.** The cluster-side requests are **documented, not executed**.

## What I built

- **Python settings** (`python/src/camunda30/config.py`, `secret_files.py`): tenants (`CAMUNDA_TENANT_IDS`, validated, passed to the SDK so workers ask for those tenants), a refusal to send credentials over plain `http` to another machine (opt out with `CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS=true`), the OAuth2 token kept off the disk (`CAMUNDA_TOKEN_DISK_CACHE_DISABLE` is always set), and `NAME_FILE` secrets for every entry point (check, workers, API) and not only the order application.
- **Java settings** (`config/SecretFiles.java`, `TenantSettings.java`, `EnvironmentSettings.java`, `CamundaClientFactory.java`): the same four rules, with the Java client's own variable names for tenants (`CAMUNDA_DEFAULT_TENANT_ID`, `CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS`) and the new overload `CamundaClientFactory.create(settings, tenants)` that sets `defaultTenantId` and `defaultJobWorkerTenantIds` on the builder.
- **`tools/camunda_security.py`**: the access model of the order services as data (four roles, their permissions and the reason for each), `plan` to read it, `apply` to send it to a cluster (`--dry-run` shows every request; a real run needs `--yes`). It checks every process id against the models of this repository.
- **`Day-27/`**: the snapshot with both projects and the tool.

## How Camunda 8.10 secures an API call, as I read the pages

- **Authentication and authorization are two checks.** Authentication answers "who is calling" (a 401 when it fails); authorization answers "may this caller do this" (a 403 when no authorization matches). The REST authentication page lists three methods: none (the default of Camunda 8 Run and Docker Compose, by my reading of its table), basic (the default of the Helm chart; the password is checked on every request) and OIDC (required in SaaS). The official clients take care of fetching and refreshing OAuth2 tokens, which is why the Java and Python settings only carry a client id, a secret and an audience.
- **Authorization is deny by default and has no deny rules.** You grant permissions to an owner (user, client, role, group, mapping rule) on a resource type and a resource id. Checks are switched on with `camunda.security.authorizations.enabled: true` (the property the page names; I did not try it). With them off, any authenticated caller can do anything, so a secured-looking cluster can still be wide open.
- **What a call needs** (endpoint pages, all version 8.10):

  | Call | Resource type | Permission |
  | --- | --- | --- |
  | create authorization | `AUTHORIZATION` | `CREATE` |
  | create role / assign a role to a client | `ROLE` | `CREATE` / `UPDATE` |
  | create tenant / assign a client to a tenant | `TENANT` | `CREATE` / `UPDATE` |
  | deploy (`POST /deployments`) | `RESOURCE` | `CREATE` |
  | create a process instance | `PROCESS_DEFINITION` (by process id) | `CREATE_PROCESS_INSTANCE` |
  | activate, complete, fail a job, throw a job error | `PROCESS_DEFINITION` | `UPDATE_PROCESS_INSTANCE` |
  | publish a message | `MESSAGE` (by name) | `CREATE` |
  | correlate a message | decided at runtime from the subscription | `CREATE_PROCESS_INSTANCE` for a start event, `UPDATE_PROCESS_INSTANCE` for an intermediate one |

- **A worker needs the permission on the process, not on the job type.** Activation returns only the jobs the caller may work. A worker without `UPDATE_PROCESS_INSTANCE` on a process therefore gets, as I read the page, an empty answer and not an error, which would be the quietest way for a deployment to break.
- **The cluster does not validate resource ids** when you create an authorization (the page says so: you may authorize a process that is not deployed yet). A typo in a process id is accepted and never matches. That is why `camunda_security.py` compares its ids with the models.
- **`CREATE` on `RESOURCE` is the dangerous one.** It exists for the wildcard only, and the page warns that whoever may deploy resources can run new code in the cluster. Give it to a pipeline identity, never to an application.
- **Secrets.** `SECRET` has `READ` (list references) and `REVEAL` (see values). The secret-resolution page says workers receive the resolved plaintext, tells you not to write resolved values back into process variables, and says a rotated secret is picked up without a restart, subject to a cache time. The authorizations page adds that the `SECRET` authorizations guard the endpoints that list and resolve, not the broker's own resolution of `camunda.secrets.<name>` in a model.
- **Multi-tenancy** is off by default. A tenant id is letters, digits, `-`, `_` and `.`, at most 31 characters, and `<default>` is reserved. A job worker names the tenants it works (`tenantIds` in the activation request). Before you switch it on, every principal that must keep working has to be assigned to its tenants and also to `<default>` (my reading of the page; not tried).

## The access model of the order services

| Role | For | Permissions |
| --- | --- | --- |
| `order-worker` | the Python and Java job workers | `UPDATE_PROCESS_INSTANCE` on `order-fulfillment` and `customer-validation` |
| `order-api` | the FastAPI service | `CREATE_PROCESS_INSTANCE` on `customer-validation` |
| `order-operator` | `tools/cancel_order.py` (start, cancel, refund) | `CREATE_PROCESS_INSTANCE` on `order-with-cancellation` and `payment-refund`, `UPDATE_PROCESS_INSTANCE` on `order-with-cancellation` |
| `order-deployer` | a deployment pipeline | `CREATE` on `RESOURCE` `*` |

Each client (one OAuth2 client id per service) gets the roles it needs and nothing else: the worker cannot start orders, the API cannot work jobs, nobody but the pipeline can deploy, and nobody here can terminate an instance (`CANCEL_PROCESS_INSTANCE` is in no role). The role ids and the client ids are the tool's own conservative rules; I did not find the cluster's rules for them in the pages I read.

**Not covered, on purpose.** The authorization belongs to the *process*, so a second process that reuses a job type needs its own grant. Five learning models reuse job types the workers serve (`validate-customer`, `reserve-inventory`, `process-payment`): `order-payment`, `order-processing`, `order-with-cancellation`, `batch-customer-verification` and `batch-verification-fail-fast`. The worker role does not cover them, because they are not part of the deployed application (`order-fulfillment` and `customer-validation`). If you deploy one next to the workers, its jobs will never be activated until the worker role gets that process too. A test lists these processes from the models, so a new model that reuses a job type has to be named here or the test fails. The message `order-cancel-requested` starts an event subprocess, a case the correlate page does not spell out, so the operator's `UPDATE_PROCESS_INSTANCE` on `order-with-cancellation` is my reading and **not verified**.

## Design choices worth remembering

- **Credentials never travel over plain `http` to another machine.** Basic authentication sends the password on every request, and a client credentials request sends the secret. Both settings layers refuse `http` to anything but `localhost`, `127.0.0.1` and `::1` when credentials are set, and name the variable, not the address. A Compose network is a legitimate case, so the refusal has an explicit, project-named switch. Calls without credentials are unchanged.
- **The token stays in memory.** The Python SDK can cache the OAuth2 token on disk when a cache folder is configured. I always set `CAMUNDA_TOKEN_DISK_CACHE_DISABLE`, because a stray `CAMUNDA_TOKEN_CACHE_DIR` in an environment is easy to forget and a token on disk is a credential in a file. The test shows the stray variable turns the cache on without that setting and not with it.
- **Secrets from files everywhere.** The two Camunda secrets can come from `NAME_FILE` for every Python entry point and for the Java mains. Both set is an error; the messages name the variable and never quote a path or a value.
- **Settings validate; they do not echo.** A bad tenant id is reported by variable name only.
- **The Spring Boot worker is untouched.** Spring reads its own properties; the Spring Boot docs describe `spring.config.import=optional:configtree:/run/secrets/` for mounted secrets (set through `SPRING_CONFIG_IMPORT`). I documented it in `java/.env.example` and did not change `application.yaml`, because I cannot run the worker here.

## Known gaps, on purpose

- No mutual TLS, no OIDC discovery check, no audience validation test: the Java client getting-started page mentions them, and I only documented where they are.
- Nothing rotates a secret. The process reads a file once at start; a changed file needs a restart (the *cluster's* secret store is another matter, see above).
- `apply` is not known to be idempotent: a second run may meet roles that exist already, and I did not verify what the cluster answers (the create role page lists a 409). It stops at the first failed request and says how many went through.
- The Java client factory, `ConnectionCheck`, `WorkerApp` and their test were edited but could not be compiled here (see below).

## The script

```bash
python tools/camunda_security.py plan                    # the four roles and why
python tools/camunda_security.py plan --json
python tools/camunda_security.py apply --assign order-worker=orders-worker --assign order-api=orders-api --tenant acme --dry-run
python tools/camunda_security.py apply --assign order-worker=orders-worker --tenant acme --yes   # needs a cluster
```

`apply` creates the tenant, the roles that were assigned, their authorizations (owner type `ROLE`), the role assignments and the tenant assignments, in that order, through `POST /tenants`, `POST /roles`, `POST /authorizations`, `PUT /roles/{roleId}/clients/{clientId}` and `PUT /tenants/{tenantId}/clients/{clientId}`. Only the roles that are assigned are created. It reads the same environment variables as `camunda_ops.py` and prints no credential.

## How to open and run it

- Without a cluster, from the repo root: `python tools/validate_bpmn.py`, `pytest -q`, `python tools/camunda_security.py plan`, `python tools/camunda_security.py apply --assign order-worker=orders-worker --dry-run`.
- Python track: `pip install -e "python[dev]"`, then `pytest -q` inside `python`. A secured connection: set `CAMUNDA_REST_ADDRESS` to an `https` address, `CAMUNDA_CLIENT_ID`, `CAMUNDA_CLIENT_SECRET_FILE`, `CAMUNDA_TENANT_IDS` (see `python/.env.example`), then `camunda30-check`.
- Java track: `mvn test` inside `java` (needs Maven Central); the new variables are in `java/.env.example`.
- With a secured cluster (**documented, not executed**): create one OAuth2 client per service in your identity provider, run `apply` with `--dry-run`, read the requests, then run it with `--yes` using a token of a caller that has `ROLE:CREATE`, `ROLE:UPDATE`, `AUTHORIZATION:CREATE` (and the tenant permissions). Start the worker with its client and look for jobs: an empty poll with a healthy connection points at a missing `UPDATE_PROCESS_INSTANCE`.

## What I learned

- A secure setup is mostly *small* decisions that fail loudly: a refused URL, a refused tenant id, a file that cannot be read. Each one is cheaper to check at start than to debug in production.
- Authorization belongs to the process, and a worker's failure mode is silence. The role design starts from "which processes does this service touch", not from "which job types".
- The cluster trusts the ids you give it. Anything that creates authorizations should check them against the models first.
- The tenant and the role are two different questions: *what* may this caller do, and *whose* data may it see. A client needs both.
- Secrets are safer in files than in the environment, safest not in the process at all; the cluster's secret store (`camunda.secrets.`) is how a model can use a secret without the worker ever seeing it.

## Questions answered

- **Authentication or authorization?** Authentication is who you are (401); authorization is what you may do (403). They are configured separately, and authorization checks must be switched on.
- **How does a service authenticate with OAuth2?** With client credentials: client id, secret, audience and a token URL; the official clients fetch and refresh the token. Both tracks read these from the environment (or `_FILE`) and never log them.
- **What permission does a worker need?** `UPDATE_PROCESS_INSTANCE` on each process whose jobs it serves.
- **How do I give a client its permissions?** Put the permissions on a role, assign the role to the client (`PUT /roles/{roleId}/clients/{clientId}`).
- **How do I keep a secret out of a repository and a log?** Environment variable or `_FILE`, `.env.example` with empty values, messages that name the variable and not the value.
- **What does multi-tenancy change for a client?** It names the tenant of what it starts and the tenants of the jobs it works, and the cluster checks that it belongs to them.

## What was checked and what was not

- **Checked, Python:** 50 tests in `python/tests/test_security_settings.py` (tenant validity and lists, the worker's activation request carrying `tenantIds`, the plaintext guard for basic, OIDC and the token URLs, loopback and https exceptions, secret files read by every entry point, no path or value in any message, the token never on disk with and without a stray cache variable) and the two tests of `python/tests/test_config.py` that changed on purpose. The Python suite passes.
- **Checked, tool and both tracks together:** 47 tests in `tests/test_day27_security_plan.py`: every grant against the names the docs list, every process id against the models, the worker role against the job types the Python workers serve, the API role against the process `api.py` starts, the operator role against `cancel_order.py`, the order and bodies of every request, `--yes` and `--dry-run`, stopping at the first failure, no token in any output, a real HTTP round trip against a stand-in server, and the same names and rules in the Python and Java sources. The same 47 run from inside the `Day-27` folder. 31 more in `tests/test_day27_repo.py` check these notes, the README row, the progress file and the snapshot.
- **Checked, Java, partly:** **`mvn test` was not run: this environment could not download the Maven dependencies** (not even the JUnit BOM). I compiled `SecretFiles`, `TenantSettings`, `EnvironmentSettings` and their three test classes with plain `javac` and ran the 35 tests with a few lines of my own standing in for JUnit's annotations and assertions. That is **not JUnit and not Maven**: it shows the logic and the test expectations agree, nothing about the build. `CamundaClientFactory`, `ConnectionCheck`, `WorkerApp` and `CamundaClientFactoryTest` were **not compiled at all** (the Camunda client jar was not available), so the `java` job of the CI workflow is the first real check of them.
- **Mutation check:** I changed the code 15 ways and each change made at least one test fail. Python (4): the plaintext guard for the REST address removed, loopback no longer exempt, the disk cache flag dropped, the tenant pattern accepting anything. Java, in the stand-in run (4): the guard off, loopback not exempt, the size limit moved by one, the tenant pattern accepting anything. Tool (7): a worker grant turned into `CREATE_PROCESS_INSTANCE`, the model check disabled, an empty tenant ignored, owner type `USER`, `--yes` not needed, the deployer given `READ`, no stop at the first failure. (Moving the Python size limit is not caught: its tests are written against the constant, so they follow it. The Java test spells the number out in a message.)
- **Not verified, needs a cluster:** every request of `camunda_security.py` (the bodies are my reading of the endpoint pages, including that the role assignment answers 204 and that a 409 means "exists"); whether a worker with and without the permission behaves as the pages say; the permission a correlated cancel message needs; switching authorizations and multi-tenancy on; what the Python SDK sends when `CAMUNDA_TENANT_IDS` is set, beyond the stand-in server; the Spring configtree line; Java client behaviour in 8.10.13 (only the alpha3 Javadoc was read).
- **Not built, deliberately:** mTLS, Identity provider setup, the Spring worker's secret handling, per-tenant deployments, group-based roles, a role for reading Operate.
- **Changed from earlier days:** two Python tests changed with the new defaults: the plaintext-with-credentials case now raises unless the switch is set, and the SDK configuration always carries the disk cache flag.

## Sources

Read on 2026-12-24 (Asia/Kolkata), docs version 8.10 unless stated.

- [Orchestration Cluster REST API: authentication](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/orchestration-cluster-api-rest-authentication/)
- [Authorizations](https://docs.camunda.io/docs/components/concepts/access-control/authorizations/)
- [Create authorization](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-authorization/)
- [Create role](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-role/)
- [Assign a role to a client](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/assign-role-to-client/)
- [Create tenant](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-tenant/)
- [Assign a client to a tenant](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/assign-client-to-tenant/)
- [Create deployment](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-deployment/), [create process instance](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-process-instance/), [activate jobs](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/activate-jobs/), [complete job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/complete-job/), [fail job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/fail-job/), [throw job error](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/throw-job-error/), [publish message](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/publish-message/), [correlate message](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/correlate-message/)
- [Multi-tenancy](https://docs.camunda.io/docs/components/concepts/multi-tenancy/)
- [Secret resolution and job activation](https://docs.camunda.io/docs/components/concepts/secret-resolution-and-job-activation/)
- [Python SDK configuration reference](https://docs.camunda.io/docs/apis-tools/python-sdk/configuration-reference/)
- [Java client: getting started](https://docs.camunda.io/docs/apis-tools/java-client/getting-started/)
- [CamundaClientBuilder Javadoc, 8.10.0-alpha3](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/CamundaClientBuilder.html) and [CamundaClientConfiguration](https://javadoc.io/static/io.camunda/camunda-client-java/8.10.0-alpha3/io/camunda/client/CamundaClientConfiguration.html)
- [Spring Boot: externalized configuration, configtree](https://docs.spring.io/spring-boot/reference/features/external-config.html#features.external-config.files.configtree)
