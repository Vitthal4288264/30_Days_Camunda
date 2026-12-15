# Day 19: payment failure handling in Python

**Plan topic:** exception handling, retries, BPMN errors, timeouts.
**Assignment:** implement payment failure handling.
**Project:** `python/`, growing from day 18.
**Model:** unchanged. The worker serves `bpmn/day12_payment_failures.bpmn` (process id `order-payment`, job type `process-payment`, `retries="3"`, an error boundary event for `PAYMENT_REJECTED`). It is the Python twin of the day 12 Java worker.

The payment API is still **made up**; `tools/payment_stub.py` stands in for it, and what its status codes mean is this project's choice.

**Docs read:** on 2026-12-16 (Asia/Kolkata). The docs.camunda.io pages under Sources are marked version 8.10.
**Build targeted:** `camunda-orchestration-sdk==10.4.6` (unchanged), `httpx` as the SDK installs it (0.29.0 here). No dependency was added: the payment client uses the HTTP library the SDK already needs.

**Verification, plainly:**

- `pytest -q` in `python/`: **987 passed** on Python 3.10 and 3.13, with the real SDK. The 727 new tests also passed on 3.11 and 3.12. Python 3.10 matters most: it is the oldest the project supports, and `asyncio.TimeoutError` is a different class there.
- The failure policy and the order checks were compared with the **real Java classes**: `tools/java_payment_cases.py` compiled `PaymentFailurePolicy`, `PaymentApiException` and `PaymentRequest` from `java/` with JDK 21.0.13.1 and recorded 88 orders, the reaction to every status from 100 to 599, the back-off values and the 233 codes that `Currency.getInstance` accepts (218 with a number of decimals, 15 pseudo currencies such as `XXX` that the Java code refuses). The Python port answers all of them alike, message for message.
- I broke the code on purpose in 16 ways (a status moved, the back-off in seconds instead of milliseconds, retries not decremented, the exception text sent to the cluster, the overall deadline removed, redirects followed, the response body quoted in an error, an amount written as a float, a currency missing, ...). The tests failed for 15. The 16th, a decline reason passed on with an approval, was not noticed, so I added a test for it.
- The tests start the real worker program as a process, give it a job through a stand-in cluster and a payment stub, and stop it with SIGTERM and SIGINT.
- **Nothing was run against a Camunda cluster.** The stand-in has no engine. It shows what the real SDK *sends* (the failure, error and completion commands). It does not show what a cluster *does* with them: waiting out the back-off, counting retries down, raising the incident, catching the error.
- I did not run the Java tests today; no Java file changed.
- The `python-client` job of GitHub Actions now also runs `Day-19`. Its result for this commit was not known when this was written.

## What I built

| File | What |
|------|------|
| `python/src/camunda30/payment.py` | request, response and settings of the payment API, and an async HTTP client (httpx) |
| `python/src/camunda30/payment_failures.py` | which reaction a failure gets, and the back-off in milliseconds |
| `python/src/camunda30/payment_worker.py` | the `process-payment` worker (`camunda30-process-payment`) |
| `python/tests/test_payment.py`, `test_payment_client.py`, `test_payment_worker.py` | 727 tests |
| `python/tests/payment_api_server.py` | a scripted payment API: slow, silent, dripping, with any status |
| `python/tests/payment_stub.py` | a copy of `tools/payment_stub.py`, so the project stands alone (a root test compares the two) |
| `python/tests/java_payment_cases.json`, `tools/java_payment_cases.py` | what the Java classes answered, and the tool that records it |
| `.env.example`, `pyproject.toml` | `PAYMENT_API_*` settings and the new script |

## Five outcomes of one task

The same table as day 12, with the Python spelling of each command:

| What happened | What the handler does | What the SDK sends | What follows |
|---|---|---|---|
| The API approved or declined | returns a `dict` | complete job | the gateway routes on `paymentStatus` |
| The API refused the charge: `409`, `422` | `raise JobError("PAYMENT_REJECTED", message, {"paymentFailureReason": message})` | throw error | the boundary event interrupts the task: "Order needs review" |
| It may work later: no response, `408`, `429`, `5xx`, an unusable `2xx` | `raise JobFailure(message, retries=left, retry_back_off=ms)` | fail job | the same task again; an incident when `left` is 0 |
| Setup or data is wrong: `400`, `401`, `403`, `404`, a redirect, a broken `order` | `raise JobFailure(message, retries=0)` | fail job with 0 retries | an incident at once |
| Anything the code did not plan for | `raise JobFailure("unexpected <Type> ...", retries=left, retry_back_off=10 000)` | fail job | like the third row, with a flat 10 s |

**The retry timeline** for `retries="3"` in the model, as a test replays it against the payment stub:

```
attempt 1 fails -> 2 retries left -> wait 10 000 ms
attempt 2 fails -> 1 retry left   -> wait 60 000 ms
attempt 3 fails -> 0 retries left -> incident
```

**Three waits** that are easy to confuse, with their Python names:

| Setting | Value | Meaning |
|---|---|---|
| `PAYMENT_API_TIMEOUT_SECONDS` | `10` | how long one HTTP call may take, in total |
| `JOB_TIMEOUT_MS` | `60 000` | how long a job belongs to this worker. A timeout hands the job out again and **uses no retry** |
| `retry_back_off` | 10 000, 60 000 | how long a failed job waits before it can be activated again, in **milliseconds** |

`check_timeouts()` refuses to start the worker when the HTTP timeout is not below the job timeout.

## Design decisions

**Exceptions are the whole interface.** In the Python SDK a handler decides by what it does: returning a dict completes the job, `JobError` throws a BPMN error, `JobFailure` fails the job with the retries and back-off it carries, and any other exception fails it with the retries decremented by one, the exception text as the message and no back-off. So the handler is a small translator from "what the payment API said" to one of those, and the interesting code is `signal_for()`.

**`retries` is passed explicitly.** With `retries=None` the SDK would use the job's retries minus one. That is the number I compute (`retries_left`), but the back-off depends on it too, so the two come from one place and cannot disagree.

**Unplanned exceptions are wrapped.** Left alone, a bug would fail the job with `str(exception)` as the message, and the text of an exception can quote the data that caused it (a card number in a `ValueError`, say). The handler turns it into a `JobFailure` that names only the type. Where it happened (file and line, no values) goes to the log. The wrapper catches `Exception`, not `BaseException`: `asyncio.CancelledError`, which is how a stopping worker cancels running jobs, passes through, and a test checks it. A planned `JobError` or `JobFailure` is re-raised untouched.

**A decline is not an error; an outage is not a BPMN error.** Same reasoning as day 12 and the 8.10 error events page: results go through the gateway, technical trouble through retries and incidents, and only "no result can be produced for this order as it stands" is modeled as an error.

**Retrying is safe only because of the key.** A timed-out call may have charged the customer. Every attempt sends `Idempotency-Key: order-<orderId>`. A test makes the stub record the charge and hold the answer back: the first attempt times out, the second one gets the recorded payment, and the stub holds exactly one charge. A real provider must honour the key for this to hold.

**Two timeouts in the client.** httpx has separate connect, read, write and pool limits, and its docs define the read limit as the longest wait for *a chunk* of data. A server that sends its headers at once and then drips the body a byte at a time never trips it. `asyncio.wait_for` adds a limit on the whole call. A test shows both: plain httpx is still waiting after more than twice its timeout, and the client gives up on time. The Java client has the same problem and the same fix, as its comment says.

**Amounts are decimals, not floats.** The order's amount arrives as a JSON number, so a Python `float`. It is read through its text (`19.99`, not 19.989999999999998...), checked against the currency's number of decimals and written back with exactly those (`100.00`; `100` for yen). `0.1 + 0.2` is refused instead of rounded. Python has no ISO 4217 table, so `CURRENCY_DECIMALS` is a copy of what the JDK knows, and a test compares it with the recorded Java table.

**No redirects.** A `3xx` is an answer the code does not know and a redirect could carry the bearer token elsewhere. A test serves a redirect to a second server and checks that nothing arrives there.

**The token stays out of everything.** It is refused over plain `http` to any host but the loopback address, rejected if it holds characters that cannot go into a header, left out of `repr()` and `describe()`, and never part of an error message. Error messages hold the status line and the field name, not the order, the response body or the exception text.

## How to run it

Tests (no cluster, no payment system, no network beyond the loopback interface):

```bash
cd python
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

Checks at the repository root, and the Java recording (needs a JDK only):

```bash
python tools/validate_bpmn.py
pytest -q
python tools/java_payment_cases.py --check
```

The whole process against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](day07_deploy_and_troubleshoot.md), then:

```bash
# terminal 1, repository root: the stub, with one of the switches below
python tools/payment_stub.py --fail-first 2

# terminal 2: deploy the model with the error boundary event
python tools/camunda_ops.py deploy bpmn/day12_payment_failures.bpmn

# terminal 3: the Python worker
cd python && . .venv/bin/activate
LOGURU_LEVEL=INFO camunda30-process-payment

# terminal 4, repository root
python tools/camunda_ops.py start --process-id order-payment \
  --variables '{"order": {"orderId": "A-2001", "customerId": "C-1001", "amount": 100, "currency": "INR"}}'
```

Do not run the Java application next to it: both work jobs of type `process-payment`, and the stub keeps one memory. The day 11 and day 12 models share the process id `order-payment`; deploy only the day 12 file.

Scenarios to try. Restart the stub between them or use a new `orderId`, because it remembers keys:

| Stub | Order | Expected |
|---|---|---|
| `--fail-first 2` | any valid order | two `503`s, waits of about 10 s and 60 s, then "Order paid" |
| `--fail-first 3` | any valid order | an incident after the third attempt |
| `--delay-first 15` | any valid order | a timeout after 10 s, then "Order paid" with one charge |
| no switch | `A-2001` with amount 100, then again with amount 200 | the second instance ends at "Order needs review" |
| `PAYMENT_API_TOKEN=x` for the stub only | any valid order | `401`, an incident at once |
| no switch | an order without `amount` | an incident at once, no call to the stub |

Clearing an incident works as on day 12 (`camunda_ops.py incidents`, `set-variables`, `resolve --job`).

Settings (`python/.env.example`): `PAYMENT_API_BASE_URL` (default the local stub), `PAYMENT_API_TOKEN`, `PAYMENT_API_TIMEOUT_SECONDS` (default 10). The Java application names these `payment.api.base-url`, `payment.api.token` and `payment.api.timeout` (an ISO duration); the names differ on purpose, since each language follows its own convention.

## What the tests cover

- `test_payment.py`: 88 orders and 501 statuses against the recorded Java answers; the currency table; request body; settings and their error messages; the response parser; the reaction and back-off tables.
- `test_payment_client.py`: what is sent (headers, key, body, base path, token); every kind of failure with its status; no body or token in messages; no redirect; nobody listening; a silent API; the dripping body; the client closing what it opened.
- `test_payment_worker.py`: each outcome of the handler with a fake client; the timeline against the stub (two outages then success, three outages, a timeout, a changed amount, a wrong token, a decline); the real SDK against the stand-in cluster for each command and its body; the settings the worker activates with; `main()` with bad settings; the program started as a process and stopped by a signal.
- `tests/test_day19_python_payment_failures.py` at the root: names, error code, variables and retries agree with the model and the Java worker; the stub copy equals `tools/payment_stub.py`; the doc, `Day-19`, CI, README and `progress.json`.

## What I learned

- In this SDK, error handling is exception handling: four ways out of a handler, and the fifth (any other exception) is the one that needs a guard.
- The back-off unit is milliseconds, and Java's `Duration` hides that. The Python page says so in a comment next to the number; the REST page for failing a job does not give a unit.
- "Timeout" is two different things in this task: the HTTP call and the job. The first ends a call, the second hands the job to someone else and counts as nothing, so the first has to be the shorter.
- A library's timeout can be per phase or per chunk. Always ask what a number is a limit *of*.
- A test that compares a port with the original (here, answers recorded from the real Java classes) finds things a hand-written list does not think of: obsolete currency codes such as `ESP` with 0 decimals, the order in which the checks run, a `\n` after an id.
- A passing suite says little until I have seen it fail. The one surviving mutant was a case I had not thought of.

## Questions answered

**Why `JobFailure(retries=0)` for a broken order, not a plain exception?** A plain exception counts one retry down and tries the same broken variable again, twice more. With 0 retries the incident appears at once and a person can correct the variable.

**Why does the handler compute `retries_left` instead of leaving `retries=None`?** The back-off depends on it. Both values come from one expression.

**Could a failure with a back-off and 0 retries delay the job after someone resolves the incident?** I do not know. The Java worker sends the same. Not observed.

**Why not catch the payment errors in one `except` and fail every job?** Waiting fixes some failures, a decision by the process fixes others, and a person fixes the rest. They are three different commands.

## Not covered or not verified

- Nothing ran on an engine. That the retry count goes down, that the back-off is honoured, that the incident appears, that the boundary event catches `PAYMENT_REJECTED`, and that the error variable reaches the output mapping are taken from the docs.
- `JobError` takes `variables` in the API reference signature (`JobError(error_code, message='', variables=None)`), but the narrative page lists only the code and the message. The real SDK does put them in the request (a test shows it). The error events page says variables sent with the throw command can be mapped by the catching event.
- The REST page for "Throw job error" was not read; I used the SDK's own request model and the error events page.
- The SDK has its own retry settings for the fail and error commands themselves (`job_command_retry_*` in its source). I did not look into them. A failure to send a command is not handled here.
- A `Retry-After` header on `429` or `503` is ignored. There is no jitter and no circuit breaker. The back-off values are constants.
- Unusual API answers that the Java client reads differently were not compared (a numeric `paymentId`, for example, which I refuse and Jackson probably converts).
- The response body is read whole, with no size limit.
- Only one HTTP client is shared by the four jobs a worker holds at once. httpx's default connection limits were not tuned.
- The worker is not yet part of `camunda30-order-workers`; combining them, concurrency, logging and secrets are day 20, the Dockerfile is day 21.

## Sources

- [Python SDK: job workers](https://docs.camunda.io/docs/apis-tools/python-sdk/job-workers/) (8.10): `JobFailure` and `JobError`, the retry default, back-off in milliseconds, unhandled exceptions
- [Python SDK: runtime API reference](https://docs.camunda.io/docs/apis-tools/python-sdk/api-reference/runtime/) (8.10, seen as a search excerpt): the two exception signatures
- [Job workers](https://docs.camunda.io/docs/components/concepts/job-workers/) (8.10): failing jobs, retries, back-off, incidents, timeouts and idempotency
- [Error events](https://docs.camunda.io/docs/components/modeler/bpmn/error-events/) (8.10): error codes, catching, unhandled errors, variables, business versus technical
- [Orchestration Cluster REST API: fail job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/fail-job/) (8.10): `retries`, `retryBackOff` (no unit given)
- [Zeebe API RPCs: FailJob](https://docs.camunda.io/docs/apis-tools/zeebe-api/gateway-service/) (8.10, seen as a search excerpt): the back-off timeout "in ms"
- [httpx: timeouts](https://www.python-httpx.org/advanced/timeouts/): the four kinds of timeout, and what "read" means
- [Python: coroutines and tasks, timeouts](https://docs.python.org/3/library/asyncio-task.html#timeouts) (seen as a search excerpt): `wait_for` cancels the awaited task on a timeout; since 3.11 it raises the builtin `TimeoutError`
