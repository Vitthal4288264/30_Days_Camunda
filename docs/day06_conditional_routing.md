# Day 6: variables, mappings and conditional routing

**Plan topic:** process variables, expressions, FEEL, input/output mappings.
**Assignment:** implement conditional routing.
**Model:** `bpmn/day06_conditional_routing.bpmn` (process id `conditional-routing`)
**Notes:** the FEEL reference I wrote for myself is in [day06_feel_notes.md](day06_feel_notes.md).

**Docs read:** the pages under Sources, all marked version 8.10 on docs.camunda.io, read on 2026-12-03 (Asia/Kolkata). Nothing was deployed, so no build is targeted. The pages call 8.10 the latest docs version; I did not check which patch or alpha build they track.

## What I built

A loan application arrives with a few facts about the applicant. The instance asks a worker for a credit score, turns the score into a risk band, and then a single exclusive gateway sends the application down one of four routes: decline, senior review, automatic approval, or a standard review.

![The conditional routing model rendered with bpmn-js](diagrams/day06_conditional_routing.png)

Day 4's loan approval used gateways to split and join work. Today's model is about **data**: what the conditions read, where those variables come from, and what happens when one is missing. It is meant to be folded into the week 1 loan approval model on day 7.

## The routing rules

The gateway has three conditional flows and a default flow. The docs say conditions are evaluated in BPMN XML order and the first one that is fulfilled is taken, so the **order is the priority**. If none is fulfilled the instance takes the **default flow**, which carries no condition. If none is fulfilled and there were no default, the docs say an incident is raised.

| Priority | Flow label | Goes to | Condition |
|---------:|------------|---------|-----------|
| 1 | Risk high | Send decline notice | `= riskBand = "high"` |
| 2 | Needs senior review | Senior underwriter review | `= riskBand = "unknown" or application.employmentType = "self-employed" or not(is defined(application.loanAmount)) or application.loanAmount > 25000` |
| 3 | Low risk, small loan | Send approval notice | `= riskBand = "low" and is defined(application.loanAmount) and application.loanAmount <= 10000` |
| default | Otherwise | Underwriter review | none |

What each route means in plain words:

- **Decline** when the band is high, whatever else is known. A decline does not wait for the rest of the data.
- **Senior review** when the score is missing or not a number (band `unknown`), when the applicant is self-employed, when the loan amount is missing, or when it is above 25000.
- **Automatic approval** only for low risk, a known amount and 10000 or less. Priority 2 is checked first on purpose, so a self-employed applicant with low risk and a small loan still gets a person.
- **Standard review** for everything else: medium risk up to 25000, or low risk between 10000 and 25000.

## Elements and job types

| Element | Type | Detail |
|---------|------|--------|
| Application received | none start event | Expects `applicationId` and `application`, see the contract below |
| Check credit score | service task | job type `check-credit-score`, three input mappings, two output mappings |
| Classify risk | script task | `zeebe:script` with a FEEL expression, result in `riskBand`. The engine evaluates it itself, no worker |
| Which route? | exclusive gateway | default flow is Otherwise |
| Send decline notice | service task | job type `send-decline-notice`, three input mappings |
| Senior underwriter review | Camunda user task | `candidateGroups` `senior-underwriters` |
| Underwriter review | Camunda user task | `candidateGroups` `underwriters` |
| Send approval notice | service task | job type `send-approval-notice`, two input mappings |
| Declined, Senior review done, Review done, Approved automatically | none end events | four outcomes, so history shows which route an instance took |

## The variable contract

| Variable | Type | Comes from | Used by |
|----------|------|------------|---------|
| `applicationId` | string | start of the instance | input mapping of Check credit score |
| `application` | context: `applicantName` (string), `loanAmount` (number), `employmentType` (string) | start of the instance | the mappings of all three service tasks, the gateway conditions |
| `creditScore` | number | output mapping of Check credit score | Classify risk |
| `creditBureau` | string | output mapping of Check credit score | nothing yet, kept for the audit trail |
| `riskBand` | `"low"`, `"medium"`, `"high"` or `"unknown"` | result of Classify risk | the gateway |

A start payload and the job result I designed the worker to return, as plain JSON. These are data, not API calls: starting an instance is day 7 and the worker is day 9.

```json
{ "applicationId": "A-1001",
  "application": { "applicantName": "Ada", "loanAmount": 8000, "employmentType": "employed" } }
```

```json
{ "creditReport": { "score": 720, "bureau": "ExampleBureau", "reportDate": "2026-12-03" } }
```

## Mappings, one by one

Every mapping has a `source` (a FEEL expression, or a static value) and a `target` (where the value goes). Mappings run in the order written. The XML is `zeebe:ioMapping` with `zeebe:input` and `zeebe:output` children.

**Check credit score, inputs.** These create **local** variables in the task's own scope. The worker sees them next to everything visible from above, and they disappear when the task completes.

| Source | Target | Why |
|--------|--------|-----|
| `=application.applicantName` | `applicant` | a flat name for the worker |
| `=application.loanAmount` | `amount` | same |
| `=applicationId` | `reference` | the name the credit bureau would call it |

**Check credit score, outputs.** The worker returns a whole `creditReport` context. With an output mapping defined, only the mapped variables are merged into the process instance. Without one, all of `creditReport` would be merged.

| Source | Target |
|--------|--------|
| `=creditReport.score` | `creditScore` |
| `=creditReport.bureau` | `creditBureau` |

So `creditReport` itself and its `reportDate` never become process variables. That keeps the instance small and the conditions free of nested lookups.

**Send decline notice, inputs.** The second mapping reads the target of the first, because mappings run in order. The third is a literal.

| Source | Target |
|--------|--------|
| `=application.applicantName` | `applicant` |
| `="Dear " + applicant + ","` | `salutation` |
| `="credit risk too high"` | `reason` |

**Send approval notice, inputs:** `=application.applicantName` to `applicant` and `=application.loanAmount` to `amount`.

**Classify risk.** A script task with `zeebe:script`, the expression below, and `resultVariable="riskBand"`. With no output mapping, the result is merged into the process instance.

```feel
= if creditScore instance of number
  then (if creditScore >= 700 then "low"
        else if creditScore >= 500 then "medium"
        else "high")
  else "unknown"
```

## Design choices worth remembering

- **Compute, then route.** The score-to-band logic lives in one script task, so the gateway conditions compare a short string instead of repeating thresholds. Changing a threshold touches one place. The cost is one more element and one more variable.
- **A missing score must not turn into a decline.** In FEEL a missing variable is `null`, and comparing `null` with a number gives `null`, not `false`. In the script, `null >= 700` is `null`, and an `if` whose condition is not true takes the `else` branch. A chain of plain comparisons would have fallen all the way down to `"high"`. So the script first asks `instance of number`, and anything else is `"unknown"`, which goes to a person. Even if `null instance of number` were `null` instead of `false`, the `else` branch still gives `"unknown"`, so the script does not depend on that detail.
- **Every condition gives true or false, never null.** The docs say a condition that is not true or false creates an incident. The risky terms are `application.loanAmount > 25000` and `<= 10000`, which are `null` when the amount is missing. So each is guarded: `is defined(...)` for the auto-approve rule, and in the senior rule a missing amount is itself a reason for senior review (`not(is defined(...))`), which makes the whole `or` true even though the last term is `null`. Equality against a missing value is safe: the boolean page says comparing `null` with a non-null value gives `false`, so a missing `employmentType` simply is not `"self-employed"`.
- **A wrong type is allowed to raise an incident.** If `loanAmount` arrives as the string `"8000"`, then `"8000" > 25000` is `null` (different types), and the instance should stop with an incident rather than guess a route. That is bad input, and an incident in Operate is the right place to notice it. The test suite checks that this is what my reading of the docs predicts, and that a decline is still decided before the bad amount is looked at.
- **Priority order on purpose.** Senior review is checked before auto-approve. For a low-risk, small loan from a self-employed person both conditions are true, and only the XML order picks senior review. The test says so in plain words. I did not make the conditions mutually exclusive as on day 4, because here the order is the business rule.
- **Local variables get their own names.** `applicant`, `amount`, `reference`, `salutation`, `reason` do not clash with any process variable. The Variables page warns that a local variable blocks later writes of the same name: a job that completes with a variable named like a local one updates the local copy, which is thrown away when the scope exits, and the process instance never sees it.
- **The review tasks have no mappings yet.** Whatever a reviewer submits would be merged by default. What the form should contain is for the week 1 model.

## Questions answered (from the day 1 list)

- **5. How do variables pass between tasks?** Variables live in scopes, and the process instance is the root scope. A completing task merges its result upwards: each variable updates the nearest scope that already has that name, and a new name is created in the root. Input mappings create local variables for an activity. With output mappings, only the mapped variables are merged.
- **From day 4, "what does a condition do when a variable is missing?"** The variable is `null`, comparisons against it give `null` unless it is an equality check against `null`, and a condition that is not true or false creates an incident.
- Still open for day 7: 6 (what happens when a job worker fails) and 7 (how Operate helps with an incident).

## How to open and run it

- Open `bpmn/day06_conditional_routing.bpmn` in Camunda Modeler. Click the credit check task and open its input/output mappings, click the gateway to see its default flow, and click the script task for the expression.
- Deploying needs a cluster, a worker for `check-credit-score` and the two notice job types, and people for the two review tasks. Deploying is day 7, workers day 9. Nothing was run against a live cluster.
- From the repo root: `python tools/validate_bpmn.py` and `pytest -q`.

## What was checked and what was not

- **Checked:** the model passes the structural validator. The validator now also checks that every condition is an expression (starts with `=`), that every mapping has a target whose variable name is legal (no leading digit, whitespace or operator, not a literal or keyword), and that a script task has either a `zeebe:script` with an expression and a result variable, or a job type. Each rule has a test with a small broken model.
- **Checked:** the model parses with `bpmn-moddle` 10.4.0 and the Zeebe schema package `zeebe-bpmn-moddle` 2.0.1 without warnings. `zeebe:input` and `zeebe:output` come back as typed objects with `source` and `target`, and `zeebe:script` with `expression` and `resultVariable`. bpmn-js 18.33.1 imported the model without warnings in headless Chromium and drew the picture above. Neither library is Camunda Modeler, and I did not check that Modeler ships the same versions.
- **Checked, with a caveat:** every expression in the model is parsed and run through a small stand-in in `tools/feel_subset.py` (65 tests on its own, plus the routing table, a totality check over missing, null and numeric amounts, and one application walked through mappings, script and gateway). The stand-in is **not** Camunda's engine, which is feel-scala. It follows the docs pages and raises an error for any syntax it does not know. It checks my reading of the rules, not the engine.
- **Checked, one-off and not in the repo:** I ran the core constructs through `feelin` 8.2.2, a JavaScript FEEL implementation from npm, as a second opinion. It agreed on `and` and `or` with null, `null = null`, `"foo" = null`, `if null then ... else ...` taking the else branch, `null instance of number` being false, `not(null)` being null, and string concatenation. It returned `true` for `"5" < 6`, where the docs say different types give `null`; I followed the docs. It does not implement `is defined()` or `get or else()`, which are Camunda extensions, so those two were not cross-checked.
- **Not verified:** opening the file in Camunda Modeler itself, and anything that needs a cluster: deployment, the engine evaluating these conditions and the script, the incident on a wrong-typed amount, and the gateway taking the first true condition. My tests assume the gateway stops at the first true condition and that a `null` condition raises an incident. The incidents page says the second; I did not find a sentence on whether later conditions are still evaluated after an earlier one is true.
- **Not verified:** that `null instance of number` is `false` in feel-scala. The docs show only `null instance of Any` as false. The script is written so that it does not matter, as described above.
- **Not verified:** the 8.10 pages I read show the XML for `zeebe:input` (call activities page) and for `zeebe:script` (script tasks page), but I found no 8.10 page with an example of `zeebe:output`. I took the element name and its `source` and `target` attributes from the Zeebe schema package, not from the docs. I also followed the docs' examples in writing `source="=application.loanAmount"` without a space after the equals sign; conditions are written with a space as in the exclusive gateway page. Both forms are the same expression.
- **Not verified:** the model has no `modeler:executionPlatform` attributes, for the reason given on day 3.
- **Not used today:** no Java, so Maven was not needed. For day 8: a plain request to Maven Central was refused from this environment, so dependency downloads there may not work.

## Sources

Read on 2026-12-03 (Asia/Kolkata), docs version 8.10.

- [Variables](https://docs.camunda.io/docs/components/concepts/variables/)
- [Expressions](https://docs.camunda.io/docs/components/concepts/expressions/)
- [Exclusive gateways](https://docs.camunda.io/docs/components/modeler/bpmn/exclusive-gateways/)
- [Service tasks](https://docs.camunda.io/docs/components/modeler/bpmn/service-tasks/)
- [Script tasks](https://docs.camunda.io/docs/components/modeler/bpmn/script-tasks/)
- [Business rule tasks](https://docs.camunda.io/docs/components/modeler/bpmn/business-rule-tasks/)
- [Multi-instance](https://docs.camunda.io/docs/components/modeler/bpmn/multi-instance/)
- [Call activities](https://docs.camunda.io/docs/components/modeler/bpmn/call-activities/)
- [Incidents](https://docs.camunda.io/docs/components/concepts/incidents/)
- [FEEL: data types](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-data-types/)
- [FEEL: boolean expressions](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-boolean-expressions/)
- [FEEL: variables](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-variables/)
- [FEEL: control flow](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-control-flow/)
- [FEEL: expressions introduction](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-expressions-introduction/)
- [FEEL: boolean functions](https://docs.camunda.io/docs/components/modeler/feel/builtin-functions/feel-built-in-functions-boolean/)
