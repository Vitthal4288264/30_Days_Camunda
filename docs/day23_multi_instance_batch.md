# Day 23: multi-instance activities: a batch of 100 customer verifications

**Plan topic:** multi-instance activities, sequential vs parallel, completion conditions.
**Assignment:** process 100 customer verification requests.
**Models:** `bpmn/day23_batch_customer_verification.bpmn` (process id `batch-customer-verification`, parallel) and `bpmn/day23_batch_verification_fail_fast.bpmn` (process id `batch-verification-fail-fast`, sequential with a completion condition). **Input generator:** `tools/generate_verification_batch.py`.

**Docs read:** the pages under Sources, read on 2026-12-20 (Asia/Kolkata). Each one begins with "Version: 8.10". Nothing was deployed, so no build is targeted; I did not check which patch or alpha build the 8.10 pages track.

**Verification, plainly:**

- Both models pass the repo's structural validator, which learned a multi-instance rule group today (see below). 96 tests in the two new day 23 test files pass, 11 more were added or split in older test files (8 for the FEEL stand-in, 3 for the snapshot checks of days 6, 7 and 22), and the whole suite is 746 tests. The same tests run from inside the `Day-23` folder (76 pass, one skips itself because the Java source is not there).
- Both models import into `bpmn-moddle` 10.4.0 with `zeebe-bpmn-moddle` 2.1.0 without warnings, and the loop settings read back as real Zeebe properties (`inputCollection`, `inputElement`, `outputCollection`, `outputElement`) with the completion condition on the sequential one. They render in bpmn-js 18.33.1 without warnings (the pictures below show the parallel and the sequential marker). That is not Camunda Modeler.
- **Nothing was run against a Camunda cluster.** What the engine does is taken from the docs pages, or marked as my reading. The tests contain a stand-in walk through the multi-instance body; it follows the pages and the models' own settings, and it is not the engine.
- The FEEL in the models (a context literal, a filter with `item`, `count`) was checked against the 8.10 FEEL pages for syntax and run in the repo's FEEL stand-in, which grew for this. It was not run in Camunda's FEEL engine.

## What I built

A batch of customer registrations arrives as one process instance. Every customer is checked by the same `validate-customer` job the day 9 (Java) and day 16 (Python) workers already serve, and the batch ends one of two ways.

![The parallel batch model rendered with bpmn-js](diagrams/day23_batch_customer_verification.png)

The task has three vertical lines at the bottom: parallel, the default. Below, the sequential twin, three horizontal lines.

![The fail-fast batch model rendered with bpmn-js](diagrams/day23_batch_verification_fail_fast.png)

| | `batch-customer-verification` | `batch-verification-fail-fast` |
|---|---|---|
| Mode | parallel (default): all instances exist at once | sequential: one at a time |
| Completion condition | none: every customer is checked | `= verdict.valid != true`: stop at the first customer that is not confirmed valid |
| Use it when | a rejection says nothing about the next customer | a bad customer means the whole file is suspect, so work after it is wasted |
| Ends | "Batch fully verified" or "Batch needs review" | "Batch fully verified" or "Batch stopped for review" |

Both models loop with the same settings: `inputCollection = requests`, `inputElement = request`, `outputCollection = results`, `outputElement = verdict`.

## How multi-instance works, as I read the 8.10 page

- A multi-instance activity is an activity run once per element of a collection. In the engine it is two things: a **body** that holds all the instances, and the **inner activity** each instance runs. The activity is left when the body completes.
- **Parallel** (the default) creates every instance when the body is activated; they run independently. **Sequential** creates the next instance when the previous one completes.
- `inputCollection` is a FEEL expression evaluated when the body activates. It has to give a list. An **empty** list completes the body at once with no instances, as if the activity were skipped. `inputElement` names a **local** variable that holds the current element.
- `outputCollection` is a variable of the body, updated as instances complete and handed to the parent scope when the body completes (an empty list for an empty input). `outputElement` is evaluated for each finished instance and put into the collection **at the index of its input element**, so the order matches the input even in parallel. If nothing updated the output element variable, `null` goes in.
- If `outputElement` only reads a variable (as `= verdict` does), that variable is created as a **local variable of the instance**. Something has to update it: a worker's result, or an output mapping.
- `loopCounter` is a local variable, counting from 1. It and the input element are engine-managed: use them inside an instance, not in output mappings.
- An **interrupting boundary event** on the activity terminates the body and every active instance, and the output collection is **not** handed on (no partial output). A non-interrupting one leaves the instances alone.
- A **completion condition** is a boolean expression evaluated each time an instance completes. When it is true, the instances still active are terminated and the body completes. Four properties are visible to it, not as variables: `numberOfInstances`, `numberOfActiveInstances`, `numberOfCompletedInstances` and `numberOfTerminatedInstances`; they win over a process variable of the same name.
- **A trap the page spells out:** in a sequential loop `numberOfInstances` is the number of the *current* instance, because instances are created one at a time. So `numberOfCompletedInstances / numberOfInstances >= 0.5` is already true after the first one. Compare with `count(<the collection>)` instead.

## Design choices worth remembering

**A service task, not a call activity.** The assignment says "verification requests", and day 22 made a reusable `customer-validation` process, so a call activity was the obvious first thought. But a call activity starts a **child process instance** per element: 100 requests would mean 100 extra instances. The same job type on one service task needs only 100 jobs and keeps the Java and Python workers unchanged. The page also uses a call activity as its warning example (the child's variables are merged into the caller and overwrite each other), which is the extra care I would have needed. For a customer check that is one job, the task is enough; for a verification with several steps of its own, I would move to the call activity and write an output mapping like the one on the page.

**One local variable in, one local variable out, nothing in between.** In a parallel loop, anything a worker returns lands, by default, in the process instance scope that all instances share, so a hundred instances overwrite `customerValid` and `customerValidationErrors` as fast as they finish. Two mappings on the task prevent that:

| Mapping | Source | Target | Why |
|---|---|---|---|
| input | `= request.customer` | `customer` | A local variable per instance, the name the workers read (the Java worker fetches only `customer`) |
| output | `= {customerId: customer.customerId, valid: customerValid, errors: customerValidationErrors}` | `verdict` | The only variable that leaves the task, and it is the output element variable of the loop |

The variables page says that with output mappings the job result is first set as local variables of the task's scope, the mappings run, and only the mapped variables are merged into the parent. That is why `customer` (a local from the input mapping) can be read in the output mapping. The `verdict` target is the output element variable, so the update lands in the instance, then in `results`. This is the same pattern as the page's call activity example (`= output` as the output element, a mapping into `output`). The test suite takes the output mapping away on purpose and shows the failure: `results` is all `null` and the process scope holds the variables of whichever instance finished last.

**The verdict holds an id, a flag and messages.** Not the e-mail address or the name. The error messages of the validator name the field and never repeat its value (a day 9 rule), so `results` carries no personal data beyond the id.

**The gateway:** `= count(results[item.valid != true]) = 0` ("Yes" flow), with a default flow for everything else. It asks "is anything not confirmed valid?" rather than "is anything false?", so an entry that is `null` (an instance that never finished) counts as not verified. Three more things about it:

- An **empty batch** passes: no instances, an empty collection, nothing unverified. Whether an empty batch should count as verified is a business question; the walk in the tests records today's answer.
- On the fail-fast model, **I do not know what the output collection holds** for instances that were terminated or never created when the completion condition fired. The page says only that unfinished entries are `null` when not updated. The gateway gives the same answer whether the collection has `null`s there or is simply shorter (both are tested), so it does not depend on the answer.
- I read the output element variable (`verdict`) as visible inside the completion condition, because the page's own example does the same (`= result.isSuccessful` with `outputElement = result`). The collection itself I did **not** use in the condition: the page does not say it is visible there.

**Why fail-fast is sequential.** A completion condition can also be put on a parallel loop, but then all 100 jobs exist before the first answer comes back, so stopping saves nothing already started. With a sequential loop the jobs after the first rejection are never created.

## Job types and variables

| Job type | Element | Worker today |
|---|---|---|
| `validate-customer` | Validate customer, in both models | Java (day 9, 10) and Python (day 16), unchanged |

| Variable | Set by | Used by |
|---|---|---|
| `batchId` | the client, at start | nothing yet; it identifies the batch in Operate |
| `requests` (list of `{requestId, customer}`) | the client, at start | the loop's `inputCollection` |
| `request` | the engine, per instance, local | the input mapping |
| `customer` | input mapping, per instance, local | the worker (`validate-customer`), the output mapping |
| `customerValid`, `customerValidationErrors` | the worker, in the task's local scope | the output mapping only |
| `verdict` | output mapping, per instance, local | the output element |
| `results` (list of `{customerId, valid, errors}`, same order as `requests`) | the engine, at body completion | the gateway |

## How the worker copes with 100 jobs at once

In the parallel model the cluster has 100 `validate-customer` jobs as soon as the batch starts. The Java worker of day 9 holds at most 10 at a time (`MAX_JOBS_ACTIVE` in its source) with a 30 second job timeout, so the others wait for it to ask for more; the sizing rule from the day 13 notes (`max-jobs-active` below threads times timeout over handler duration) holds with a wide margin for a handler that only checks a few strings. I have not run it, and I did not read what the docs say about how the engine paces the creation of a large number of parallel instances; the multi-instance page says only that all are created when the body activates.

## The input generator

`tools/generate_verification_batch.py` writes the variables of a new batch, standard library only:

```bash
python tools/generate_verification_batch.py --output batch.json --expected expected.json
```

- 100 requests by default (`--count`), 15 of them with a defect (`--rejected`, default 15 percent), the same bytes for the same `--seed` (default 23). Seven kinds of defect are dealt out in turn, so a batch with 15 rejections holds all of them: a missing e-mail, a malformed e-mail, a lower case country, an unknown country, a blank name, a numeric id, and a missing e-mail together with an empty country.
- `--expected` writes which requests the workers should reject and with which messages. A test checks that list for several batch shapes against the day 16 Python rules, which were compared with the real Java class on day 16, so the generator and both workers agree.
- `--count 0` gives an empty batch, to see the empty collection. `--rejected 0` gives a clean one.
- The batch is about 20 KB. The 8.10 variables page says a process instance payload is limited to 4 MB, about 1.5 MB is a safe size for a command that carries variables (starting an instance is one), and 1 MB or less is the target. `--max-bytes` (default 1,000,000) stops the script with an error before it writes anything bigger. At about 200 bytes a request, that is a few thousand requests per instance, after which a batch should be split.
- All people are invented and every address ends in `example.com`.

## What the validator learned

`tools/validate_bpmn.py` knew nothing about the marker. New rules, each with a small broken model in `tests/test_day23_batch_verification.py`:

- Only **activities** carry the marker (the page excludes events that are job-worker based, such as intermediate throw events).
- A `zeebe:loopCharacteristics` with an `inputCollection` is required, and it is an expression (starts with `=`).
- `inputElement` and `outputCollection` are legal variable names, and neither is `loopCounter`.
- `outputElement` is an expression, and `outputCollection` and `outputElement` come as a pair (my reading of "defining the outputCollection and the outputElement expression").
- `isSequential` is `true` or `false`; a `completionCondition` is an expression.
- A sequential loop whose completion condition divides by `numberOfInstances` is reported, because of the trap above.

## How to open and run it

- Open the two `.bpmn` files in Camunda Modeler. Click the task and look at the loop settings and the two mappings.
- Without a cluster, from the repo root: `python tools/validate_bpmn.py`, `pytest -q`, and `python tools/camunda_ops.py deploy --dry-run bpmn/day23_batch_customer_verification.bpmn bpmn/day23_batch_verification_fail_fast.bpmn` (the dry run sends nothing).
- With a local cluster (**documented, not executed**): generate a batch, deploy the two models (they do not need the day 9 model, only its job type), start the worker of day 9, 10 or 16, then start an instance. `POST /process-instances` of the Orchestration Cluster REST API starts an instance of the latest version of a process id, and the repo's `start` command does that.

  ```bash
  python tools/generate_verification_batch.py --output batch.json --expected expected.json
  python tools/camunda_ops.py deploy bpmn/day23_batch_customer_verification.bpmn bpmn/day23_batch_verification_fail_fast.bpmn
  python tools/camunda_ops.py start --process-id batch-customer-verification --variables @batch.json
  ```

  When the instance ends, `results` should hold 100 verdicts in the order of `requests`, with the rejected requests listed in `expected.json`. Then try `--process-id batch-verification-fail-fast` with the same file and see how few jobs run.
- Credentials for a secured cluster come from environment variables, see `.env.example`.

## What I learned

- A multi-instance activity is a container plus a repeated inner activity. The container is where the output collects, and it is the thing a boundary event or a completion condition ends.
- In parallel, the shared variable scope is the danger. Local variables per instance (input mapping) and one mapped result per instance (output mapping into the output element variable) keep it clean. The default of "everything the worker returns goes into the instance" is wrong for a loop.
- The output collection keeps the order of the input, however the instances finish. I can rely on `results[i]` belonging to `requests[i]` for a clean run.
- A sequential loop is not just a slower parallel loop: it is the only one where a completion condition saves work, and its `numberOfInstances` means something different.
- An interrupting boundary event on the loop throws the partial output away. If a timer must guard a long batch, a non-interrupting event or a different shape is needed.

## Questions answered

- **Sequential or parallel?** Parallel when the elements are independent and speed matters; sequential when the order matters, when later elements depend on earlier ones, or when stopping early should save the remaining work.
- **How do I loop `n` times without a collection?** `for i in 1..n return i` as the input collection (a tip on the page).
- **What does the output collection look like?** A list at the output element's value, in the order of the input; `null` for an instance that did not update the output element variable; empty for an empty input.
- **What if the input is empty?** The body completes at once and nothing runs.
- **When does a completion condition run?** Each time an instance completes. When true, the active ones are terminated and the loop is left.
- **Why not `numberOfCompletedInstances / numberOfInstances` on a sequential loop?** It is `1 / 1` after the first instance.

## What was checked and what was not

- **Checked:** the structural validator on all models; the tests of this day (the new rules with broken models, the structure and mappings of both models, the generator, and the stand-in walk); a mutation check by hand, below; the generator's expectations against the day 16 Python rules; both pictures looked at.
- **Mutation check:** I broke the models four ways and the validator once: removed the output mapping, made the parallel loop sequential, changed the `outputElement` so it no longer matches the mapping target, changed the gateway to `count(results) = 0`, and switched off the sequential ratio rule. Each time at least two tests failed (6, 3, 4, 2 and 2), and I restored the files after.
- **Not verified, needs a cluster:** deploying the models; 100 jobs being created at once for the parallel model, and how the worker takes them; the output mapping updating the **local** `verdict` of the instance (my reading, built on the page's call activity example); the output collection ordering and null filling in the real engine; the completion condition seeing `verdict`; what the output collection holds for the instances a completion condition ended (not on the page); an incident in one instance while the others finish (not on the page I read; the day 7 and day 12 notes cover incidents in general); the FEEL expressions in feel-scala (only syntax checked against the FEEL pages, plus the stand-in); opening the models in Camunda Modeler.
- **Not used, deliberately:** execution listeners with the `beforeAll` event of a multi-instance body, which the page lists; a boundary event on the loop; a call activity inside the loop; the `awaitCompletion` option of the create instance operation (a 100-job batch is not a request to wait for).
- **Changed from earlier days:** the FEEL stand-in `tools/feel_subset.py` grew (list and context literals, filters with `item`, a literal index, `count`), and the snapshot tests of days 6, 7 and 22 no longer demand byte-identical copies of `feel_subset.py` and `validate_bpmn.py`. Each snapshot keeps the copy it had, and the tests now check that the old copy still loads and gives the same answers on what that day used it for. Two examples in the FEEL stand-in's "syntax outside the slice" test (a list literal and a context literal) were in the slice now, and I replaced them with one example that is still outside it.

## Sources

Read on 2026-12-20 (Asia/Kolkata), docs version 8.10.

- [Multi-instance](https://docs.camunda.io/docs/components/modeler/bpmn/multi-instance/)
- [Variables (scopes, mappings, size limit)](https://docs.camunda.io/docs/components/concepts/variables/)
- [Create process instance](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-process-instance/)
- [FEEL data types](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-data-types/)
- [FEEL list expressions](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-list-expressions/)
- [FEEL list functions (`count`)](https://docs.camunda.io/docs/components/modeler/feel/builtin-functions/feel-built-in-functions-list/)
