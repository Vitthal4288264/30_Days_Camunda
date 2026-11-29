# Day 3: BPMN fundamentals and my first workflow

**Plan topic:** BPMN fundamentals: start, end, service task, user task, sequence flow.
**Assignment:** create your first BPMN workflow.
**Model:** `bpmn/day03_first_workflow.bpmn` (process id `order-intake`)

## What I built

A small order intake flow. It is the first slice of the final project (the order management system), and it has exactly the five building blocks of the day and nothing else.

![The order intake model rendered with bpmn-js](diagrams/day03_first_workflow.png)

| # | Element | Type | What it means in Camunda 8.10 |
|--:|---------|------|-------------------------------|
| 1 | Order received | none start event | Where an instance begins. |
| 2 | Check order data | service task, job type `check-order-data`, 3 retries | The engine creates a job. A job worker of that type does the work. |
| 3 | Review order | user task (Camunda user task), candidate group `order-reviewers` | The engine creates a user task and the instance waits for a person. |
| 4 | Send confirmation | service task, job type `send-order-confirmation` | Another job for a worker. |
| 5 | Order confirmed | none end event | The path ends. With no other path active, the instance completes. |

Four sequence flows connect them in a straight line. There are no conditions, because nothing branches yet. Gateways come on day 4.

## How a token travels through it

1. An instance is created. The token starts at the none start event and follows the sequence flow to the first service task.
2. **Check order data:** the engine creates a job of type `check-order-data` and the instance stops there. A worker has to activate the job and complete it. If the worker fails the job, it is retried up to the retry count (3 here). Out of retries means an incident (from my day 1 notes; I did not re-read the incidents page today).
3. **Review order:** the engine creates a user task. The instance waits until the task is completed, for example by a person in Tasklist or through the API.
4. **Send confirmation:** a second job, of type `send-order-confirmation`, and a second wait for a worker.
5. The token reaches the none end event. The path ends, and since no path is left, the instance is completed.

Nothing in this model runs without something on the other side: two job workers (day 9) and a person or an API call for the user task.

## The XML that matters

Only these parts are Camunda specific. The rest is plain BPMN 2.0. The `zeebe:` prefix is bound to `http://camunda.org/schema/zeebe/1.0`.

```xml
<!-- service task: the job type is how a worker finds its work -->
<bpmn:serviceTask id="Task_CheckOrderData" name="Check order data">
  <bpmn:extensionElements>
    <zeebe:taskDefinition type="check-order-data" retries="3" />
  </bpmn:extensionElements>
</bpmn:serviceTask>

<!-- user task: <zeebe:userTask /> makes it a Camunda user task -->
<bpmn:userTask id="Task_ReviewOrder" name="Review order">
  <bpmn:extensionElements>
    <zeebe:assignmentDefinition candidateGroups="order-reviewers" />
    <zeebe:userTask />
  </bpmn:extensionElements>
</bpmn:userTask>
```

- Every id is unique and readable (`Flow_CheckToReview`), so incidents and Operate views are easy to read later.
- The process id `order-intake` is what you will use to start instances. The model also has diagram information (`bpmndi:*`), which is only used for drawing, so it opens in a modeler.

## Service task vs user task

| | Service task | User task (Camunda user task) |
|---|---|---|
| Who does the work | Your code, in a job worker | A person, or any application that calls the API |
| What the engine creates | A job with the given type | A user task instance inside Zeebe |
| How it completes | The worker completes the job | The task is completed, for example in Tasklist |
| Marker in the model | `zeebe:taskDefinition` with a `type` | `zeebe:userTask` |

Two things I learned from the user task page:

- The Camunda user task (with `zeebe:userTask`) is the recommended implementation type, introduced in 8.6. Removing that extension element turns the task into a job worker based user task. The docs mark that variant as deprecated, and it cannot be managed through the Orchestration Cluster REST API. I use the recommended one.
- The docs say candidate users and candidate groups are not used by current Tasklist releases for task visibility or assignment. Who sees a task is decided by authorizations. So `order-reviewers` documents intent here, and I should not rely on it to hide or show the task. Day 7 (deploy and run) is where I check what actually happens.

## Sequence flows, start and end events

- A sequence flow is the arrow between two flow nodes. The token follows it. This is standard BPMN; I did not find a Camunda 8.10 page dedicated to plain sequence flows, so only the behaviours below come from the docs.
- A process can have at most one none start event (besides other start event types) and any number of none end events.
- When a token enters a none end event, that execution path ends. If an activity has no outgoing flow, it behaves as if it were connected to a none end event.
- A none start event is needed to start a process through a public form. This model has one, so that option stays open.

## Questions answered (from the day 1 list)

- **3. How does an instance move from one element to the next?** The token follows a sequence flow when the element it sits on completes. Service tasks complete when their job is completed, user tasks when the task is completed.
- **4. How is a service task activated and completed?** Entering it creates a job with the configured type. A worker that subscribes to that type activates the job and completes it. Failing it uses up a retry.
- Partly answered, to finish on day 7: how a user task is picked up in Tasklist.

## How to open and run it

- Open `bpmn/day03_first_workflow.bpmn` in Camunda Modeler. Click each task and check the properties panel: job type and retries on the service tasks, assignment on the user task.
- Deploying needs a cluster. The 8.10 human task guide describes Camunda 8 Run for a local cluster, but I have not run anything: this day was built and checked without a live cluster. Deploying is day 7, workers are day 9.
- From the repo root: `python tools/validate_bpmn.py` and `pytest -q`. Day 3 adds `tests/test_day03_first_workflow.py`, which checks the flow order, the task definitions and the diagram geometry.

## What was checked and what was not

- Checked: the model passes the structural validator, the new tests pass, and bpmn-js 18.33.1 imports it without warnings in headless Chromium and draws the picture above. bpmn-js is the library Camunda Modeler's canvas is built on, but it is not Camunda Modeler.
- Not verified: opening it in Camunda Modeler itself, and anything that needs a cluster (deployment, jobs, Tasklist).
- Not verified: the model has no `modeler:executionPlatform` attributes. I did not find the right value for 8.10 in the docs, and the one example I saw was for 8.8, so I left it out rather than guess. Modeler may ask which platform the diagram targets.
- Not verified: whether a user task without a linked form can be completed in Tasklist. The guide I read links a form. Forms are covered later; for now the task has none.
- No build was used. The 8.10 docs mention alpha builds (for example 8.10.0-alpha2 for Camunda 8 Run), so when I deploy on day 7 I will record which build it is.

## Sources

Read on 2026-11-30 (Asia/Kolkata), docs version 8.10.

- [Service tasks](https://docs.camunda.io/docs/components/modeler/bpmn/service-tasks/)
- [User tasks](https://docs.camunda.io/docs/components/modeler/bpmn/user-tasks/)
- [None events](https://docs.camunda.io/docs/components/modeler/bpmn/none-events/)
- [BPMN coverage](https://docs.camunda.io/docs/components/modeler/bpmn/bpmn-coverage/)
- [Get started with human task orchestration](https://docs.camunda.io/docs/guides/orchestrate-human-tasks/)
