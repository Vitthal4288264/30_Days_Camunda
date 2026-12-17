# Day 21: testing and deploying the Python application

**Plan topic:** pytest, mocking, integration tests and deployment.
**Assignment:** deploy a complete Python worker application. **Committed:** test suite, Dockerfile, run notes.
**Project:** `python/`, growing from day 20. No application code changed.
**Model:** unchanged, `bpmn/day14_order_fulfillment.bpmn`.

**Docs read:** on 2026-12-18 (Asia/Kolkata). The docs.camunda.io pages under Sources are marked version 8.10.
**Build targeted:** Camunda **8.10.13** (the version the 8.10 Docker Compose quickstart names, and the Java project uses), `camunda-orchestration-sdk==10.4.6` (still the newest on PyPI that day), base image `python:3.13-slim`.

**Verification, plainly:**

- **Where this was written** there is no Camunda cluster, and the network policy refuses Docker Hub (`403`), so no image was built or started there. Offline tests and the model validator ran there.
- I broke the order application on purpose in seven ways (handlers swapped, workers not closed, no waiting at shutdown, second stop ignored, polling not stopped, a worker's error swallowed, limits ignored). The mocked tests caught all seven.
- `tests/test_deployed_app.py` is **skipped** without a cluster. Its SDK calls were tried once against a throwaway fake server, and its expectations against the real handlers and payment stub with the model's branches written out by hand. That second try found one wrong expectation (a quantity over the inventory's limit of 1000 is an incident, not "out of stock"), now fixed.
- **The Dockerfile, `compose.yaml` and the engine tests are checked by GitHub Actions** (jobs `python-docker` and `python-integration`). Their result for this commit was not known when this was written: look at the run before relying on them.
- I did not run the Java tests; no Java file changed.

## What I built

| File in `python/` | What |
|---|---|
| `Dockerfile`, `.dockerignore` | two stages; the runtime image runs `camunda30-order-app` as user 10001, as process 1 |
| `compose.yaml` | the application and the payment stub, on the network of Camunda's quickstart |
| `tests/test_order_app_mocks.py` | the application with a mocked client |
| `tests/test_deployed_app.py` | five orders through the deployed application on a real engine, opt-in |

Also two CI jobs, and `INTEGRATION_CAMUNDA_ADDRESS` in `.env.example`.

## The tests, from cheap to costly

| Rung | What it can tell | Needs |
|---|---|---|
| Rules on their own (validation, inventory, payment failures) | the decisions, compared with what the Java classes answered | nothing |
| Mocked client (new) | which workers are asked for, which handler each gets, how they are stopped | nothing |
| Real SDK against the stand-in server (days 15 to 20) | what goes over the wire, and behaviour under signals | loopback |
| Container smoke test (CI, new) | the image builds, runs without root, stops cleanly | Docker |
| Deployed application on an engine (CI, new) | the model, the FEEL conditions, the variables and the BPMN error really fit together | Docker and Camunda |

The mocked client is `create_autospec(CamundaAsyncClient)`: a method or argument the SDK does not have fails the test, where a plain `MagicMock` accepts anything. It has a limit: attributes that are set in `__init__` are invisible to it. The application reads three of those on `JobWorker`, so the workers in these tests are written by hand, and only the day 20 tests would notice the SDK renaming them.

The five engine tests take each way the model can end: paid, customer rejected, out of stock, payment declined, and a refused charge that becomes `PAYMENT_REJECTED` at the boundary event. They use `awaitCompletion`, so the create request returns the variables when the instance ends and nothing has to be polled or searched.

## The image

- **Stop time.** `docker stop` waits 10 s by default, the application drains for up to 15 s. Use `docker stop --time 30`; `compose.yaml` sets `stop_grace_period: 30s`.
- **Process 1.** The exec-form entry point makes the application receive SIGTERM itself. Linux gives process 1 only the signals it has a handler for, and the handlers are installed when the workers start, so a stop in the first moment after start is probably ignored until Docker kills the process (not tested).
- **Storage.** `/data` belongs to user 10001, for `INVENTORY_DB`. Without a volume there, decisions are lost with the container.
- **No health check.** With no cluster the application stays up and logs a polling error about once a second per worker (tried without a container). Docker sees a running container.
- **Not in the image:** settings, secrets, tests, and the process model. Deploying the model is a separate step.

## How to run it

Tests, no cluster:

```bash
cd python
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

On a local cluster (**documented, not executed** where this was written; the `python-integration` job runs these steps). Download and unpack the Docker Compose quickstart (see Sources), then:

```bash
# in the unpacked quickstart directory
docker compose up -d orchestration

# from the repository root, once the cluster answers on http://localhost:8080/v2/topology
docker compose --file python/compose.yaml up -d --build

# deploys the model and runs the five orders
cd python && . .venv/bin/activate
INTEGRATION_CAMUNDA_ADDRESS=http://localhost:8080 pytest -m integration -v
```

To try an order by hand instead, deploy the model and start instances with `tools/camunda_ops.py` as in the [day 20 notes](day20_robust_order_processing.md). Stop with `docker compose --file python/compose.yaml down` (add `-v` to delete the stock database).

## What I learned

- A deployment is more than the image: how long it may take to stop is set outside it.
- "The container is running" says nothing about a worker reaching its cluster.
- `autospec` is worth its one line, and it is not the whole interface.
- `awaitCompletion` turns an end-to-end test into one request per case.

## Questions answered

**Why mock the client when there is already a stand-in server?** The mocked tests need no sockets and fail at the exact decision. The stand-in tests show what the SDK really sends. Neither can tell what the engine does, which is why there is a third kind.

**Why not Camunda Process Test from Python?** It is a Java library; its JSON test cases are run as JUnit tests. The Python tests use pytest against a cluster instead. The Java project keeps using it (day 14).

**Why does the application not deploy its model at start, like the Java one?** Releasing a process and running its workers are separate steps. Several copies of the application can then start without each deploying.

**Why start only `orchestration` from the quickstart?** The order process uses no connector, so the connectors container is not needed.

## Not covered or not verified

- No deployed or production cluster. The CI engine is a single throwaway node with the quickstart's settings: no authentication, H2 storage.
- Authentication was not tried against an engine; the OAuth and basic settings are tested only against the stand-in.
- No restart, redelivery or load test on an engine; no incident test from Python.
- The quickstart archive is downloaded from a moving release; only the engine version is pinned.
- Indirect dependencies and the base image are not pinned by hash, so two builds can differ.
- No image scan, registry push, health endpoint or metrics (days 28 and 29).
- Stock reserved for a declined or rejected payment stays reserved (day 26).

## Sources

- [Install and start with Docker Compose](https://docs.camunda.io/docs/self-managed/quickstart/developer-quickstart/docker-compose/install-start/) (8.10): the download and the start command
- [Configure Docker Compose environments](https://docs.camunda.io/docs/self-managed/quickstart/developer-quickstart/docker-compose/configuration/) (8.10): the lightweight setup, its open API, H2
- [The 8.10 compose file](https://github.com/camunda/camunda-distributions/blob/main/docker-compose/versions/camunda-8.10/docker-compose.yaml) and its `.env`: service and network names, `CAMUNDA_VERSION=8.10.13`
- [Camunda Docker images](https://docs.camunda.io/docs/self-managed/deployment/docker/) (8.10)
- [Create process instance](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-process-instance/) (8.10): `awaitCompletion` and the 504 on timeout
- [Python SDK: deploying resources](https://docs.camunda.io/docs/apis-tools/python-sdk/deploying-resources/) (8.10)
- [JSON test cases](https://docs.camunda.io/docs/apis-tools/testing/json-test-cases/) (8.10): run as JUnit tests
- The source of `camunda-orchestration-sdk` 10.4.6 (`ProcessCreationById`): the fields `await_completion` and `request_timeout`
