# Day 13: a concurrent order worker

Snapshot of the day 13 work. It builds on day 12, so the day 12 Maven project is copied here with the day 13 changes applied. The cumulative copy of the project lives in `java/`, the notes also in `docs/`. This folder is a Maven project of its own.

## What was built

- `src/main/java/.../order/`: the inventory. `OrderRequest` reads the `order` variable, `InMemoryInventory` reserves stock for all lines of an order or none, safely from many threads, and once per order id. No Spring and no Camunda types.
- `src/main/java/.../worker/WorkerCapacity.java`: the sizing rule of the docs (`max-jobs-active` below threads x job timeout / handler duration) as arithmetic.
- `src/main/java/.../spring/OrderJobs.java`: the `reserve-inventory` worker. A shortage is a result, a broken order or a reused order id is an incident.
- `src/main/java/.../spring/CapacityConfiguration.java`: checks the payment worker's settings at startup and logs the numbers.
- `src/main/resources/application.yaml`: `execution-threads: 4`, the `reserve-inventory` worker, `inventory.seed`.
- `day13_order_processing.bpmn`: reserve inventory, then a gateway on `reservationStatus`. Open it in Camunda Modeler.
- `day09_customer_validation.bpmn`, `day12_payment_failures.bpmn`: the models of the other two workers in this application, unchanged.
- `payment_stub.py`: the made-up payment API, unchanged.
- `src/test/java/`: the inventory raced with real threads, the capacity arithmetic, and the worker called from a pool of four threads.
- `day13_order_concurrency.md`: concurrency, backpressure, idempotency and threads in 8.10, the settings, scenarios to try, what is verified, sources.

## How to run it

From inside this folder, with JDK 21:

```bash
mvn -q test      # needs Maven Central, no cluster

# needs a running cluster with the model deployed; documented, not executed
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication
```

The day notes show how to deploy the model and start thirty orders at once from the repository root.

## What I learned

- The Java client runs handlers on one thread unless told otherwise, so concurrency starts as a number in a configuration file.
- `max-jobs-active` is the length of the queue behind the threads. It does not make anything faster, and past the bound in the docs it makes jobs time out while they wait.
- Jobs are delivered at least once, so the same order will arrive twice. The order id, not the job, is the key that makes that harmless.
- A lock in one process is not idempotency across instances. A shared store with a unique key is.
- With auto-complete the job is done when the method returns, so handing the work to another thread needs auto-complete switched off.

## Not verified yet

`mvn test` did not run where this was written (Maven Central is blocked there). 55 Java tests ran locally with an older JUnit from Ubuntu and stand-ins for the starter classes; the Spring classes were only compiled against stand-ins, and `InventoryWiringTest` did not run. For the result with the real libraries see the `java` job in the repository's GitHub Actions. The Spring Boot application was never started, and nothing was run against a Camunda cluster.
