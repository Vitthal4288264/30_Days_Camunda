# Day 1: Camunda 8.10, BPMN 2.0 and the lifecycle of a business process

**Plan topic:** introduction to Camunda 8.10, BPMN 2.0, workflow automation, Camunda vs Camunda 7.
**Assignment:** understand the lifecycle of a business process.

## What Camunda 8 does

Camunda 8 is a process orchestration platform. You draw a business process as a BPMN model, deploy it, and the engine runs instances of it: it tracks where each instance is, hands work to people and to your code, waits for messages and timers, and records what happened.

Since 8.8 the core pieces (Zeebe, Operate, Tasklist, Identity) ship together as one deployable called the Orchestration Cluster. Day 2 draws this architecture.

## BPMN 2.0 in one page

BPMN 2.0 is a standard notation for processes, with an XML format so tools can exchange and execute models. A `.bpmn` file has two parts:

- the **process definition**: events, tasks, gateways and the sequence flows between them. This is what the engine executes.
- the **diagram information**: coordinates for the shapes, only used to draw it.

A model is a definition, not a running thing. The engine creates a **process instance** from it, and a **token** moves through the instance from element to element.

The example `bpmn/day01_hello.bpmn` has three elements: a start event, a service task of job type `say-hello`, and an end event.

## The lifecycle of a business process

```mermaid
flowchart LR
    A[Model in BPMN] --> B[Deploy the process definition]
    B --> C[Start a process instance]
    C --> D{Token reaches an element}
    D -->|service task| E[Engine creates a job]
    E --> F[Job worker activates and completes it]
    F --> D
    D -->|user task| G[Person completes it in Tasklist]
    G --> D
    D -->|timer or message| H[Wait for the event]
    H --> D
    D -->|end event| I[Instance completed]
    F -->|no retries left| J[Incident]
    J -->|fix and retry in Operate| F
    I --> K[Observe in Operate, improve the model]
    K --> A
```

| Instance state | Meaning |
|---|---|
| Active | The token is moving or waiting at an element. |
| Active with incident | Something failed, for example a job ran out of retries. It waits for a person to fix it and resolve the incident. |
| Completed | A token reached an end event and nothing else is running. |
| Canceled | The instance was stopped before it finished. |

## Camunda 7 vs Camunda 8

| Topic | Camunda 7 | Camunda 8 |
|---|---|---|
| Engine | A Java process engine, embedded in your app or run as a server, on a relational database | Zeebe, a distributed engine that splits work across partitions |
| Your code | Java delegates run inside the engine, or external tasks | Job workers run outside the engine, in any language, and pull jobs |
| Scaling | Mostly by scaling the engine and its database | By adding partitions and brokers, and by adding workers |
| History and search | Read from the engine database | Exporters copy data into secondary storage, which the web apps and API query |
| Expressions | JUEL and scripting | FEEL (day 6) |
| APIs | Java API and REST API of the engine | Orchestration Cluster REST API (8.10 removes the separate Operate and Tasklist APIs) |

## Key terms

- **Process definition:** the deployed model. Redeploying a changed model creates a new version.
- **Process instance:** one run of a definition, for example one loan application.
- **Token:** marks the current position of an instance. Parallel gateways split it into several.
- **Job:** a unit of work the engine creates at a service task.
- **Job worker:** your code. It activates jobs of a type, does the work and completes or fails them.
- **Variable:** data carried by the instance and passed between tasks.
- **Incident:** a failure that needs a person, shown in Operate.

## Questions I should be able to answer by day 7

1. What is the difference between a BPMN model and the engine that runs it?
2. What does Zeebe do?
3. How does an instance move from one element to the next?
4. How is a service task activated and completed?
5. How do variables pass between tasks?
6. What happens when a job worker fails?
7. How does Operate help investigate an incident?

## Check it yourself

```bash
python tools/validate_bpmn.py        # structural checks on every model in bpmn/
pytest -q                            # tests for the validator
```

## Notes on this day

- The validator checks structure only: start and end events, flow references, unique ids, conditions on gateway branches. It does not know Camunda's execution rules, so deploying to a cluster (day 7) is still the real test.
- The release notes for 8.10 that I read on 2026-11-28 list alpha builds. Check the exact build before relying on a feature.

## Sources

- [What's new in Camunda 8.10](https://docs.camunda.io/docs/reference/announcements-release-notes/8100/whats-new-in-810/)
- [8.10 release notes](https://docs.camunda.io/docs/reference/announcements-release-notes/8100/8100-release-notes/)
- [8.10 release announcements](https://docs.camunda.io/docs/reference/announcements-release-notes/8100/8100-announcements/)
- [8.8 release notes](https://docs.camunda.io/docs/reference/announcements-release-notes/880/880-release-notes/)
