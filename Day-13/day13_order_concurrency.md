# Day 13: a concurrent order worker

**Plan topic:** job worker concurrency, backpressure, idempotency, thread management.
**Assignment:** build a concurrent order processing worker.
**Project:** `java/` (Maven, Java 21), growing from days 8 to 12.
**Model:** `bpmn/day13_order_processing.bpmn` (process id `order-processing`, one service task `reserve-inventory`).

The inventory is **made up**: `InMemoryInventory` keeps the stock in the memory of one process. It stands in for the PostgreSQL database of the final project, so the rules about threads and duplicates can be written down and tested first.

**Docs read:** on 2026-12-10 (Asia/Kolkata). Every docs.camunda.io page under Sources showed "Version: 8.10". No source code of the starter was read today, and no dependency changed: `camunda-spring-boot-starter` and `camunda-client-java` **8.10.13**, Spring Boot 4.1.3.

**Verification, plainly:**

- **`mvn test` did not run where this was written.** Maven Central is refused by this session's network policy (the proxy answers `403`), as on days 8 to 12.
- What did run locally:
  - 55 Java tests (`OrderRequestTest`, `ReservationTest`, `InMemoryInventoryTest`, `WorkerCapacityTest`, `OrderJobsTest`, `OrderJobsConcurrencyTest`), with JDK 21.0.13 and Ubuntu's JUnit 5.10.1 and SLF4J 1.7.32, older than the versions in the pom. `OrderJobs` and its tests also needed hand-written stand-ins for the starter's annotations, `CamundaError`, `JobError` and `@Component`. They follow how the earlier tests use those classes; they are not the real classes.
  - The concurrency tests run real threads. They passed 15 runs in a row. With the lock taken out of `reserve` in a scratch copy, 2 of the 19 tests in `InMemoryInventoryTest` and `OrderJobsConcurrencyTest` failed, so they do notice a race.
  - `python3 tools/validate_bpmn.py` and `pytest -q`.
- **Not run locally:** `InventoryWiringTest`, and the new Spring classes `InventoryConfiguration` and `CapacityConfiguration`, which need Spring. Those two classes were compiled, with `-Xlint:all` and no warning, against hand-written stand-ins for the Spring and starter annotations. That checks types and syntax only. Nothing here was compiled against the real libraries.
- **The Spring Boot application was never started**, and nothing was run against a Camunda cluster. So no thread count, queue, redelivery or log line described below has been observed on an engine.
- The real check is the `java` job in GitHub Actions for this commit; its result was not known when this was written. For the record, the whole `checks` workflow passed for the day 12 commit (`6c93101`).
- No preview picture of the model was rendered. Open the file in Camunda Modeler to see it.

## What I built

| File | Change |
|------|------|
| `java/src/main/java/.../order/` | new: `OrderRequest`, `Reservation`, `InventoryService`, `InMemoryInventory`, `ConflictingOrderException`. No Spring and no Camunda types |
| `java/src/main/java/.../worker/WorkerCapacity.java` | new: the sizing rule of the docs as arithmetic, with a report of what is wrong |
| `java/src/main/java/.../spring/OrderJobs.java` | new: the `reserve-inventory` worker method |
| `java/src/main/java/.../spring/InventoryConfiguration.java` | new: builds the inventory from `inventory.seed` |
| `java/src/main/java/.../spring/CapacityConfiguration.java` | new: checks the payment worker's settings at startup and logs the result |
| `java/src/main/resources/application.yaml` | `execution-threads: 4`, the `reserve-inventory` worker, `inventory.seed`; new comments on the payment worker |
| `bpmn/day13_order_processing.bpmn` | reserve inventory, then a gateway on `reservationStatus` |
| `java/src/test/`, `tests/test_day13_order_processing.py` | tests for all of the above |

## Four topics, one worker

**Concurrency.** The Java client runs job handlers on a pool of threads, and the pool has **one** thread unless told otherwise (`camunda.client.execution-threads`). A handler that blocks on I/O then limits the worker to `1 / handler duration` jobs a second. More threads raise that limit to `threads / handler duration`. The docs list three ways to get parallel jobs in Java: a pool of platform threads, virtual threads (Java 21 and later, their recommendation for blocking I/O) and non-blocking code.

**Backpressure** has layers, and only the first is the worker's own business:

| Layer | What it does |
|---|---|
| Zeebe queues jobs | creating jobs never waits for a worker. A burst piles up in the engine, and the worker takes jobs at its own pace |
| `max-jobs-active` | how many jobs this worker holds at once. After handling a job the worker checks whether the unhandled jobs fell below 30 % (rounded up) of it, and polls for more when they did |
| Streaming (off by default) | with `stream-enabled`, jobs are pushed. The worker never takes more than `max-jobs-active`: the stream blocks and the gateway stops sending |
| The broker | when it receives more requests than it can process in good time, it rejects some (`RESOURCE_EXHAUSTED`). A failed poll makes the client wait, by default with an exponential back-off, which gives the cluster room. The backpressure page says `CompleteJob` and `FailJob` are always accepted |

To see whether a worker is overloaded, the docs suggest subtracting the rate of handled jobs from the rate of activated jobs (two client metrics). A result that stays near `max-jobs-active` means the worker needs to be scaled.

**Idempotency.** Zeebe delivers jobs **at least once**. A job whose worker is too slow, crashes or loses its connection is handed to another worker, and no retry is used up. Two workers can then hold the same job at the same time; one completion is accepted and the other is rejected. So the handler must leave the application in the same state whether it runs once or three times. The docs name three strategies: operations that only set state, a business identifier, and an id you generate and pass along. Here the business identifier is the **order id**, as the idempotency key of the charge was on day 11.

**Thread management.** The thread count is a setting of the client, not of a worker. As I read it, one client has one pool, so all workers of this application share the four threads. That is an inference from where the setting lives, not something I saw.

## The rule for sizing a worker

The "Writing good workers" page gives two statements for the Java client:

```text
throughput           = execution threads / handler duration
max-jobs-active      < execution threads x (job timeout / handler duration)
```

`max-jobs-active` is the length of the queue behind the threads. It does not make anything faster. Past the bound, jobs wait in the queue longer than their timeout and are handed out again before they ever started, which is the duplicate delivery from above, caused by configuration. The page says to use the **worst-case** duration. Its own example: 30 threads, a 1,800 ms timeout and 300 ms handlers give a bound of 180, and a test reproduces it.

Applied to this application:

| Worker | threads | `max-jobs-active` | job timeout | worst-case handler | bound | verdict |
|---|---:|---:|---|---|---:|---|
| `process-payment` | 4 | 4 | `PT60S` | 10 s (`payment.api.timeout`) | below 24 | fine, jobs per second at most 0.4 |
| `process-payment` on day 12 | 1 | 4 | `PT60S` | 10 s | below 6 | fine |
| the starter's own defaults | 1 | 32 | `PT5M` | 10 s | below 30 | **too many**: 32 is not below 30 |
| `reserve-inventory` | 4 | 16 | `PT30S` | memory only | above 16 while a handler takes under 7 s | fine |

The third row is why `CapacityConfiguration` exists. A worker that keeps the defaults and calls a slow API breaks the rule without anyone choosing it. The bean computes the numbers from the configured properties at startup, logs them, and logs a warning when the rule is broken. It changes nothing and never stops the application.

## Design decisions

**The inventory knows nothing about Camunda.** Threads, duplicates and stock are the same problems in any worker, and a class with no framework types can be raced with 64 real threads in a unit test. The worker method only translates.

**One lock around "check every line, then take them".** An order is reserved whole or not at all. Two orders cannot both see the last unit, and a short order leaves the stock alone. A single lock also keeps the decision per order id in the same step, so the same order arriving on two threads takes the stock once. Finer locking would need an ordering rule to avoid deadlocks between orders with several skus, and nothing here is slow enough to need it.

**The order id is the idempotency key, not the job key.** A job that is handed out again keeps its job key, but a second process instance for the same order gets new jobs. The order id is the only thing both share.

**Both outcomes are remembered.** An order that was out of stock gets the same answer when it comes back, even if stock changed. The first answer may never have reached the engine, and a stable answer is easier to reason about than one that depends on the moment.

**A reused order id with other quantities is refused.** `ConflictingOrderException` becomes a job failure with 0 retries, an incident at once, the way a bad token did on day 12. The same call twice has one right answer; a different call under the same id has none.

**"Not enough stock" is a result.** The gateway routes on `reservationStatus`, with the out-of-stock path as the default flow, like the declined payment on day 11. The job fails only for data that is wrong or for something nobody planned.

**Plain threads, on purpose.** The docs would rather have virtual threads or asynchronous code. I looked for the virtual-thread route and found no setting for it on the starter pages I read (configuration and properties reference). The Java client page shows `jobWorkerExecutor(...)` on the client builder for a custom executor, which I did not try. The asynchronous route is documented: set `autoComplete = false` and complete the job yourself when the work ends, because with auto-complete the starter completes the job as soon as the method returns, so work handed to another thread would be completed too early. I could not compile that against the real client here, and a path I cannot run seemed worse than a documented setting I can explain. The inventory is thread-agnostic and tested with real threads, so moving to virtual threads later changes only how the worker method is called.

**The log line names the thread** and the reservation id, and never the order data, to match the other workers.

## How to run it

Tests (needs Maven Central, no cluster):

```bash
cd java
mvn -q test
```

Checks that need no Maven:

```bash
python tools/validate_bpmn.py
pytest -q
```

The whole process against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](day07_deploy_and_troubleshoot.md), then:

```bash
# terminal 1: deploy and run the application. The payment API is not used by this process
python tools/camunda_ops.py deploy bpmn/day13_order_processing.bpmn
cd java
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication

# terminal 2, from the repository root: one order
python tools/camunda_ops.py start --process-id order-processing \
  --variables '{"order": {"orderId": "B-1001", "items": [{"sku": "BOLT-10", "quantity": 4}, {"sku": "NUT-20", "quantity": 4}]}}'

# thirty orders at once, 4 BOLT-10 each
for i in $(seq -w 1 30); do
  python tools/camunda_ops.py start --process-id order-processing \
    --variables '{"order": {"orderId": "B-20'"$i"'", "items": [{"sku": "BOLT-10", "quantity": 4}]}}'
done
```

The stock lives in the memory of the application, so **restart it between scenarios**.

| Scenario | Expected |
|---|---|
| the single order, on a fresh start | "Inventory reserved", `reservationStatus` `RESERVED`, `reservationId` `res-1` |
| the thirty orders, on a fresh start (100 BOLT-10 in the seed) | 25 end at "Inventory reserved" and 5 at "Out of stock", whichever ran first; the log shows up to four thread names |
| the single order started twice | both reserved with the same `reservationId`; the stock is taken once |
| the same `orderId` with a different `quantity` | an incident at once: "the order id was reserved before with different quantities" |
| an order with `"quantity": 0` | an incident at once, with no call to the inventory |
| `INVENTORY_SEED=BOLT-10=3` and one order of 4 | "Out of stock", `reservationReason` "not enough stock for BOLT-10" |

To see the startup check, read the log for the line that starts with `worker process-payment:`. With the settings of this day it holds no warning. Setting `max-jobs-active` of `process-payment` to 32 should make it warn, because 32 is not below 24.

## What the tests cover

- `OrderRequestTest`: reading the `order` variable, whole numbers in any numeric type, every kind of broken input, and messages that do not repeat values.
- `InMemoryInventoryTest`: all or nothing; the same order again; a reused id with other quantities; the stock list; and three races with real threads: 200 orders for 20 units, the same order on 64 threads, orders with several lines competing for two skus.
- `WorkerCapacityTest`: the example of the docs, rounding, throughput, the settings of days 12 and 13, the starter defaults, and nonsense input.
- `OrderJobsTest`: the variables returned, the incidents, an unexpected failure passed through, and the annotation the starter reads.
- `OrderJobsConcurrencyTest`: the worker method called from a pool of four threads. It reaches four handlers at once and never five, and a mix of 90 deliveries for 30 orders (each three times) takes the stock 30 times and gives one answer per order.
- `InventoryWiringTest`: the beans in a plain Spring context, including the fallback to the starter's defaults.
- `tests/test_day13_order_processing.py`: job type, status variable and value agree between model and worker; the default flow; diagram information; the YAML settings obey the sizing rule; the `.env.example` lines; the `Day-13` snapshot.

## What I learned

- Concurrency in the Java client is a number in a configuration file, and the default is one. The code behind the handler has to be safe for the number you choose.
- `max-jobs-active` is a queue length. It protects memory and sets how many jobs can pile up behind the threads, not how fast they finish.
- Duplicate delivery is a normal day, and a bad configuration can cause it. Both the timeout and the queue are in the formula.
- The key of an idempotent operation must come from the business, not from the job.
- A lock inside one process gives idempotency inside one process. A second instance of this application would sell the same stock again. The real thing is a unique key in a database transaction.
- With auto-complete, "the method returned" means "the job is done". Handing the work to another thread breaks that, unless auto-complete is off.
- With defaults and a slow API the rule is already broken, so checking it at startup is cheap and useful.

## Questions answered

**Does raising `max-jobs-active` speed up a worker?** No. Throughput is threads divided by handler duration. A longer queue only means jobs wait longer behind busy threads, and past the bound they time out first.

**What if two workers hold the same job?** The docs say only one completion succeeds and the other is rejected. Whatever the second worker did in between still happened, which is why the work itself has to be idempotent.

**What does the broker do when it is overloaded?** It rejects requests with `RESOURCE_EXHAUSTED`. A worker whose poll fails waits before polling again, using an exponential back-off by default. The backpressure page says `CompleteJob` and `FailJob` are still accepted.

**Why not remember only the successful reservations?** Then an out-of-stock order could flip to reserved on a retry, and the answer would depend on timing. Remembering both is simpler, at the cost of a decision that does not change if stock arrives later. A new order id is the way to ask again.

**Does job leasing make this unnecessary?** The 8.10 docs describe an opt-in lease token (`with-lease`) that makes the engine reject a completion from a superseded activation. As I read it, that protects what the engine records, not what the worker already did, so the stock would still need protecting. I did not enable it, because once a job has been leased the docs say it is never again given to a worker that does not lease.

**Would job streaming help?** It removes the polling delay, and the docs recommend it for latency-sensitive workers. They also say it needs the gRPC API, while the starter prefers REST by default. I did not check how the two fit together, so `stream-enabled` stays off.

## Not covered or not verified

- Nothing ran on an engine. The default of one thread, the shared pool, the 30 % refill rule, redelivery after a timeout and the rejected second completion are taken from the docs.
- That `@Value` finds the properties in `CapacityConfiguration` under their environment variable names (`CAMUNDA_CLIENT_EXECUTIONTHREADS`) in the running application was not observed. The defaults are the starter's documented ones.
- That the `max-jobs-active` and `timeout` overrides apply to the key `reserve-inventory` as written was not observed (the same open point as for `process-payment` on day 12).
- The in-memory inventory loses its state at shutdown, never forgets an order, and cannot be shared between instances. There is no way to release a reservation yet; day 26 (compensation) needs one.
- Not done: virtual threads, asynchronous completion, streaming, leasing, the client metrics (`camunda.client.worker.job.activated` and `.handled`), a custom back-off supplier through the starter, and graceful shutdown of handlers that are still running.
- The customer validation and payment workers are unchanged, and they now run on the four shared threads. A slow payment API can make them wait.

## Sources

- [Job worker (Java client)](https://docs.camunda.io/docs/apis-tools/java-client/job-worker/) (8.10): polling schedule, `maxJobsActive`, back-off, metrics, streaming and its backpressure
- [Job workers](https://docs.camunda.io/docs/components/concepts/job-workers/) (8.10): queuing, timeouts and at-least-once delivery, streaming backpressure, job leasing
- [Writing good workers](https://docs.camunda.io/docs/components/best-practices/development/writing-good-workers/) (8.10): idempotent workers, scaling, threads, and the `maxJobsActive` rule
- [Spring Boot Starter configuration](https://docs.camunda.io/docs/apis-tools/camunda-spring-boot-starter/configuration/) (8.10): auto-complete, completing jobs yourself, the thread pool, jobs in flight, streaming, REST over gRPC
- [Spring Boot Starter properties reference](https://docs.camunda.io/docs/apis-tools/camunda-spring-boot-starter/properties-reference/) (8.10): defaults for `execution-threads`, `max-jobs-active`, `timeout`, `stream-enabled`, `with-lease`
- [Backpressure](https://docs.camunda.io/docs/self-managed/components/orchestration-cluster/zeebe/operations/backpressure/) (8.10): how the broker limits requests, and what it still accepts
