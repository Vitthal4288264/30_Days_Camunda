# Day 2: the Camunda 8.10 architecture

Snapshot of the day 2 work. The cumulative copies live in `docs/` and `docs/diagrams/`. This is a new topic, so nothing from day 1 is carried over.

## What was built

- `day02_architecture.md`: the component notes (clients, job workers, gateway, brokers, partitions, exporters, secondary storage, Operate, Tasklist, Admin, Optimize, Connectors, Camunda Hub, Management Identity), how data moves, what changed from 8.8 to 8.10, questions answered, what is not verified yet, and sources.
- `diagrams/`: three Mermaid diagrams, each as `.mmd` source and a rendered `.svg`.
  - `day02_architecture`: the component diagram, the main deliverable.
  - `day02_data_flow`: command path, export pipeline and query path.
  - `day02_job_path`: how a job reaches a worker or connector and what happens on success or failure.

## How to view it

- GitHub renders the Mermaid blocks inside `day02_architecture.md`.
- Or open the `.svg` files in a browser.
- To re-render: `mmdc -i diagrams/day02_architecture.mmd -o diagrams/day02_architecture.svg`.
- From the repo root, `pytest -q` checks that the diagrams, the doc and this folder agree.

## What I learned

- Since 8.8 the cluster is one application: Zeebe plus Operate, Tasklist and Admin. Callers only ever talk to the gateway.
- Commands are synchronous and go through the Raft log. Everything you search or see comes from secondary storage, which exporters fill asynchronously, so it can lag.
- Slow exporters or slow Elasticsearch can slow the engine down through flow control and backpressure.
- Optimize is a second-tier consumer. It needs Elasticsearch or OpenSearch even when the core uses an RDBMS.
- A connector is reusable logic plus a modeling template. The connector runtime runs it as job workers.

## Not verified yet

See the "Not verified yet" section of the doc. Most important: the Optimize page and the data flow page describe Optimize's data collection differently, and I followed the data flow page.

This day has no code and no live cluster, so there are no Camunda builds to name.
