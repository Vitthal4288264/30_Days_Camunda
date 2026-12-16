# Day 20: robust order processing

Snapshot of the day 20 work: the day 19 project copied here, with the update applied. The cumulative copy lives in `python/`. Full notes, including what was and was not verified: [docs/day20_robust_order_processing.md](../docs/day20_robust_order_processing.md).

## What was built

- `src/camunda30/order_app.py`: `camunda30-order-app` runs all three order workers, and on SIGTERM lets the running jobs finish.
- `src/camunda30/app_settings.py`, `secret_files.py`: worker limits and the rest from the environment, secrets from files.
- `src/camunda30/logs.py`: one line per event, text or JSON, with the job's keys and none of its data.
- `src/camunda30/inventory_store.py`: the inventory in a SQLite file, one decision per order id, kept across restarts.
- `day14_order_fulfillment.bpmn`: the model the application serves.

## How to run it

From inside this folder:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
camunda30-order-app --check-config    # settings only, contacts nothing
```

Running the order process needs a Camunda cluster and the payment stub (**documented, not executed**): see the notes.

## What I learned

- The SDK's stop cancels running jobs. A drain has to be written around it.
- Idempotency kept in memory ends with the process: the order id and the stock change belong in one transaction.
