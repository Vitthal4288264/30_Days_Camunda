# Day 17: asynchronous workers in Python

Snapshot of the day 17 work: the day 16 project copied here, with the update applied. The cumulative copy lives in `python/`. Full notes, including what was and was not verified: [docs/day17_async_workers.md](../docs/day17_async_workers.md).

## What was built

- `src/camunda30/inventory.py`: the inventory rules of the Java worker, safe for many jobs at once (`asyncio.Lock`).
- `src/camunda30/order_workers.py`: the `reserve-inventory` handler, and one program running it next to `validate-customer` on one event loop (`camunda30-order-workers`).
- `tests/`: 180 tests, with the real SDK against a stand-in HTTP server. No cluster needed.
- `day14_order_fulfillment.bpmn` uses both job types (its payment step needs another worker); `day09_customer_validation.bpmn` only validation.

## How to run it

From inside this folder:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

Against a running cluster (**documented, not executed**): deploy a model (from the repository root, `python tools/camunda_ops.py deploy Day-17/day14_order_fulfillment.bpmn`), then `LOGURU_LEVEL=INFO camunda30-order-workers`.

## What I learned

- Jobs overlap only where a handler awaits. One blocking call in an `async def` handler stops every job and both pollers.
- A check and a change on two sides of an `await` need a lock.
- Each worker has its own limit of jobs held at once; if one worker gives up, all are closed.
