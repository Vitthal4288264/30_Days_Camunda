# Day 19: payment failure handling in Python

Snapshot of the day 19 work: the day 18 project copied here, with the update applied. The cumulative copy lives in `python/`. Full notes, including what was and was not verified: [docs/day19_python_payment_failures.md](../docs/day19_python_payment_failures.md).

## What was built

- `src/camunda30/payment.py`: request, response and settings of the (made-up) payment API, and an async HTTP client with a limit on the whole call.
- `src/camunda30/payment_failures.py`: which reaction a failure gets (retry later, reject, needs an operator) and the back-off in milliseconds. Checked against what the real Java class answers for every status.
- `src/camunda30/payment_worker.py`: the `process-payment` worker (`camunda30-process-payment`). It completes the job, throws the BPMN error `PAYMENT_REJECTED` with `JobError`, or fails the job with `JobFailure` (one retry fewer and a back-off, or no retries left for an incident at once).
- `day12_payment_failures.bpmn`: the model it serves (the error boundary event is in it).
- 727 new tests, 987 in the whole project. No cluster and no payment system needed.

## How to run it

From inside this folder:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
camunda30-process-payment     # needs a cluster, the model deployed and the stub: see the notes
```

Running the whole process needs a Camunda cluster (**documented, not executed**).

## What I learned

- In the Python SDK the handler decides by what it does: return a dict, raise `JobError`, raise `JobFailure`. Any other exception is a failure with one retry fewer, no back-off and its text as the message, so unplanned ones are wrapped.
- The back-off is in milliseconds, and the job timeout is not a failure: the HTTP call has to end first.
- httpx's timeout is per chunk of data, so a slow-drip answer needs a limit on the whole call too.
