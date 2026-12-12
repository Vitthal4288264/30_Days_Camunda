# Day 16: a customer validation job worker in Python

**Plan topic:** Zeebe job workers, job activation, completion, variables.
**Assignment:** implement a customer validation worker.
**Project:** `python/`, growing from day 15.
**Model:** `bpmn/day09_customer_validation.bpmn` (process id `customer-validation`), unchanged. The order process of day 14 uses the same job type, so this worker can serve its validation step too.

**Docs read:** on 2026-12-13 (Asia/Kolkata). The docs.camunda.io pages under Sources are marked version 8.10.

**Build targeted:** `camunda-orchestration-sdk==10.4.6`, unchanged from day 15, and the newest release PyPI listed on the day. Where the docs were silent I read the installed SDK source (`runtime/job_worker.py`); those places are marked "SDK source".

**Verification, plainly:**

- `pytest -q` in `python/`: **143 passed** on Python 3.11, 3.12 and 3.13, with the real SDK 10.4.6. Python 3.10 was not available here; the `python-client` job of GitHub Actions runs it.
- The SDK is real in these tests, the cluster is not. `python/tests/stub_cluster.py` answers the activate, complete and fail endpoints on the loopback interface. It has no engine: no timeouts, no retries, no incidents.
- The validation rules are compared with answers recorded from the real Java class of day 9 (42 customers, run on JDK 21).
- I broke the code on purpose five ways (Unicode `\s` in the email pattern, Python's own notion of blank, no `fetch_variables`, no SIGTERM handler, an invalid customer failing the job) and the tests failed each time.
- **Nothing was run against a Camunda cluster.**

## What I built

| File under `python/` | Role |
|------|------|
| `src/camunda30/customer_validation.py` | the business rules, no SDK imports |
| `src/camunda30/customer_validation_worker.py` | the handler, the worker settings, start and stop, `main` |
| `tests/test_customer_validation.py` | the rules, including the comparison with Java |
| `tests/test_customer_validation_worker.py` | the handler, then the real SDK against the stand-in |
| `tests/stub_cluster.py` | extended with the job endpoints |
| `tests/java_validation_cases.json` | what the Java validator answered |

At the repository root, `tools/java_validation_cases.py` rewrites that JSON file from the Java sources (`--check` only compares). `pyproject.toml` gains the command `camunda30-validate-customer`.

## The job contract

The same as the Java worker's, so a process cannot tell which of the two did the work. If both run at once they share the jobs.

**Job type:** `validate-customer`. **Input variable:** `customer`, an object, and the only variable fetched. **Rules:** `customerId`, `name`, `email` and `country` must be non-blank text; `email` needs one `@` and a dot in the domain; `country` must be a two-letter ISO 3166 code in upper case. The [day 9 notes](../docs/day09_customer_validation_worker.md) have the table.

| Situation | What the handler does | Command the SDK sends |
|-----------|-----------------------|------------------------|
| All rules met | returns a dict | complete: `customerValid` = `true`, `customerValidationErrors` = `[]` |
| A rule broken | returns a dict | complete: `customerValid` = `false`, every error listed |
| `customer` missing or not an object | raises `ValueError` | fail: retries one lower, the exception text as message, back-off 0 |

## Activation

A worker asks for jobs with `POST /v2/jobs/activation`. This is the body the tests see the SDK send:

| Field | Value | Meaning |
|-------|-------|---------|
| `type` | `validate-customer` | which jobs; case-sensitive |
| `worker` | `customer-validation-python` | recorded on the job |
| `timeout` | 30000 | milliseconds the job is reserved for this worker |
| `maxJobsToActivate` | 10, or fewer while jobs are still being handled | free capacity |
| `requestTimeout` | 10000 | how long the cluster may hold an empty request open (long polling) |
| `fetchVariable` | `["customer"]` | without it, every visible variable is sent |
| `tenantIds` | `["<default>"]`, or the configured tenant | added by the SDK |

These are set explicitly in `worker_config()`, so the `CAMUNDA_WORKER_*` environment variables do not change them.

**Long poll against HTTP timeout.** The client's own HTTP timeout must be longer than the long poll, or every poll that finds nothing ends as a timeout error. With `requestTimeout` 0 the gateway uses `camunda.api.long-polling.timeout`, 10 seconds by default. Here the long poll is 10 s and the client of day 15 waits 30 s; a test keeps them apart.

**Tenant.** The SDK fills `tenantIds` from `CAMUNDA_TENANT_IDS`, and copies `CAMUNDA_TENANT_ID` into it when only the singular one is set (SDK source; a test sends `acme`). So a `CAMUNDA_TENANT_IDS` left in the environment would be used for activation instead. The day 15 settings do not check that variable.

## How to run it

Tests, no cluster needed:

```bash
cd python
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
python ../tools/java_validation_cases.py --check   # optional, needs a JDK
```

Against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](../docs/day07_deploy_and_troubleshoot.md), then from the repository root:

```bash
python tools/camunda_ops.py deploy bpmn/day09_customer_validation.bpmn

# terminal 1: the worker (connection settings as on day 15; none are needed for a default local cluster)
cd python && LOGURU_LEVEL=INFO camunda30-validate-customer

# terminal 2, from the repository root: one valid and one invalid customer
python tools/camunda_ops.py start --process-id customer-validation \
  --variables '{"customer": {"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}}'
python tools/camunda_ops.py start --process-id customer-validation \
  --variables '{"customer": {"customerId": "C-1002", "name": "Ola Nordmann", "email": "ola", "country": "NO"}}'
```

Stop the worker with Ctrl-C or SIGTERM. It exits 0 when stopped on request, 1 when the SDK gave the worker up, 2 for wrong settings. When authorization is enabled, activating, completing and failing jobs needs the `UPDATE_PROCESS_INSTANCE` permission on `PROCESS_DEFINITION`.

## What I learned

- **The return value is the completion.** A dict becomes the variables. Anything else that is not a `JobCompletionRequest`, for example a list, completes the job **without any variables** and without a warning (SDK source; pinned by a test). In this model the gateway would then find no `customerValid` and, I expect, take the default flow to **Customer rejected**.
- **An exception becomes a fail command** with `str(exception)` as the error message. That text is what operators see, so it must not contain customer data.
- **Workers exist on the async client only.** An `async def` handler runs on the event loop, a plain `def` handler in a thread pool. A blocking call inside an `async def` handler stalls every job.
- **One poll per second at most.** The poll loop sleeps 1 s after every request (SDK source). With room for 10 jobs, this worker therefore gets about 10 jobs a second however fast the handler is: 50 queued jobs took 4.1 s and 5 requests against the stand-in. The Java client instead asks again once its queue runs low ([day 9 notes](../docs/day09_customer_validation_worker.md)).
- **A wrong password does not stop the worker.** It logs "Error polling" and tries again (tested with a 401), so a running process is not proof of a working one. Run `camunda30-check` first. An answer that lacks a field the SDK requires does stop it, with `MissingRequiredFieldError`.
- **A refused completion is logged, not turned into a failure.** Tested with a 404, which is what a job that timed out and was finished elsewhere gives.
- **Stopping cancels jobs in progress.** The SDK's shutdown cancels in-flight job tasks (SDK source); the cluster hands those jobs out again after their timeout. Delivery is at least once anyway, and validation has no side effects.
- **Java and Python disagree about white space.** A name that is only a no-break space is "blank" for `str.isspace()` but not for Java's `String.isBlank()`, and Python's `\s` matches far more than Java's unless `re.ASCII` is set. Without the comparison with Java I would have shipped both differences.
- **Log level.** The SDK logs through loguru at debug level by default. In my run `LOGURU_LEVEL=INFO` removed the polling lines; `CAMUNDA_SDK_LOG_LEVEL=error` did not, although the logging page offers either.

## Questions answered

**What is job activation?** A worker asks for up to n jobs of one type. Each job handed out is reserved for it until the timeout; after that the cluster may give it to someone else.

**Do I call complete myself?** No. The SDK sends it from the handler's return value. A handler that does call `job.client.complete_job` itself is detected and not completed twice (SDK source).

**Where do completion variables go?** They are merged into the process from the task's scope upwards. A fail command's variables stay local to the task.

**Should invalid business data fail the job?** No. An invalid email is an answer the gateway routes on. A missing customer object is broken input that a person has to repair.

## Not covered or not verified

- Explicit retries and back-off (`JobFailure`) and BPMN errors (`JobError`): day 19.
- Concurrency settings, thread and process strategies: days 17 and 20. Job leases (`with_lease`, new in 8.10) are not used.
- A shutdown that waits for jobs in progress: days 20 and 21.
- Whether a real 8.10 cluster accepts what the SDK sends, and how it behaves when a job times out, was not observed.
- The SDK source retries a completion after 429, 500, 502, 503 and 504, but a fail command sent without a lease only after 429 and 503 by default. Neither was tested.

## Sources

- [Python SDK: job workers](https://docs.camunda.io/docs/apis-tools/python-sdk/job-workers/)
- [Python SDK: logging](https://docs.camunda.io/docs/apis-tools/python-sdk/logging/)
- [Job workers (concepts)](https://docs.camunda.io/docs/components/concepts/job-workers/)
- REST API: [activate jobs](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/activate-jobs/), [complete job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/complete-job/), [fail job](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/fail-job/)
