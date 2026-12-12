# Day 16: a customer validation job worker in Python

Snapshot of the day 16 work. The Python project grows from day 15, so this folder is a copy of the day 15 project with the worker added; the cumulative copy lives in `python/`, the notes also in `docs/`. The model is the day 9 one, unchanged, copied here because the worker is run against it.

## What was built

- `src/camunda30/customer_validation.py`: the validation rules of the Java worker, message for message, without any SDK import.
- `src/camunda30/customer_validation_worker.py`: a worker for the job type `validate-customer` (command `camunda30-validate-customer`). It completes jobs with `customerValid` and `customerValidationErrors`, fails a job that has no `customer` object, and stops on Ctrl-C or SIGTERM.
- `tests/`: 143 tests. The real SDK activates, completes and fails jobs against a stand-in HTTP server on the loopback interface; the rules are compared with answers recorded from the Java class.
- `day09_customer_validation.bpmn`: the process that creates the jobs.
- `day16_python_job_worker.md`: activation and completion in detail, what is verified and what is not, sources.

## How to run it

From inside this folder:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q                                   # no cluster needed
```

Against a running cluster (**documented, not executed**): deploy `day09_customer_validation.bpmn` (from the repository root, `python tools/camunda_ops.py deploy Day-16/day09_customer_validation.bpmn`), then

```bash
camunda30-check                             # settings and login are right?
LOGURU_LEVEL=INFO camunda30-validate-customer
```

## What I learned

- A handler's returned dict becomes the completion variables. A return value of another type completes the job with no variables, silently.
- An exception becomes a fail command with one retry fewer and the exception text as the message.
- The SDK sleeps one second between activation requests, so ten job slots mean about ten jobs a second.
- A wrong password does not stop the worker; it keeps polling and logging errors.
- Python and Java disagree about what white space is; the comparison with the Java answers caught both cases.

## Not verified

Nothing was run against a Camunda cluster; the stand-in server is not Camunda. The tests passed on Python 3.11, 3.12 and 3.13; Python 3.10 is checked only by the `python-client` job of GitHub Actions.
