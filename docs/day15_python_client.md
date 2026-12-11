# Day 15: connecting a Python application to Camunda 8.10

**Plan topic:** Python Camunda client ecosystem, environment setup, authentication.
**Assignment:** connect Python to Camunda 8.10.
**Project:** `python/` (new, Python 3.10 or later). The first day of the Python track, so it starts from nothing; the Java project of days 8 to 14 is not touched.

**Docs read:** on 2026-12-12 (Asia/Kolkata). The docs.camunda.io pages under Sources are marked version 8.10.

**Build targeted:** `camunda-orchestration-sdk==10.4.6` from PyPI (uploaded 2026-12-01 according to PyPI). The 8.10 docs say v10 of the SDK tracks Camunda 8.10, and the install page gives the rule: SDK `n.y.z` matches server `8.n`. The 8.10 docs do not name a patch of the SDK, so the exact pin is the newest release I could install, not a number from the docs. The installed package was inspected directly (its source, its models, its configuration resolver) wherever the docs were silent; those places are marked below.

**Verification, plainly:**

- `pytest -q` in `python/`: **78 passed**, on Python 3.11, 3.12 and 3.13, with the real SDK 10.4.6 installed from PyPI. Python 3.10, the minimum, was not available here; the `python-client` job in the repository's GitHub Actions runs 3.10 and 3.13.
- The SDK is real in these tests, the cluster is not. `python/tests/stub_cluster.py` is a small HTTP server on the loopback interface that plays the topology endpoint and an identity provider's token endpoint, and records what the SDK sent. Its topology answer follows the "Get cluster topology" page and the SDK's own model.
- I broke the code on purpose three ways (no explicit audience, no explicit configuration passed to the SDK, no check of the token URL's scheme) and the tests failed each time.
- **Nothing was run against a Camunda cluster**, so I do not know that a real 8.10 cluster accepts what the SDK sends here. `python -m camunda30.connection_check` against a real cluster is documented below, not executed. The only run without a stand-in was against nothing: with no cluster listening it ends with exit code 1 and `ConnectError: [Errno 111] Connection refused`, as designed.

## What I built

A small application that reads its connection settings from the environment, checks them, builds a client with the official SDK and asks the cluster for its topology. Later days add job workers to the same project.

| File under `python/` | Role |
|------|------|
| `src/camunda30/config.py` | reads and checks the environment variables; three authentication modes; secrets never printed |
| `src/camunda30/client_factory.py` | settings to a synchronous `CamundaClient` or an asynchronous `CamundaAsyncClient` |
| `src/camunda30/connection_check.py` | `main`: connect, print the topology, exit 0, 1 or 2 |
| `tests/stub_cluster.py` | the loopback stand-in described above |
| `tests/test_config.py` | the settings layer (no SDK, no network) |
| `tests/test_client_factory.py` | the real SDK built from the settings; no request is sent |
| `tests/test_connection_check.py` | the real SDK against the stand-in, plus the check with a fake client |
| `.env.example` | every variable the settings read; no secrets |
| `pyproject.toml` | the exact SDK pin, a `dev` extra with pytest, the `camunda30-check` command |

Why a settings layer when the SDK already reads `CAMUNDA_*` from the environment, and its docs recommend that:

1. **It fails before the first request and names the variable**, never printing a secret.
2. **The SDK resolves two risky situations silently.** With only `CAMUNDA_BASIC_AUTH_USERNAME` set, the SDK falls back to no authentication (it only infers a strategy when both halves of a pair are present). With only a client id and secret set, it chooses OAuth with the default token URL, which is Camunda SaaS's login address. Both are observed in the code and pinned by `test_characterization_*` in `test_client_factory.py`. The settings layer turns the first into an error and makes the token URL required, so a client secret only goes where someone wrote the address.
3. **One explicit configuration wins over the environment inside the SDK**, so the checked values are the values used.

## Dependencies and versions

| Package | Version | Checked at |
|---------|---------|------------|
| `camunda-orchestration-sdk` | `==10.4.6` | PyPI (`pip index versions`, JSON metadata), docs for the version rule |
| its dependencies | `httpx>=0.28.1,<1`, `attrs`, `pydantic>=2`, `python-dateutil`, `loguru`, `python-dotenv`, `sniffio`; Python `>=3.10` | PyPI metadata of 10.4.6; the docs also say Python 3.10 or later |
| `pytest` (dev extra) | `>=8`; 9.2.0 was installed | PyPI |
| `setuptools` (build backend) | `>=68`, a lower bound only | not researched |

Bumping the SDK: change the pin, run the tests, read the SDK's release notes on GitHub (linked from the install page) and, if the cluster minor changed, move to the SDK major with the same number.

## The Python client ecosystem

- **Official:** `camunda-orchestration-sdk`, documented under APIs & tools, API Clients, Python SDK. It is a client for the Orchestration Cluster REST API, with a synchronous `CamundaClient` and an asynchronous `CamundaAsyncClient`, OAuth and basic authentication, long-polling job workers (they need the async client) and pluggable logging. This is what the track uses.
- **Community:** the 8.10 page "Community-supported component clients" lists one Python client, a gRPC-based Zeebe client on GitLab. Camunda says it does not support community extensions. A package called `pyzeebe` exists on PyPI (4.7.0 is the newest `pip` shows) but is not on that page. I evaluated neither, so I make no claim about how either works with 8.10. Per the day 8 notes, the Zeebe client was removed from the Java side in 8.10.
- **Direct REST:** the Orchestration Cluster REST API is plain HTTP and JSON, so `urllib` works too. `tools/camunda_ops.py` from day 7 does exactly that with the standard library.

## Environment setup

```bash
cd python
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"      # the SDK at the pinned version, pytest, and the project in editable mode
pytest -q                    # 78 tests, no cluster needed
```

## Configuration

The variable names are the SDK's own (configuration reference of the 8.10 docs). `python/.env.example` lists them; copy it to `python/.env`, fill it in and load it with `set -a; . ./.env; set +a`. Blank values count as unset.

| Variable | Meaning here |
|----------|--------------|
| `CAMUNDA_REST_ADDRESS` (alias `ZEEBE_REST_ADDRESS`) | Orchestration Cluster REST address; default `http://localhost:8080/v2`; `/v2` is added when missing, an address with a user name, query or fragment is refused; the two names may not disagree |
| `CAMUNDA_AUTH_STRATEGY` | `NONE`, `BASIC` or `OAUTH`, in any case; inferred from the credentials when empty |
| `CAMUNDA_BASIC_AUTH_USERNAME`, `CAMUNDA_BASIC_AUTH_PASSWORD` | basic authentication; both or neither |
| `CAMUNDA_CLIENT_ID`, `CAMUNDA_CLIENT_SECRET` (aliases `CAMUNDA_CLIENT_AUTH_CLIENTID`, `CAMUNDA_CLIENT_AUTH_CLIENTSECRET`) | OAuth client credentials |
| `CAMUNDA_OAUTH_URL` | token endpoint; **required here for OAuth** and must be https (plain http only for localhost) |
| `CAMUNDA_TOKEN_AUDIENCE` | optional; the SDK default `zeebe.camunda.io` is used otherwise, and a test compares that constant with the installed SDK |
| `CAMUNDA_TENANT_ID` | optional default tenant |
| `CAMUNDA_LOAD_ENVFILE` | **refused** here, because the SDK would merge a `.env` file underneath the checked values; load the file into the shell instead |

Not read by the settings layer, so still handled by the SDK itself: `CAMUNDA_MTLS_*`, `CAMUNDA_SDK_LOG_LEVEL`, `CAMUNDA_TOKEN_CACHE_DIR`, `CAMUNDA_SDK_BACKPRESSURE_PROFILE`, `CAMUNDA_WORKER_*`.

Which variables are set picks the mode: basic variables mean BASIC, client variables mean OAUTH, nothing means NONE. Both groups without `CAMUNDA_AUTH_STRATEGY` is an error, and so is a strategy that contradicts the variables that are set (for example `BASIC` with a client id).

## Authentication by distribution

Same picture as on day 8, from the REST API authentication page:

| Distribution | Default | Mode to use here |
|--------------|---------|------------------|
| Camunda 8 Run, Docker Compose | none | set nothing |
| Helm | basic | `BASIC` with username and password |
| Production self-managed with an identity provider | OIDC | `OAUTH` with `CAMUNDA_OAUTH_URL` set to your provider's token endpoint |
| SaaS | OAuth, required | `OAUTH`; the SDK's default token URL is SaaS's login address (configuration reference), so set `CAMUNDA_OAUTH_URL` explicitly to that default. Where the client id, the secret and the REST address come from in SaaS, and what the address looks like, I did not verify |

## How to run it

Tests (no cluster, no Camunda account):

```bash
cd python
pytest -q
```

Against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](day07_deploy_and_troubleshoot.md); it needs no credentials by default.

```bash
cd python
python -m camunda30.connection_check            # or: camunda30-check --timeout 5
```

With basic authentication turned on:

```bash
export CAMUNDA_BASIC_AUTH_USERNAME=<user>
export CAMUNDA_BASIC_AUTH_PASSWORD=<password>
python -m camunda30.connection_check
```

With an identity provider:

```bash
export CAMUNDA_REST_ADDRESS=https://<your cluster>
export CAMUNDA_CLIENT_ID=<client id>
export CAMUNDA_CLIENT_SECRET=<client secret>
export CAMUNDA_OAUTH_URL=<your provider's token endpoint>
export CAMUNDA_TOKEN_AUDIENCE=<audience, if not zeebe.camunda.io>
python -m camunda30.connection_check
```

On success it prints one `connecting with ...` line and one `connected: gateway ..., n broker(s), n partition(s), replication factor n` line. Exit code 1 means the request failed, 2 means the settings are wrong.

## What the tests cover

- `test_config.py`: defaults, the `/v2` rule, bad addresses (without echoing them), aliases and their conflicts, each mode, half pairs, contradictions, the https rule for the token URL, that every problem is reported at once, and that no secret appears in `repr`, `str`, `describe()` or an error.
- `test_client_factory.py`: each mode builds the matching SDK authentication; the SDK ends up with the same address the settings computed; explicit settings beat stray `ZEEBE_REST_ADDRESS`, `CAMUNDA_REST_ADDRESS_EXACT` and alias variables set afterwards; a blank audience in the environment does not reach the token request; the two characterization tests; the tenant; the async client.
- `test_connection_check.py`: against the stand-in: no header without authentication, the basic header, the OAuth token request (grant type, client id, audience) followed by a bearer request, a wrong password (HTTP 401), a refused client secret, a closed port, the timeout option, a wrong path (404), settings errors that never reach the network, a configuration the SDK itself rejects, an answer without the 8.10-only fields, and the check with a fake client that must always be closed.

## What I learned

- **The SDK major follows the server minor.** `10.y.z` is for `8.10`. An older SDK against a newer cluster loses exhaustive typing for enums that gained members; a newer SDK against an older cluster may call things that do not exist. The topology answer is a concrete case: the docs mark `brokerId` and the partition `state` as added in 8.10, and SDK 10 requires both, so an answer without them ends in the SDK's `MissingRequiredFieldError` ("usually means the server and SDK versions do not match"). My first version let that escape as a traceback; the check now reports it and exits with 1.
- **The REST address may be given with or without `/v2`; the SDK adds it.** Different from the Java client (no `/v2`) and from `CAMUNDA_REST_URL` in the day 7 script (with `/v2`), so three conventions now live in this repository.
- **Precedence is `.env` file < environment < explicit configuration.** Explicit keys win; keys left out still come from the environment. That is why the settings layer passes everything it owns, and why a blank `CAMUNDA_TOKEN_AUDIENCE=` exported from an empty `.env` line would otherwise arrive at the identity provider as an empty audience (the SDK passes blank values through).
- **The OAuth client secret travels in the body of a POST to the token URL** (read from the SDK source and seen in the stand-in's recording), together with the grant type, client id and audience. Hence the https rule.
- **`get_topology()` needs no permission** (the docs say so for the endpoint), so success proves the address, the network path and that the credentials are not rejected, but not that deploying or working jobs is allowed. Same lesson as day 8.
- **Python 3.10 is the floor**, so the code keeps to its syntax (`from __future__ import annotations`, `Union` where a type is evaluated at run time). I could only run 3.11 to 3.13 here.
- A subtle trap I hit: running Python from inside the package's installed directory made its `types.py` shadow the standard library `types`. Not a Camunda problem; a reminder to inspect installed packages from somewhere neutral.

## Questions answered

**How does a Python application connect to Camunda 8.10?** `pip install camunda-orchestration-sdk`, set the `CAMUNDA_*` variables, build a `CamundaClient()`, call a method (`get_topology()`), close the client (a `with` block does it).

**Sync or async client?** Both have the same methods. Use the synchronous one in scripts and the async one with FastAPI, `asyncio` code and job workers. The docs say workers require the async client, which is why this project already has `build_async_client`, used from day 16 on.

**What has to be configured for a local cluster?** Nothing, with the defaults of Camunda 8 Run.

**Where does the token URL come from?** From `CAMUNDA_OAUTH_URL`. The SDK's default is Camunda SaaS's login address. This project makes you write it.

## Not covered or not verified

- Nothing ran against a real cluster, SaaS or self-managed. The stand-in is not Camunda.
- Python 3.10 was not run locally (CI does).
- mTLS and custom CAs (`CAMUNDA_MTLS_*`) are the SDK's feature and are not set up or tested here.
- Token disk caching (`CAMUNDA_TOKEN_CACHE_DIR`) is left at the SDK default (disabled when unset, per the docs).
- The SDK's own repository (`camunda/orchestration-cluster-api-python`) and its release notes were linked from the docs but not read.
- The install page of the 8.10 docs still says the first stable release "will be 8.9.0" and shows `8.9.0.dev` examples, while PyPI has 10.x releases and the migration page says v10 tracks 8.10. I went with PyPI and the migration page; the page looks out of date.
- I read the SDK's source for the configuration resolver, the authentication providers and the topology models. `client.configuration` and `client.auth_provider`, which the tests use, are attributes I found there, not ones the docs describe.
- The REST address format for SaaS, and whether SDK 10.4.6 behaves differently towards a SaaS token endpoint, were not checked.

## Sources

- [Python SDK](https://docs.camunda.io/docs/apis-tools/python-sdk/), [Installing the SDK to your project](https://docs.camunda.io/docs/apis-tools/python-sdk/installing-the-sdk-to-your-project/), [Using the SDK](https://docs.camunda.io/docs/apis-tools/python-sdk/using-the-sdk/)
- [Quick start (zero-config)](https://docs.camunda.io/docs/apis-tools/python-sdk/quick-start-zero-config-recommended/), [Programmatic configuration](https://docs.camunda.io/docs/apis-tools/python-sdk/programmatic-configuration-use-sparingly/), [Authentication](https://docs.camunda.io/docs/apis-tools/python-sdk/authentication/), [Configuration reference](https://docs.camunda.io/docs/apis-tools/python-sdk/configuration-reference/), [Self-signed TLS / mTLS](https://docs.camunda.io/docs/apis-tools/python-sdk/self-signed-tls-mtls/)
- [Migrating from v9 to v10](https://docs.camunda.io/docs/apis-tools/python-sdk/migrating-from-v9-to-v10/)
- [Community-supported component clients](https://docs.camunda.io/docs/apis-tools/community-clients/)
- [REST API authentication](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/orchestration-cluster-api-rest-authentication/), [Get cluster topology](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/get-topology/)
- [camunda-orchestration-sdk on PyPI](https://pypi.org/project/camunda-orchestration-sdk/), [pyzeebe on PyPI](https://pypi.org/project/pyzeebe/) (version listing only)
