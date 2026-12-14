# Day 18: a customer verification API with FastAPI

**Plan topic:** FastAPI integration, REST APIs, Pydantic, JSON serialization.
**Assignment:** build a customer verification API.
**Project:** `python/`, growing from day 17.
**Model:** unchanged. The API starts `bpmn/day09_customer_validation.bpmn` (process id `customer-validation`).

**Docs read:** on 2026-12-15 (Asia/Kolkata). The Camunda pages under Sources are marked version 8.10.
**Build targeted:** `camunda-orchestration-sdk==10.4.6` (still the newest on PyPI that day), `fastapi==0.162.5`, `uvicorn==0.54.0`, Pydantic 2 (2.14.4 installed).

**Verification, plainly:**

- `pytest -q` in `python/`: **260 passed** on Python 3.10, 3.11, 3.12 and 3.13, with the real SDK, FastAPI and Pydantic. 80 of them are the API.
- The server was also started for real on 127.0.0.1 and called with `curl`, with no cluster: verifying answered, a bad body was 422, starting a verification was 503.
- Process starts were answered by `tests/stub_cluster.py`, which has no engine and makes the key up.
- I broke the code on purpose and the tests failed: default 422 handler, unknown fields ignored, snake_case sent to the process, 404 passed through, unreachable reported as "maybe started", client never closed, open default host, exception text in the log.
- **Nothing was run against a Camunda cluster.**

## What I built

`python/src/camunda30/api.py`, run with `camunda30-api`:

| Request | What it does | Answer |
|---|---|---|
| `POST /customers/verify` | runs the day 16 rules in the API itself | 200 `{"customerValid": …, "customerValidationErrors": […]}` |
| `POST /customers/verifications` | starts one `customer-validation` instance with the variable `customer` | 202 `{"processInstanceKey": …, "processDefinitionId": …, "processDefinitionVersion": …}` |
| `GET /health` | says the program is up, not that the cluster is | 200 `{"status": "up"}` |

The body of both `POST`s is `{"customerId", "name", "email", "country"}`, all text. The first answers at once and needs no cluster. The second hands the work to the process, so a `validate-customer` worker does it, and the API returns only the key.

`tests/stub_cluster.py` gained `POST /v2/process-instances`, and `tests/test_api.py` holds the new tests.

## Shape is Pydantic's job, rules are the domain's

The request model checks that the four fields exist, are text, have a sane length and that there are no others. Anything else is 422. Whether the values are acceptable is still `validate_customer()`, so the API, the Python worker and the Java validator answer alike. A customer with a bad email is a normal result (200, `customerValid: false`), not an HTTP error.

One difference follows: a **missing** field is 422 here, while a worker completes the job with "email is required".

JSON names are camelCase, as in the process variables; Python names are snake_case. `alias_generator=to_camel` does the translation both ways, and `model_dump(by_alias=True)` produces the variable the worker reads.

## Two things the defaults get wrong for this API

- **The 422 answer repeats what was sent.** FastAPI's default puts the submitted value in `input`, and for a missing field that is the whole customer. The app replaces the handler and returns only `loc`, `msg` and `type`. An unknown field's name does appear in `loc`.
- **Half a surrogate pair.** JSON can spell `"\ud800"`, which cannot be written out again. A Pydantic string with a length limit refuses it; without the limit it is accepted. With the default handler such a body could even end in a 500.

## When the cluster says no

The caller did nothing wrong, so a cluster problem is never a 4xx, and the cluster's response body is not passed on.

| What happened | Status |
|---|---:|
| 404: no active version of the process | 503 |
| 429 or 503 | 503 |
| cannot connect | 503 |
| 504, or the connection failed after sending: the instance **may exist** | 504 |
| any other refusal (400, 401, 403, 409, 500), no token, unreadable answer | 502 |

The REST page says a start without an active version is rejected as not found, but its list of responses has no 404. The SDK raises `UnexpectedStatus` for it, so the code looks at `status_code`, not at the exception class. When authorization is on, the client needs `CREATE_PROCESS_INSTANCE` on `PROCESS_DEFINITION`. With no tenant configured, the SDK (source) sends `<default>`.

## Why 202, and not `awaitCompletion`

The create call can wait for the instance to finish. If no worker completes it in time the answer is 504 while, as the SDK describes it, the instance keeps running, and the caller never learns its key. So the API returns the key and leaves the result to the process.

## Versions

FastAPI 0.168.1 and Uvicorn 0.57.0, the newest on the day, need Python 3.11. This project has supported 3.10 since day 15, so it pins the newest releases that still do. Starlette is not pinned: it resolves to 1.7.0 on 3.10 and 1.10.0 above.

The current FastAPI docs recommend "lifespan dependencies". 0.162.5 does not have them, so the app uses `FastAPI(lifespan=...)`, which the same page still supports. The docs name `httpx` for `TestClient`; Starlette 1.10 deprecates that in favour of `httpx2`, which needs 3.11, hence the conditional dev dependency. On 3.10 the tests show that warning. On every version they show one from FastAPI importing a deprecated OpenTelemetry module.

## How to run it

```bash
cd python
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q                 # no cluster needed
camunda30-api             # http://127.0.0.1:8000, stop with Ctrl-C
```

```bash
curl -s http://127.0.0.1:8000/customers/verify -H 'Content-Type: application/json' \
  -d '{"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}'
```

The `Content-Type` header matters: without it the body is refused with 422. `http://127.0.0.1:8000/docs` shows the generated API description (that page loads its scripts from a public CDN). Connection settings are the day 15 variables in `.env.example`.

With a local cluster (**documented, not executed**):

```bash
# from the repository root, Camunda 8 Run started as in the day 7 notes
python tools/camunda_ops.py deploy bpmn/day09_customer_validation.bpmn
# terminal 1
cd python && camunda30-api
# terminal 2
cd python && LOGURU_LEVEL=INFO camunda30-validate-customer
# terminal 3
curl -s http://127.0.0.1:8000/customers/verifications -H 'Content-Type: application/json' \
  -d '{"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}'
```

## What I learned

- A lifespan is the place for one shared client: opened once, closed at shutdown, and opening it sends nothing.
- A typed request body gives validation and an OpenAPI description from the same class, but the default error answer needs a look before personal data goes through it.
- "Timed out" is not "did not happen". Only a failed connection is safe to repeat without checking.
- After SIGTERM Uvicorn shuts the application down and then ends by that signal (143 in a shell), where the day 16 worker exits with 0.

## Questions answered

**Should the API validate, or the process?** Both exist here on purpose. Answering directly is fast; starting a process leaves a record and lets the next steps be modeled.

**Why `async def` endpoints?** The call to Camunda is awaited on the async client. The rules are a few string checks, so they do not hold up the loop.

**Where does the result of a started verification go?** Into the process variables, to be seen in Operate. The API does not read it back.

## Not covered or not verified

- How a real 8.10 cluster answers the start request, including the 404 case and its permissions, was not observed.
- A repeated `POST` starts a second instance. No idempotency key, and no use of the business ID uniqueness control that 409 belongs to (day 20).
- No authentication or TLS on the API (day 27). It listens on 127.0.0.1; `--host` elsewhere prints a warning.
- No limit on the size of a request body before it is parsed, and no rate limit.
- Docker image and run notes for the Python application: day 21.

## Sources

- [Orchestration Cluster REST API: create process instance](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-process-instance/)
- [Camunda Python SDK](https://docs.camunda.io/docs/apis-tools/python-sdk/)
- [FastAPI: lifespan](https://fastapi.tiangolo.com/advanced/events/), [handling errors](https://fastapi.tiangolo.com/tutorial/handling-errors/), [testing](https://fastapi.tiangolo.com/tutorial/testing/)
- PyPI: [fastapi](https://pypi.org/project/fastapi/), [uvicorn](https://pypi.org/project/uvicorn/)
