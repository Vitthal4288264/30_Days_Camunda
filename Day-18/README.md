# Day 18: customer verification API with FastAPI

Snapshot of the day 18 work: the day 17 project copied here, with the update applied. The cumulative copy lives in `python/`. Full notes, including what was and was not verified: [docs/day18_fastapi_verification_api.md](../docs/day18_fastapi_verification_api.md).

## What was built

- `src/camunda30/api.py`: a FastAPI app (`camunda30-api`) that verifies a customer at once (`POST /customers/verify`) or starts the `customer-validation` process (`POST /customers/verifications`).
- `tests/test_api.py`: the API with the real SDK against the stand-in server. 260 tests in the whole project. No cluster needed.

## How to run it

From inside this folder:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
camunda30-api        # http://127.0.0.1:8000/docs
```

Starting a process needs a running cluster with `day09_customer_validation.bpmn` deployed and a `validate-customer` worker (**documented, not executed**).

## What I learned

- Pydantic checks the shape of a request; the business rules stay in one plain function.
- FastAPI's default 422 answer repeats the submitted data, so this app replaces it.
- A timeout while starting a process does not mean it was not started.
