# Day 21: tests and deployment of the Python application

Snapshot of the day 21 work: the day 20 project copied here, with the update applied. The cumulative copy lives in `python/`. Full notes, including what was and was not verified: [docs/day21_python_testing_and_deployment.md](../docs/day21_python_testing_and_deployment.md).

## What was built

- `Dockerfile`, `.dockerignore`: the order application as an image that runs as a non-root user.
- `compose.yaml`: the application and the payment stub, next to the Camunda Docker Compose quickstart.
- `tests/test_order_app_mocks.py`: the application with a mocked Camunda client.
- `tests/test_deployed_app.py`: opt-in tests of the deployed application on a real engine.

## How to run it

From inside this folder:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q                                  # offline; the engine tests are skipped
docker build -t order-app .                # needs Docker
docker run --rm order-app --check-config   # settings only, contacts nothing
```

Running it next to a cluster is in the notes (**documented, not executed** on the author's machine).

## What I learned

- A container has to be given more time to stop than the application takes to drain.
- A mock built from the real class refuses calls the class would refuse, but it cannot see attributes set in `__init__`.
