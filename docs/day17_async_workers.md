# Day 17: asynchronous job workers in Python

**Plan topic:** asyncio, async/await, the event loop, concurrent processing.
**Assignment:** build asynchronous workers.
**Project:** `python/`, growing from day 16.
**Models:** unchanged. `bpmn/day14_order_fulfillment.bpmn` uses both job types; `bpmn/day13_order_processing.bpmn` only `reserve-inventory`.

**Docs read:** on 2026-12-14 (Asia/Kolkata). The Camunda pages under Sources are marked version 8.10.
**Build targeted:** `camunda-orchestration-sdk==10.4.6`, unchanged, and still the newest release PyPI listed on the day. Where the docs were silent I read the installed SDK source (`runtime/job_worker.py`, `run_workers` in `client.py`).

**Verification, plainly:**

- `pytest -q` in `python/`: **180 passed** on Python 3.11, 3.12 and 3.13 with the real SDK. Python 3.10 was not available here; the `python-client` job of GitHub Actions runs it.
- The SDK is real in these tests, the cluster is not: `tests/stub_cluster.py` answers the job endpoints on the loopback interface and has no engine.
- The inventory is compared with answers recorded from the real Java classes of day 13 (40 orders, one after another into one inventory, JDK 21).
- I broke the code on purpose and the tests failed each time: no lock, stock taken before the save, sku checked before quantity, `true` accepted as a quantity, retries left on broken input, no `fetch_variables`.
- **Nothing was run against a Camunda cluster.**

## What I built

| File under `python/` | Role |
|------|------|
| `src/camunda30/inventory.py` | the Python twin of the Java inventory: all lines or none, one decision per order id, safe for concurrent jobs |
| `src/camunda30/order_workers.py` | the `reserve-inventory` handler, and one program that runs it next to `validate-customer` (command `camunda30-order-workers`) |
| `tests/test_inventory.py` | the rules, the comparison with Java, races |
| `tests/test_order_workers.py` | both workers against the stand-in, and how the SDK runs handlers |

At the repository root, `tools/java_inventory_cases.py` records the Java answers (`--check` only compares).

The job contract is the Java one. Input: `order` = `{"orderId", "items": [{"sku", "quantity"}]}`. Output: `reservationStatus` (`RESERVED` or `OUT_OF_STOCK`), `reservationId`, `reservationReason`. A broken order, or an order id that comes back with other quantities, fails the job with `retries=0` (`JobFailure`), which raises an incident. Timeout 30 s and 16 jobs at once, as in `application.yaml`. The stock starts from `INVENTORY_SEED`.

## How one event loop runs several workers

Each `create_job_worker` call starts its own polling task with its own job limit, and `run_workers()` waits for all of them. Every activated job becomes another task on the same loop. Only one task runs at any moment; another gets its turn when the running one reaches an `await`.

So jobs overlap while they wait and at no other time. Ten jobs with a handler that takes 0.2 s, ten slots, one run against the stand-in on Python 3.13:

| Handler | How it waits | Time |
|---|---|---:|
| `async def` | `await asyncio.sleep(0.2)` | 0.24 s |
| `async def` | `time.sleep(0.2)`, blocks the loop | 2.03 s |
| `def` (thread pool) | `time.sleep(0.2)` | 0.22 s |

A blocking call in an `async def` handler does not only slow its own worker: nothing else on the loop moves, including the other worker's polling. The ways out are an async library, `await asyncio.to_thread(...)`, or a plain `def` handler (the job workers page recommends `"thread"` for blocking I/O and CPU work, `"process"` for heavy CPU work).

## Shared state needs a lock across `await`

`reserve` checks the stock, waits for the "database" (`save`, which does nothing by default), then takes the stock. Other jobs run during that wait, so two orders could both pass the check for the last unit. A test removes the lock and shows exactly that: two reservations, stock -1. With `asyncio.Lock` around check, save and take, 200 orders for 20 units give 20 reservations, and one order delivered 64 times takes the stock once.

The price: reservations happen one at a time. With a 5 ms database that is at most 200 a second. A real store would use a transaction with a unique key on the order id, which also protects against a second worker process. This lock does not.

If `save` raises or the job is cancelled, nothing has been taken yet, so the job can run again. A stopping worker cancels its jobs in progress (day 16), which makes this an ordinary case.

## How to run it

```bash
cd python
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q                                          # no cluster needed
python ../tools/java_inventory_cases.py --check    # optional, needs a JDK
```

Against a local cluster (**documented, not executed**), with Camunda 8 Run started as in the day 7 notes:

```bash
# from the repository root
python tools/camunda_ops.py deploy bpmn/day13_order_processing.bpmn
# terminal 1
cd python && LOGURU_LEVEL=INFO camunda30-order-workers
# terminal 2, from the repository root
python tools/camunda_ops.py start --process-id order-processing \
  --variables '{"order": {"orderId": "B-1001", "items": [{"sku": "BOLT-10", "quantity": 4}]}}'
```

`day14_order_fulfillment.bpmn` (process id `order-fulfillment`, variables `customer` and `order`) goes through both workers and then waits at **Charge payment** until something works `process-payment` jobs.

**Do not run this next to the Java application.** Both take `reserve-inventory` jobs, and each has its own stock and its own memory of order ids.

## What I learned

- `async def` does not make code concurrent; the `await`s inside it do.
- Code between two `await`s cannot be interrupted by another task. Across an `await`, anything checked earlier may be stale.
- `max_concurrent_jobs` is per worker, and the SDK sleeps 1 s between activation requests (source): 64 instant jobs took 4.0 s with 16 slots, about 16 a second.
- When one worker gives up (here: a job missing a required field), `run_workers()` closes all of them and raises, so the program exits instead of running half.
- Python's `bool` is an `int`. Without an explicit check `"quantity": true` reserves one unit, where Java refuses it.

## Questions answered

**Does asyncio use several CPU cores?** No. One loop, one thread. It helps with waiting, not with computing.

**Do I need a lock if there is only one thread?** Yes, when an `await` sits between reading shared state and changing it.

**Why is the inventory's lock an `asyncio.Lock`?** It suspends the waiting task and lets the loop go on. It is not thread safe, so this inventory must not be called from a `def` handler.

**What about an overloaded cluster?** The SDK's backpressure page says it lowers its own concurrency on 429, 503 or `RESOURCE_EXHAUSTED`, and never throttles completing or failing jobs. Not tested here.

## Not covered or not verified

- Payment, explicit retries with back-off and BPMN errors: day 19.
- Waiting for jobs in progress at shutdown, and a persistent inventory: days 20 and 21. Stock and decisions are lost when the program stops.
- How a real 8.10 cluster accepts the completions, or behaves on timeouts and redelivery, was not observed.
- The timings are from one machine and a stand-in server. They show the pattern, not a capacity figure.

## Sources

- [Python SDK: job workers](https://docs.camunda.io/docs/apis-tools/python-sdk/job-workers/)
- [Python SDK: backpressure](https://docs.camunda.io/docs/apis-tools/python-sdk/backpressure/)
- [Python: developing with asyncio](https://docs.python.org/3/library/asyncio-dev.html)
