# Day 20: robust order processing

**Plan topic:** worker concurrency, idempotency, logging, configuration and secrets.
**Assignment:** implement robust order processing.
**Project:** `python/`, growing from day 19.
**Model:** unchanged. The new application serves all three service tasks of `bpmn/day14_order_fulfillment.bpmn` (process id `order-fulfillment`, job types `validate-customer`, `reserve-inventory`, `process-payment`), with the handlers of days 16, 17 and 19.

**Docs read:** on 2026-12-17 (Asia/Kolkata). The docs.camunda.io pages under Sources are marked version 8.10.
**Build targeted:** `camunda-orchestration-sdk==10.4.6` (unchanged; still the newest on PyPI that day). `loguru` was already installed as a dependency of the SDK; it is now listed, because the application imports it.

**Verification, plainly:**

- `pytest -q` in `python/`: **1091 passed** on Python 3.10, 3.12 and 3.13, with the real SDK.
- I broke the new code on purpose in 27 ways. 24 were noticed at once. Three were not: polling that went on during shutdown (the test waited less than the SDK's one second between polls), a second signal that did nothing (only the event was tested, not the signal), and a log setting that turned out to have no effect (my comment credited it with protection that comes from elsewhere). I fixed the two tests and the comment.
- The tests start the application as a process, give it one job of each type, send SIGTERM or SIGINT while the payment stub is holding back its answer, check that all three results arrive, start a second process on the same database and check that the same order gets the same reservation.
- **Nothing was run against a Camunda cluster.** The stand-in has no engine. It shows what the SDK *sends*. It does not show what a cluster does when a job times out or is handed out again.
- I did not run the Java tests; no Java file changed.
- The `python-client` job of GitHub Actions now also runs `Day-20`. Its result for this commit was not known when this was written.

## What I built

| File in `python/src/camunda30/` | What |
|---|---|
| `order_app.py` | `camunda30-order-app`: three workers in one program, and a shutdown that lets running jobs finish |
| `app_settings.py` | worker limits, drain time, log settings and inventory settings, all from the environment |
| `secret_files.py` | `NAME_FILE=/path` for the password, the client secret and the payment token |
| `logs.py` | one line per event as text or JSON, each job's lines carrying its keys |
| `inventory_store.py` | the inventory in a SQLite file, so a decision survives a restart |

The single workers of days 16, 17 and 19 are unchanged and still run on their own.

## Concurrency

Each job type has its own poll loop and its own limit, and all jobs are tasks on one event loop.

| Job type | Jobs held at once | Job timeout | What one job waits for |
|---|---:|---:|---|
| `validate-customer` | 10 | 30 s | nothing |
| `reserve-inventory` | 16 | 30 s | nothing, or with a database a short transaction in a thread |
| `process-payment` | 4 | 60 s | the payment API, up to 10 s |

The numbers are the ones of the Java `application.yaml`. The limits do not add up to one pool: a slow payment API fills its own four places and leaves the other two types alone, unlike the Java application, whose workers share four threads.

The application refuses to start when the payment HTTP timeout is not shorter than the payment job timeout, whichever of the two was changed.

## Idempotency

The 8.10 docs say job delivery is at least once: a job that times out is handed out again, so a worker must be able to run it twice. Per step:

| Step | Why a repeat does no harm |
|---|---|
| Validate customer | it only computes |
| Reserve inventory | the order id is the primary key of the decision, written in the same transaction that takes the stock |
| Charge payment | `Idempotency-Key: order-<orderId>`, as long as the payment provider honours it |

Day 17's inventory gave the same answer to a repeat only while its process lived. `INVENTORY_DB=stock.db` now keeps stock and decisions in a file:

- `BEGIN IMMEDIATE` takes the write lock **before** the stock is read, so two processes on the same file cannot both see the last item. A test runs two processes against one file.
- `INVENTORY_SEED` fills a **new** database only. A restart does not refill the shelves.
- A database that is locked or broken fails the job with one retry fewer and a 5 s back-off, without the exception's text.
- SQLite is for processes on one machine with a local file. Several machines need a database server.

## Shutdown

`run_workers()` of the SDK cancels running jobs as soon as it is stopped (read in the 10.4.6 source; the docs page does not say). So the application waits for its workers itself:

```
SIGTERM -> stop polling -> wait up to ORDER_APP_DRAIN_SECONDS for running jobs and their results -> cancel the rest -> exit 0
```

A second signal skips the waiting. A cancelled job is not failed: the cluster hands it out again when its timeout ends, and the table above says why that is safe. To do this the code uses `polling_task`, `running` and `active_jobs` of the SDK's `JobWorker`, which the docs do not describe. The version is pinned and tests use the real SDK, so a change shows up.

Whatever stops the process has to wait longer than the drain time before it kills it (the SDK allows cancelled jobs a few more seconds). That setting belongs to day 21.

## Configuration and secrets

Everything is an environment variable with a default; [`python/.env.example`](../python/.env.example) lists them all. All problems are reported together, before anything connects, and no message repeats a secret.

| New variable | Default |
|---|---|
| `ORDER_APP_<JOB_TYPE>_MAX_JOBS`, `ORDER_APP_<JOB_TYPE>_TIMEOUT_SECONDS` (for example `ORDER_APP_PROCESS_PAYMENT_MAX_JOBS`) | the table above |
| `ORDER_APP_DRAIN_SECONDS` | `15` |
| `ORDER_APP_LOG_LEVEL`, `ORDER_APP_LOG_FORMAT` | `INFO`, `text` |
| `INVENTORY_DB` | empty: in memory |
| `CAMUNDA_BASIC_AUTH_PASSWORD_FILE`, `CAMUNDA_CLIENT_SECRET_FILE`, `PAYMENT_API_TOKEN_FILE` | empty |

The `_FILE` form is this project's own convention, not an SDK feature: the application reads the file and passes the value to the SDK explicitly. It applies to `camunda30-order-app` only. The errors leave the path out, in case someone pastes the secret itself into the `_FILE` variable.

## Logging

The SDK logs through loguru, so replacing loguru's output covers the SDK's lines and mine. One line from a job:

```json
{"time": "2026-12-16T22:14:21.205Z", "level": "INFO", "message": "job done", "job_type": "process-payment", "job_key": "3", "process_instance_key": "1003", "outcome": "done", "duration_ms": 4}
```

(Illustrative values.) `outcome` is `done`, `failed`, `bpmn_error`, `cancelled` or `exception`. "done" means the handler returned; the SDK sends the completion after that and logs if it cannot.

- No variables are logged, and no traceback. A handler's unplanned exception appears as its type, with file and line. The SDK's own lines (a failed poll, a failed job) do carry the error's message.
- A message stays on one line, so text from outside cannot fake a second entry.
- `ORDER_APP_LOG_LEVEL` decides what is printed; `LOGURU_LEVEL` has no effect here. `CAMUNDA_SDK_LOG_LEVEL=trace` still makes the SDK log the start of error response bodies (read in its source), so leave it unset in production.

## How to run it

Tests (no cluster, no payment system, loopback only):

```bash
cd python
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
camunda30-order-app --check-config    # prints the settings without secrets, contacts nothing
```

Against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](day07_deploy_and_troubleshoot.md), then:

```bash
# terminal 1, repository root
python tools/payment_stub.py --delay-first 5

# terminal 2
python tools/camunda_ops.py deploy bpmn/day14_order_fulfillment.bpmn

# terminal 3
cd python && . .venv/bin/activate
INVENTORY_DB=stock.db ORDER_APP_LOG_FORMAT=json camunda30-order-app

# terminal 4, repository root
python tools/camunda_ops.py start --process-id order-fulfillment --variables '{
  "customer": {"customerId": "C-1001", "name": "Asha Rao", "email": "asha@example.com", "country": "IN"},
  "order": {"orderId": "A-3001", "customerId": "C-1001", "amount": 100, "currency": "INR",
            "items": [{"sku": "BOLT-10", "quantity": 2}]}}'
```

Press Ctrl-C in terminal 3 while the stub is holding back its answer: the log should show the drain, then the finished payment. Do not run the Java application or the single Python workers next to it: they take the same job types.

## What I learned

- Stopping is part of processing. The SDK's stop cancels jobs, and nothing says so until the source is read.
- "Stop taking work" and "stop working" are two steps, with a time limit between them.
- Idempotency that lives in memory ends with the process. The key and the effect belong in one transaction.
- Secrets leak through side doors: a traceback with variable values, an error that quotes a path, a trace level that prints bodies.
- A passing test can be blind: mine waited 0.3 s for a poll that happens once a second.

## Questions answered

**Why one program instead of three?** One thing to deploy and stop. The limits stay per job type, and the single workers remain for running a type on its own, for example to scale payments separately.

**Why not fail the cancelled jobs so they come back at once?** A handler cancelled mid-call does not know what happened. Leaving the job to time out is the case the handlers are already built for.

**Why SQLite and not PostgreSQL?** It is in the standard library and shows the two things that matter: a transaction and a unique key. PostgreSQL is in the final project's table and is not here yet.

**Why no job leases?** Camunda 8.10 has opt-in leases that reject the answer of a superseded activation. The handlers give the same answer on a repeat, so I left it for later.

## Not covered or not verified

- Nothing ran on an engine. Redelivery after a timeout, and what a cluster does with a completion sent during a drain, are taken from the docs.
- An activation answer that arrives at the very moment polling is cancelled is lost; those jobs come back after their timeout.
- A second Ctrl-C on Windows was not tried. There the signal handlers are not available and Ctrl-C ends the program without draining.
- Stock reserved for an order whose payment is declined or rejected stays reserved (day 26, compensation).
- The database has no migrations, and nothing removes old reservations.
- No health endpoint, no metrics, no Dockerfile: days 21 and 28.
- Job leases (`WorkerConfig.with_lease`) are not used or tested.

## Sources

- [Python SDK: job workers](https://docs.camunda.io/docs/apis-tools/python-sdk/job-workers/) (8.10): worker settings, execution strategies, the job logger
- [Python SDK: logging](https://docs.camunda.io/docs/apis-tools/python-sdk/logging/) (8.10): loguru by default, the log level variables
- [Job workers](https://docs.camunda.io/docs/components/concepts/job-workers/) (8.10): timeouts, at-least-once delivery, idempotency, job leasing
- The source of `camunda-orchestration-sdk` 10.4.6 (`runtime/job_worker.py`, `client.py`, `runtime/auth.py`): what stopping does, and what is logged at debug and trace
- [Python: sqlite3, transaction control](https://docs.python.org/3/library/sqlite3.html#transaction-control) (not reread today; the tests check the behaviour)
