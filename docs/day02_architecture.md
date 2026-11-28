# Day 2: the Camunda 8.10 architecture

**Plan topic:** architecture: Zeebe broker, gateway, Operate, Tasklist, Optimize, Connectors.
**Assignment:** draw the architecture.

**Docs read:** the pages listed under Sources, all marked version 8.10 on docs.camunda.io, read on 2026-11-29 (IST). There is no code today, so no build is targeted. The pages call 8.10 the latest docs version; I did not check which patch or alpha build they track.

## The picture

```mermaid
flowchart LR
    subgraph callers["Callers"]
        direction TB
        modelers["Camunda Hub and Desktop Modeler<br/>model and deploy<br/>8.10: Hub replaces Web Modeler and Console"]
        workers["Job workers and other clients<br/>Java, Python, ..."]
        conn["Connector runtime<br/>outbound connectors act as job workers<br/>inbound: webhooks, queues, polling"]
    end

    subgraph oc["Orchestration Cluster: one application, scale by adding nodes"]
        direction TB
        ui["Operate, Tasklist, Admin<br/>built into the cluster application"]
        gw["Gateway<br/>REST and gRPC API<br/>stateless entry point"]
        subgraph zb["Zeebe"]
            direction TB
            brokers["Brokers<br/>partitions: Raft log plus RocksDB state<br/>the partition leader runs the engine"]
            exporters["Exporters<br/>run on the partition leader"]
        end
    end

    subgraph storage["Secondary storage: eventually consistent"]
        direction TB
        sec[("Elasticsearch, OpenSearch<br/>or an RDBMS from 8.9")]
        raw[("Raw event indices<br/>Elasticsearch or OpenSearch only")]
    end

    subgraph bi["Analytics and management"]
        direction TB
        optimize["Optimize<br/>business intelligence"]
        ana[("Optimize analytics indices")]
        mid["Management Identity<br/>Self-Managed only<br/>authorizes Hub and Optimize"]
    end

    modelers -->|deploy| gw
    workers -->|commands, jobs| gw
    conn -->|jobs, messages| gw
    ui --> gw
    gw --> brokers
    brokers --> exporters
    exporters -->|aggregated data| sec
    exporters -->|raw events| raw
    gw -.->|queries| sec
    raw -->|importer| optimize
    optimize --> ana
```

Source: `docs/diagrams/day02_architecture.mmd`, rendered copy `day02_architecture.svg` next to it.

How I read it, left to right:

- **Callers** never touch a broker directly. Modelers deploy, your workers and other clients send commands, and the connector runtime does both jobs and messages, all through the gateway.
- **The Orchestration Cluster** is one application since 8.8. Zeebe is the engine inside it, with Operate, Tasklist and Admin built in.
- **Secondary storage** is where exported data lands. It is the read side: everything you search or see in Operate and Tasklist comes from here, not from the engine.
- **Optimize and Management Identity** sit outside the cluster. Optimize reads the raw event indices and builds its own analytics indices.

## Component notes

| Component | What it does | State and scaling | See again |
|---|---|---|---|
| Client | A library inside your application. Sends commands: deploy, start instances, publish messages, activate, complete and fail jobs, set variables, resolve incidents. | Holds no cluster state. Scale it separately from the cluster. | Days 8 and 15 |
| Job worker | A client that activates jobs, runs your code, then completes or fails each job. | Runs in your process, in any language with a client. | Days 9 and 16 |
| Gateway | The entry point for REST and gRPC. Forwards each request to the right broker. | Stateless, so add more for load or availability. | Day 8 |
| Broker | The engine. Processes commands, keeps the state of active process instances, hands jobs to workers. Contains no business logic. | Brokers form a peer-to-peer network with no single point of failure. Work is split by partition and replicated. | Day 29 |
| Partition | The unit of scaling: a Raft log, RocksDB state and snapshots. One leader per partition processes commands and exports. | Can be scaled up but not down, so do not over-provision. An odd replication factor is recommended. | Day 29 |
| Exporter | Streams committed events out of the log. The log is compacted, so exporting is how data outlives it. | Runs on the partition leader, so it cannot scale apart from partitions. | Days 28 and 29 |
| Secondary storage | Elasticsearch or OpenSearch, or an RDBMS from 8.9. Optimized for search and display. | Eventually consistent, filled by exporters. | Day 28 |
| Operate | Monitor and troubleshoot instances, including incidents. | Built into the cluster application. | Days 7 and 28 |
| Tasklist | The UI for user tasks: assign, complete. | Built into the cluster application. | Day 3 |
| Admin | Authentication and authorization inside the cluster. It was called Identity in 8.8 and renamed in 8.9. | Built into the cluster application. | Day 27 |
| Optimize | Business intelligence: bottlenecks, heatmaps, reports for stakeholders. | Needs Elasticsearch or OpenSearch, even when the core uses an RDBMS. Adds a lot of write load. | Day 28 |
| Connectors | Reusable integrations with external systems. Outbound ones are called from a service task. Inbound ones (webhook, queue subscription, polling) bring data into processes. | Run in a connector runtime, which talks to the cluster over the REST API and Zeebe only (since 8.8, no Operate connection). | No dedicated day. Day 24 covers messages. |
| Camunda Hub | Design and management web app. Replaces Web Modeler and Console as of 8.10. | Part of the management plane. | Day 7 |
| Desktop Modeler | Local modeling tool. Can deploy too. | Runs on your machine. | Day 3 |
| Management Identity | Authorization for Hub and Optimize. Self-Managed only. | Separate from Admin. | Day 27 |

## How data moves

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant G as Gateway
    participant L as Partition leader (broker)
    participant F as Followers (other brokers)
    participant E as Exporters
    participant S as Secondary storage
    participant U as Operate, Tasklist, Query API

    Note over C,F: Command path, synchronous
    C->>G: command, for example create an instance (REST or gRPC)
    G->>L: forward to the leader of the partition
    L->>F: append to the Raft log and replicate
    F-->>L: quorum has it, so it is committed
    L->>L: engine processes it and updates state
    L-->>G: result
    G-->>C: response, only after processing

    Note over L,S: Export pipeline, asynchronous
    L->>E: committed events in log order
    E->>S: batched writes

    Note over U,S: Query path
    U->>S: search and read
    S-->>U: data that may lag behind the engine
```

Source: `docs/diagrams/day02_data_flow.mmd`.

- **Commands are synchronous.** You get an answer only after the command was committed to the log and the engine processed it. Disk speed on the brokers is therefore part of your latency floor, because the log must be flushed before the engine can process a command.
- **Exporting is asynchronous.** Exporters read committed events and write batches to secondary storage.
- **Queries are eventually consistent.** Operate, Tasklist and the search API (`GET /v2/...`) read only from secondary storage. If you start an instance and look for it a moment later, it may not be there yet.
- **Slow storage slows the engine.** If exporters fall behind, flow control reduces how fast records are written, and in the worst case the cluster rejects commands with backpressure. One slow exporter holds back every exporter on its partition.
- **Exporter combinations.** The Camunda Exporter and the RDBMS exporter are mutually exclusive. The Elasticsearch/OpenSearch exporter is independent and can run beside either one.

## How work reaches your code

```mermaid
sequenceDiagram
    autonumber
    participant B as Broker (engine)
    participant G as Gateway
    participant W as Job worker or connector runtime
    participant X as External system or business logic

    B->>B: token at service task, job created
    W->>G: activate jobs of that type
    G->>B: forward the request
    B-->>W: job with its variables
    W->>X: do the work, for example call an API
    X-->>W: result
    alt success
        W->>G: complete the job with result variables
        G->>B: forward
        B->>B: token moves on
    else failure
        W->>G: fail the job, or throw a BPMN error
        G->>B: forward
        B->>B: retry, or incident if no retries left
    end
```

Source: `docs/diagrams/day02_job_path.mmd`.

- A service task becomes a job with a job type. Whoever registered for that type gets it. That is either your own job worker or the connector runtime running an outbound connector.
- A connector is a library of reusable logic plus a template for modeling it. It is not an application by itself. The runtime turns it into job workers. A hand-written job worker is a full client application. Choose a connector when you want reuse and a standard modeling experience, a job worker when you need low-level API access or a language other than Java.
- Inbound connectors are different: they are stateful, for example a webhook that waits for a call, and one inbound connector instance is created for each element that references one.
- Clients get work by polling or by job push. I have not read how each is configured yet (day 9).
- Retry and incident behaviour in the failure branch comes from my day 1 notes. Day 12 covers it properly.

## What changed from 8.8 to 8.10

Everything here was read in the 8.10 docs on 2026-11-29. Items marked "docs" come from the pages listed in Sources.

| Version | Change | Why it matters |
|---|---|---|
| 8.8 | Broker, gateway, Operate, Tasklist and Identity became one application, the Orchestration Cluster (docs). | One thing to deploy and scale. It needs more CPU per broker than 8.7, about 75% more by the sizing page. |
| 8.8 | The Camunda Exporter aggregates data for Operate and Tasklist (docs). | Before, they used an exporter plus importer like Optimize does. Less lag and fewer hops. |
| 8.8 | The connector runtime no longer needs a connection to Operate (docs). | Fewer moving parts. |
| 8.9 | Identity renamed Admin. RDBMS secondary storage available (docs). | Pick Elasticsearch, OpenSearch or an RDBMS on purpose. |
| 8.10 | Camunda Hub replaces Web Modeler and Console (docs). | Where you model and manage changes. |
| 8.10 | Optimize uses the same authentication settings as the cluster (docs). | Less to configure in Self-Managed. |
| 8.10 | The Elasticsearch and OpenSearch exporter defaults changed: Optimize mode is on, the job index is off (docs, marked as a breaking change). | Check exporter config before upgrading. |
| 8.10 | One `schemaReadinessCheck` replaces the separate Operate and Tasklist search-engine health indicators in the readiness probe (docs). | Matters for Kubernetes probes (day 29). |
| 8.10 | Single-operation connectors were renamed in Modeler, for example REST Outbound Connector is now Send REST Request (docs). | Search for the new name. Runtime behaviour is unchanged. |

My plan notes from day 1 also say that the Zeebe client, Zeebe Process Test and the separate Operate and Tasklist APIs are removed in 8.10. I checked that in the PLAN notes, not again today.

## Questions I can now answer

1. **What does Zeebe do?** It runs the processes. The brokers hold the state of active instances, process commands in order per partition, and hand out jobs. They run no business logic.
2. **Where does my code run?** Outside the cluster, in job workers or in a connector runtime. Workers scale independently.
3. **Why is Operate sometimes behind?** It reads secondary storage, which is filled asynchronously by exporters, so it can lag the engine.
4. **Why does a slow Elasticsearch hurt process throughput?** Exporter backlog triggers flow control and eventually backpressure on commands.
5. **Why is Optimize heavier than Operate?** It adds a hop: raw events are exported, Optimize imports them and writes its own analytics indices, and it stores each variable in several searchable forms.
6. **Can I run without Elasticsearch?** For the core, an RDBMS works from 8.9. Optimize still needs Elasticsearch or OpenSearch.
7. **Connector or job worker?** A connector for reuse and a standard modeling experience. A job worker for low-level API access or non-Java languages.

## Not verified yet

- The Optimize page says Optimize collects data through REST API calls to the server. The data flow page says an importer reads the exporter's raw indices. I followed the data flow page because it is specific to 8.10, and noted the difference here. I did not find out which is current.
- How inbound connectors start instances or correlate messages. Day 24 covers messages.
- Ports, Helm values and image tags. Day 29.
- Whether Operate, Tasklist and Admin can be run or scaled separately inside the cluster application.
- Job push versus polling defaults. Day 9.
- The exact 8.10 build the docs track, given that the release notes mention alpha builds.

## Check it yourself

```bash
python tools/validate_bpmn.py   # models, now including the Day-* folders
pytest -q                       # includes tests that the diagrams match the docs
# re-render a diagram (needs @mermaid-js/mermaid-cli):
mmdc -i docs/diagrams/day02_architecture.mmd -o docs/diagrams/day02_architecture.svg
```

## Sources

- [Zeebe architecture](https://docs.camunda.io/docs/components/zeebe/technical-concepts/architecture/)
- [About the Orchestration Cluster](https://docs.camunda.io/docs/components/orchestration-cluster/)
- [Data flow](https://docs.camunda.io/docs/components/best-practices/architecture/data-flow/)
- [Secondary storage](https://docs.camunda.io/docs/self-managed/concepts/secondary-storage/)
- [Self-Managed resource planning](https://docs.camunda.io/docs/components/best-practices/architecture/sizing-self-managed/)
- [Glossary](https://docs.camunda.io/docs/reference/glossary/)
- [What is Optimize?](https://docs.camunda.io/docs/components/optimize/what-is-optimize/)
- [Outbound connectors vs. job workers](https://docs.camunda.io/docs/components/concepts/outbound-connectors-job-workers/)
- [Connector runtime configuration](https://docs.camunda.io/docs/self-managed/components/connectors/connectors-configuration/)
- [8.10 release announcements](https://docs.camunda.io/docs/reference/announcements-release-notes/8100/8100-announcements/)
