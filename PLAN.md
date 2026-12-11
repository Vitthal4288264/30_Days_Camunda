# 30-Day Camunda 8.10 Plan

One small, verified piece of work per day. Days 1-7 cover fundamentals (BPMN and DMN models, docs), days 8-14 the Java track, days 15-21 the Python track, and days 22-30 advanced orchestration. The final project is an enterprise order management system with a Java and a Python implementation.

The topics and assignments come from my own 30-day study plan. The last column says what gets committed each day.

## Week 1: fundamentals (days 1-7)

| Day | Topics | Practical assignment | Committed |
|----:|--------|----------------------|-----------|
| 1 | Introduction to Camunda 8.10, BPMN 2.0, workflow automation, Camunda vs Camunda 7 | Understand the lifecycle of a business process | Lifecycle doc, hello-world BPMN, BPMN validator and tests |
| 2 | Architecture: Zeebe broker, gateway, Operate, Tasklist, Optimize, Connectors | Draw the architecture | Mermaid architecture diagram and component notes |
| 3 | BPMN fundamentals: start, end, service task, user task, sequence flow | Create your first BPMN workflow | First workflow `.bpmn` plus notes |
| 4 | Gateways: exclusive, parallel, inclusive, event-based | Build a loan approval workflow | Loan approval `.bpmn` |
| 5 | Events: message, timer, signal, error, escalation, boundary events | Create a payment timeout workflow | Payment timeout `.bpmn` |
| 6 | Process variables, expressions, FEEL, input/output mappings | Implement conditional routing | Conditional routing `.bpmn` and FEEL notes |
| 7 | Deployments, process instances, Operate, incidents and retries | Deploy and troubleshoot a complete workflow | Week 1 loan approval model with timers, deploy script and troubleshooting runbook |

Week 1 deliverable: a working loan approval BPMN workflow with conditional routing, timers and process variables.

## Week 2: Java track (days 8-14)

| Day | Topics | Practical assignment | Committed |
|----:|--------|----------------------|-----------|
| 8 | Java Camunda 8 client, dependencies, configuration, authentication | Connect a Java application to Camunda 8.10 | `java/` Maven project with client configuration |
| 9 | Job workers, job types, activation, completion and variables | Implement a customer validation worker | Worker class and unit tests |
| 10 | Spring Boot integration, worker configuration, dependency injection | Build a Spring Boot worker application | Spring Boot worker app |
| 11 | REST API integration, external service calls, JSON serialization | Integrate a payment API | Payment client and tests |
| 12 | Error handling, retries, timeouts, BPMN error events | Implement payment failure handling | Error-handling worker and tests |
| 13 | Job worker concurrency, backpressure, idempotency, thread management | Build a concurrent order processing worker | Concurrent worker and tests |
| 14 | Testing, JUnit, Mockito, integration testing, deployment | Deploy a complete Java-based process | Test suite, Dockerfile, run notes |

Week 2 deliverable: an independently deployable Java Spring Boot worker application that processes an order workflow.

## Week 3: Python track (days 15-21)

| Day | Topics | Practical assignment | Committed |
|----:|--------|----------------------|-----------|
| 15 | Python Camunda client ecosystem, environment setup, authentication | Connect Python to Camunda 8.10 | `python/` project with client configuration |
| 16 | Zeebe job workers, job activation, completion, variables | Implement a customer validation worker | Worker module and tests |
| 17 | Python asyncio, async/await, event loop, concurrent processing | Build asynchronous workers | Async workers and tests |
| 18 | FastAPI integration, REST APIs, Pydantic, JSON serialization | Build a customer verification API | FastAPI app and tests |
| 19 | Exception handling, retries, BPMN errors, timeouts | Implement payment failure handling | Error-handling worker and tests |
| 20 | Worker concurrency, idempotency, logging, configuration and secrets | Implement robust order processing | Order worker, config via environment |
| 21 | Pytest, mocking, integration tests and deployment | Deploy a complete Python worker application | Test suite, Dockerfile, run notes |

Week 3 deliverable: an independently deployable Python worker application that processes the same order workflow as the Java implementation.

## Week 4: advanced (days 22-30)

| Day | Topics | Practical assignment | Committed |
|----:|--------|----------------------|-----------|
| 22 | Call activities, embedded subprocesses, event subprocesses | Design reusable customer onboarding processes | Onboarding models |
| 23 | Multi-instance activities, sequential vs parallel, completion conditions | Process 100 customer verification requests | Multi-instance model, input generator |
| 24 | Message correlation, correlation keys, message subscriptions, event-driven architecture | Build an asynchronous payment confirmation process | Payment confirmation model, publish-message script |
| 25 | DMN decision tables, advanced FEEL, business rules | Build a dynamic credit eligibility engine | `.dmn` decision table and tests of the rules |
| 26 | Compensation, transaction patterns, error propagation, escalation, cancellation | Implement order cancellation and refund | Cancellation and refund model |
| 27 | Camunda APIs, authentication, OAuth2, RBAC, secrets, multi-tenancy | Secure Java and Python integrations | Secure configuration for both tracks, notes |
| 28 | Operate, Optimize, metrics, logging, incident management, troubleshooting | Create an operational monitoring dashboard | Monitoring notes, dashboard definition, runbook |
| 29 | Performance, partitioning, backpressure, worker scaling, Docker, Kubernetes, CI/CD | Design a production deployment architecture | Compose and Kubernetes manifests, CI/CD notes |
| 30 | Advanced architecture, AI agent orchestration, process testing, final project | Complete an end-to-end enterprise workflow | Final project wiring, README polish |

## Final project: enterprise order management system

A customer places an order. The system validates the customer, checks inventory, processes payment, arranges shipment and sends notifications. If payment fails it retries or cancels. If shipment fails it starts a refund or compensation flow. Two independent implementations:

| Component | Java | Python |
|-----------|------|--------|
| Camunda connection | Camunda Java client | Camunda Python SDK |
| Worker | Spring Boot | Python SDK worker |
| REST API | Spring Boot REST | FastAPI |
| Database | PostgreSQL | PostgreSQL |
| Authentication | OAuth2 | OAuth2 |
| Testing | JUnit, Mockito, Camunda Process Test | pytest, Camunda Process Test where applicable |
| Deployment | Docker | Docker |
| Monitoring | Operate, Optimize | Operate, Optimize |

Extensions once the basics work: parallel inventory checks across warehouses, payment timeout with a timer boundary event, message correlation for payment confirmation, multi-instance shipment processing, a call activity for reusable refund processing, DMN for discount and approval decisions, compensation for failed transactions, an AI agent for customer support and order exceptions, process monitoring and incident recovery.

## Camunda 8.10 notes (checked against docs.camunda.io on 2026-11-28)

- Since 8.8, Zeebe, Operate, Tasklist and Identity ship together as the Orchestration Cluster.
- The 8.10 docs say the Zeebe client, the Zeebe Process Test library, and the separate Operate and Tasklist APIs are removed. Use the Camunda Java client, Camunda Process Test and the Orchestration Cluster REST API.
- The 8.10 release notes I read on 2026-11-28 list alpha builds. Read again on 2026-12-04, the page gives 13 October 2026 as the 8.10 minor release date and lists patches up to 8.10.12. Check which 8.10 build you run.
- Python SDK (checked against docs.camunda.io on 2026-12-12): `camunda-orchestration-sdk`, a client for the Orchestration Cluster REST API. The install page says SDK `n.y.z` matches server `8.n`, and the migration page says v10 tracks 8.10. The newest release on PyPI that day was 10.4.6, which the project pins. The install page still says the first stable release "will be 8.9.0", which looks out of date.
- Worth exploring beyond classic workflow concepts: Camunda Hub, AI agent task and sub-process, agent visibility, Camunda Process Test AI-oriented assertions, ProcessOS. I have not verified these against the docs yet.

## Rules for every day

- Small: one focused change, with a doc at `docs/dayNN_<slug>.md` (what, why, how to run, what I learned, sources).
- Verified: BPMN files pass `python tools/validate_bpmn.py`, Python tests pass, Java tests pass when Maven can resolve dependencies. Anything that needs a live cluster is documented, not claimed as run.
- Look up the 8.10 docs before writing client or API code. Never guess version numbers or attribute names.
- No secrets in git. Credentials come from environment variables, with a `.env.example`.
- Commit message: `Day NN: <what changed>`.
