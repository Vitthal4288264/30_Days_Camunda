# Day 25: DMN decision tables, advanced FEEL and business rules: a credit eligibility engine

**Plan topic:** DMN decision tables, advanced FEEL, business rules.
**Assignment:** build a dynamic credit eligibility engine. **Committed:** a `.dmn` decision table and tests of the rules.
**Models:** `bpmn/day25_credit_eligibility.dmn` (definitions id `creditEligibility`) and `bpmn/day25_credit_check.bpmn` (process id `credit-check`, calls the decision). **Scripts:** `tools/dmn_subset.py`, `tools/validate_dmn.py`, `tools/evaluate_decision.py`, sample applications in `tools/credit_applications.json`.

**Docs read:** the pages under Sources, read on 2026-12-22 (Asia/Kolkata). Each one begins with "Version: 8.10". Nothing was deployed, so no build is targeted; I did not check which patch or alpha build the 8.10 pages track.

**The numbers in the model are made up.** The score bands, the 36 and 43 percent debt limits, the 50,000 and 100,000 amounts and the minimum age are values I chose to have something to test. They are not lending policy, and a real credit decision engine needs legal and fairness review that this exercise does not attempt.

**Verification, plainly:**

- The decision model passes the repo's new DMN validator, `tools/validate_dmn.py`, and the process passes the BPMN validator, which learned a rule group for business rule tasks today. 210 tests in `tests/test_day25_credit_eligibility.py` pass, 30 more in `tests/test_day25_repo.py` check the notes, the pictures and the snapshot, 5 new tests cover floor, min and max in the FEEL stand-in, 10 cover the business rule task rules, 2 new tests in the day 23 and day 24 repo tests (explained at the end) replace a byte comparison, and the whole suite is 1,119 tests. The same 210 run from inside the `Day-25` folder.
- The decision model imports into `dmn-moddle` 12.3.0 without warnings (five decisions, three tables with 5, 12 and 5 rules, two literal expressions, 29 diagram elements), and the process imports into `bpmn-moddle` 10.4.0 with `zeebe-bpmn-moddle` 2.1.0 without warnings, where the called decision reads back as a real Zeebe property. Both render without warnings, the decision model in dmn-js 18.2.0 and the process in bpmn-js 18.33.1 (the pictures below). That is not Camunda Modeler.
- **Nothing was run against a Camunda cluster, and the decisions were not run in Camunda's decision engine.** They were run in `tools/dmn_subset.py`, a small stand-in written for this repo from the 8.10 pages. It is not Camunda's engine; where the pages are silent it says so and I marked the choice "my reading" below. A passing test shows that the rules do what these notes say, not that a cluster agrees.
- The REST script was run with `--dry-run`, with a fake client, and against a fake HTTP server on the loopback interface. That shows what it sends and says nothing about how a cluster answers.
- The FEEL in the decisions (`if then else`, intervals, `not(...)`, `?`, `min`, `floor`, `count`, a context literal) was run in the stand-in, not in Camunda's FEEL engine. The stand-in does arithmetic with binary floating point, where the docs say a FEEL number is a Java `BigDecimal`. The tests stay away from sums that differ between the two, and the boundary cases (0.36 and 0.43 exactly) are checked with whole-number inputs; I did not prove they agree to the last digit in the real engine.

## What I built

A person applies for credit. The process asks one decision for an offer and routes on the answer.

![The decision requirements diagram rendered with dmn-js](diagrams/day25_credit_eligibility_drd.png)

| Decision | Kind | Hit policy | Reads | Gives |
|---|---|---|---|---|
| `riskBand` | decision table, 5 rules | UNIQUE | `creditScore` | `"A"`, `"B"`, `"C"`, `"D"` or `"INVALID"` |
| `debtToIncome` | literal expression | none | `annualIncome`, `monthlyDebtPayments` | yearly debt payments divided by income, or null when income is missing or not above 0 |
| `eligibility` | decision table, 12 rules | FIRST | `age`, `annualIncome`, `requestedAmount`, `hasRecentDefault`, `riskBand`, `debtToIncome` | a context with `decision` (`APPROVE`, `REFER`, `REJECT`) and `reason` |
| `reviewFlags` | decision table, 5 rules | COLLECT | `employmentStatus`, `requestedAmount`, `annualIncome` | a list of things a person should look at, possibly empty |
| `creditOffer` | literal expression | none | `eligibility`, `riskBand`, `reviewFlags`, `requestedAmount`, `annualIncome` | the context the process reads: `decision`, `reason`, `amount`, `needsReview`, `reviewFlags` |

The seven rounded shapes in the picture are input data elements. Their ids are the variable names the decisions read, so a process starts the decision with exactly those variables.

### Bands

| Score | Band |
|---|---|
| 750 to 850 | A |
| 680 up to, not including, 750 | B |
| 620 up to 680 | C |
| 300 up to 620 | D |
| below 300 or above 850 | `INVALID` (a data error, not a bad score) |

### The eligibility table

![The eligibility decision table rendered with dmn-js](diagrams/day25_eligibility_table.png)

The rules are read from the top and the first one that fits wins (FIRST). Rules 1 to 5 are hard stops (under 18, no income, nothing asked for, a recent default, band D), rule 6 sends a score off the scale to a person, rule 7 does the same when the debt ratio is null, rule 8 rejects a ratio above 0.43, and **rule 9 is the only approval**: an adult with an income, a positive request, no recent default, band A or B and a ratio of 0.36 or less. Rules 10 and 11 send band C and a ratio between 0.36 and 0.43 to a person, and rule 12, with every entry empty, sends everything else to a person.

The reasons are `UNDER_AGE`, `NO_INCOME`, `INVALID_AMOUNT`, `RECENT_DEFAULT`, `RISK_BAND_D` and `DEBT_TOO_HIGH` for the rejections, `INVALID_SCORE`, `RATIO_UNKNOWN`, `RISK_BAND_C`, `DEBT_NEAR_LIMIT` and `NO_RULE_APPROVED` for the referrals, and `WITHIN_POLICY` for the approval. Each rule also has a one-line description, which the Modeler shows as an annotation.

### The review flags

`reviewFlags` is independent of the decision. A self-employed applicant gets `INCOME_PROOF`; an unemployed or student applicant gets `INCOME_SOURCE_CHECK`; a status that is not one of the five known ones, or is missing, gets `UNKNOWN_EMPLOYMENT` (a rule with `not(...)`); a request above half of the yearly income gets `LARGE_REQUEST`; and a request above 50,000 gets `HIGH_AMOUNT`. Several can apply at once, and a clean applicant gets an empty list.

### The offer

`creditOffer` turns the three results into one value. When the decision is `APPROVE`, the amount is the smallest of the request, a share of the yearly income (half for band A, 30 percent otherwise) and 100,000, rounded down to whole hundreds. Anything else gets an amount of 0. `needsReview` is true when there is at least one review flag or when the decision is `REFER`. The expression is a short `if ... then { ... } else { ... }` with a context literal in each branch.

### The process

![The credit check process rendered with bpmn-js](diagrams/day25_credit_check.png)

A business rule task, "Decide eligibility", calls `creditOffer` and stores the result in the process variable `offer`. An exclusive gateway then looks at it: `= offer.decision = "REJECT"` sends a rejection, `= offer.decision = "APPROVE" and offer.needsReview = false` sends the offer, and the **default flow** goes to a user task "Review application" for the group `credit-underwriters`. A refer, an approval with flags and a result that is missing or odd all end up with a person, because they take the default flow.

## How I read the 8.10 DMN pages

- **Hit policies.** 8.10 supports UNIQUE (the default), ANY, FIRST, RULE ORDER and COLLECT. UNIQUE fails the evaluation, which is an incident in a process, when two rules are satisfied. ANY allows several rules when their outputs are equal. FIRST takes the first satisfied rule in table order. RULE ORDER and COLLECT return a list; COLLECT says the list comes in no promised order, and it alone can aggregate with SUM, MIN, MAX or COUNT, with one output. PRIORITY and OUTPUT ORDER are not listed, and the validator refuses them.
- **Input entries are unary tests.** An empty entry or `-` always fits. A comparison (`< 18`) uses the input as the left side, an interval (`[620..680)`, `]a..b[`) has open or closed ends, `a, b` is "any of", `not(...)` negates, and a test with the special variable `?` can be any boolean expression about the input. A rule fits only when the test gives `true`, so a test on a null or on a value of the wrong type (which gives null) does not fit.
- **Names.** A decision id may use letters, digits and `_`, no dash or space: the page says a dashed id cannot be read by a decision that requires it, nor by a business rule task's result. A required decision is read by its id (with several outputs, as a context); a literal expression is read by its variable's name, and the page recommends giving it the decision's id. A decision with several outputs needs unique output names. The validator checks all of this, and it is why the ids here are camelCase, not `credit-offer`.
- **Types.** An input expression or an output has an optional `typeRef` from a short list (number, string, boolean, time, date, dateTime, durations and `Any`). The page says the value is checked against it; it does not say which conversions happen. The stand-in is strict for number, string and boolean (null passes): **my reading**.
- **Input data** elements have no execution meaning. They document the variables a decision expects, and the picture is how people read the model.
- **Business rule task.** `zeebe:calledDecision` with `decisionId`, a `resultVariable` (a fixed name) and a `bindingType` (`latest`, which is the default, `deployment` or `versionTag`). The decision's result lands in that variable. A job worker is the other way to implement the task (`zeebe:taskDefinition`); the validator wants one of the two. A failed evaluation is an incident.
- **REST.** `POST /decision-definitions/evaluation` takes a decision id (or key), variables and a tenant, and answers with the output (as a JSON string), the decisions that were evaluated with their matched rules, and a failed decision id and message. It needs the `DECISION_DEFINITION` `CREATE_DECISION_INSTANCE` permission when authorization is on. The deployment endpoint takes BPMN and DMN together.

## Design choices worth remembering

**Approval is a rule, not a leftover.** The easy way to write this table is to reject or refer the bad cases and let the rest through. Then a missing input falls through every rejection and is approved. Here rule 9 asks for every condition outright, so a null in any column makes it unsatisfied, and rule 12 hands what is left to a person. The tests delete each of the six numeric and boolean inputs in turn and the answer is never `APPROVE`. A missing `employmentStatus` does not block anything; it adds the flag `UNKNOWN_EMPLOYMENT`.

**Order is the policy.** With FIRST, which hard stop is named for an applicant who fails three of them depends on the rows, so the tests pin pairs of cases (an under-age applicant with a default is `UNDER_AGE`; an invalid score with a ratio above 0.43 is a referral, not a rejection, because a data error should be looked at before a number computed from other data rejects anyone). I used FIRST here and UNIQUE for the bands because they ask different things of the table: bands are a partition, and an overlap should break loudly; the eligibility rules overlap by design, and the order settles it.

**UNIQUE for the bands, and the tests sweep it.** Every whole score from -20 to 1020 and every tenth between 290 and 310 matches exactly one band rule. The edges are checked one by one (299 `INVALID`, 300 `D`, 620 `C`, 680 `B`, 750 `A`, 850 `A`, 851 `INVALID`). In the mutation check below, closing one end of a range makes the sweep fail.

**A null ratio is its own rule.** The ratio is null when the income is missing or not above 0 (and in the stand-in, when a payment is missing). `> 0.43` on a null does not fit, so without rule 7 the ratio rules would be skipped silently. Rule 7 makes the null visible with its own reason, `RATIO_UNKNOWN`. Whether the real engine gives null for a missing variable, or an error, is **not verified**; the expression guards the income itself so a division by zero never happens.

**COLLECT for the review flags, and nobody relies on the order.** The flags are independent: any number of them may apply. The page promises no order, so the tests compare sorted lists and the process only asks whether the list is empty. A clean applicant gets an empty list, not null.

**One result variable with a context in it.** The process reads `offer.decision` and `offer.needsReview`. A context is one place for the answer, it travels in one variable, and the gateway never sees the intermediate decisions. The price is that a typo in a key is a null, not an error: a test reads every `offer.xyz` in the gateway conditions and checks the key exists in the output, and another walks the gateway with every sample application, and with a missing or odd offer, to see where each goes.

**The default flow is a person.** If the offer is missing, has an unknown decision, or `needsReview` is null, no condition is true and the default flow goes to "Review application". The unhappy path fails towards a human, which is where I want a credit process to fail.

**`deployment` binding.** The task calls the decision with the binding `deployment`, which I read as "the decision version that was deployed together with this process version", so the two deploy together (`camunda_ops.py deploy` takes both files in one call, and the dry run shows it). `latest` would be simpler and would silently change a running process when the decision is redeployed. I did not verify what happens when the decision was deployed separately.

**Thresholds in the table, not in the process.** Changing a limit is one cell in one table. That is the point of DMN, and a reason a decision is not written as gateway conditions.

## The sample applications

`tools/credit_applications.json` holds 11 named applications, each with the answer I expect. The tests check every one against the stand-in, and `evaluate_decision.py --application tools/credit_applications.json:NAME` sends the same variables to a cluster.

| Name | Answer |
|---|---|
| `solid-employee` | approve 18,000, no flags |
| `top-band-large-request` | approve 40,000, flag `LARGE_REQUEST`, needs review |
| `self-employed` | approve 10,000, flag `INCOME_PROOF`, needs review |
| `under-age`, `no-income`, `recent-default`, `band-d`, `debt-too-high` | reject, with their reasons |
| `invalid-score`, `debt-near-limit`, `band-c` | refer, with their reasons |

## The scripts

- `tools/dmn_subset.py` is the stand-in engine: `load`, `evaluate_decision` and a command line. `python tools/dmn_subset.py bpmn/day25_credit_eligibility.dmn creditOffer --vars-file tools/credit_applications.json:band-c` prints the output and, for every decision, the rule ids that matched. It prints "stand-in evaluation, not Camunda's engine" first and fails with an error, not a guess, for anything outside the slice above.
- `tools/validate_dmn.py` checks a DMN file the way `validate_bpmn.py` checks a BPMN file, with no arguments for every `.dmn` in `bpmn/` and the `Day-*` folders: the namespace, ids, the decision id pattern, table or literal expression (not both), hit policy and aggregation, one output for an aggregator, unique output names, entry counts per rule, empty output entries, the literal expression's variable, the required decisions and inputs, no dependency cycle, and **diagram information** (a shape with bounds for every decision and input data element, an edge with two waypoints for every requirement, nothing dangling), so the file opens in Camunda Modeler with a picture.
- `tools/evaluate_decision.py` posts to the evaluation endpoint through the day 7 client, with `--variables JSON` or `--application FILE:NAME`, `--dry-run` to see the request and send nothing, and exit code 3 when the answer carries a failure message. It prints the output (parsed from its JSON string) and the matched rule ids.
- `tools/validate_bpmn.py` learned **business rule tasks**: a task needs a called decision or a job type, not both and not neither (the second part is my reading: the page presents them as alternatives); a called decision needs a decision id, a `resultVariable` that is a plain variable name, a known binding type, and a version tag when the binding is `versionTag`.
- `tools/feel_subset.py` learned `floor`, `min` and `max` (a list or several arguments; numbers or text, not mixed; a null element gives null: **my reading**).

## How to open and run it

- Open `bpmn/day25_credit_eligibility.dmn` in Camunda Modeler. The picture is the DRD; click a decision to see its table. Open `bpmn/day25_credit_check.bpmn` and click the business rule task.
- Without a cluster, from the repo root:

  ```bash
  python tools/validate_dmn.py
  python tools/validate_bpmn.py
  pytest -q
  python tools/dmn_subset.py bpmn/day25_credit_eligibility.dmn creditOffer --vars-file tools/credit_applications.json:solid-employee
  python tools/evaluate_decision.py creditOffer --application tools/credit_applications.json:solid-employee --dry-run
  python tools/camunda_ops.py deploy --dry-run bpmn/day25_credit_eligibility.dmn bpmn/day25_credit_check.bpmn
  ```

- With a local cluster (**documented, not executed**): deploy both files in one call with `python tools/camunda_ops.py deploy bpmn/day25_credit_eligibility.dmn bpmn/day25_credit_check.bpmn`, evaluate a decision on its own with `python tools/evaluate_decision.py creditOffer --application tools/credit_applications.json:band-c`, start a `credit-check` instance with the same variables, and look at the instance in Operate: the variable `offer`, the path through the gateway, and the user task for the referrals. Compare each sample with its expected answer in the JSON file; any difference is the first real observation of how the engine and my reading differ.
- Credentials for a secured cluster come from environment variables, see `.env.example`.

## What I learned

- A decision table is a function from the inputs to the output, and its hit policy says what to do when several rows fit. The hit policy is a design decision, not a detail: UNIQUE says "overlap is a bug", FIRST says "order is the logic", COLLECT says "all of them count".
- A table that only lists the bad cases approves by omission. Making the approval the rule that needs everything, plus a catch-all that hands over to a person, makes missing data safe.
- A rule only fits when its test is `true`, so null never fits. That is a safe default for approvals and a trap for rejections, because the case never gets rejected either. Say it with a rule.
- Intervals have open and closed ends and the boundary is where policy lives. 0.36 approves and 0.43 refers; the tests put a case on each side of every edge.
- A business rule task is a service task whose job is done by the engine. The process stays about the flow, and the numbers live in a table someone can read.
- The id of a decision is part of its interface. A dash makes the result unreadable for a dependent decision, so I had to give the camelCase ids that look unlike the dashed ids of the processes.
- Separating "what is decided" (a context with a decision and a reason) from "what the process does" (a gateway) keeps both small.

## Questions answered

- **What is a hit policy?** The rule for what happens when more than one rule fits, or none: UNIQUE (at most one, else an error), ANY (several, all with the same answer), FIRST (the first in order), RULE ORDER (all, in order), COLLECT (all, in no promised order, optionally summed, minimum, maximum or counted).
- **What if no rule fits?** For UNIQUE and FIRST the result is null, my reading of the pages (they do not say it in one sentence). That is why the table ends with a catch-all rule.
- **How do I test a decision table?** One case per rule, a case on each side of every boundary, a sweep over a range that must be a partition, the ordering pairs for FIRST, and missing inputs. Count which rules the cases hit and compare with all the rules: the test fails when a rule is never exercised.
- **How does a process call a decision?** A business rule task with `zeebe:calledDecision`, or the REST evaluation endpoint for a one-off call.
- **Where does the result go?** Into the task's `resultVariable`, as the decision's output value: for a table with several outputs, a context.
- **Table or gateway conditions?** A gateway decides the next step of the flow on a few facts; a table decides a value from many facts and is for business people to change.

## What was checked and what was not

- **Checked:** both validators on all models; the stand-in's behaviour per hit policy and per unary test form; each rule of the eligibility table with a case, and the rule coverage of all three tables; the boundary and ordering cases; the fail-safe cases (each input missing in turn); a seeded random sweep of 3,000 applications for invariants (the decision is one of three; only approvals have an amount; an approval needs an adult, an income, no default, a score of at least 620 and a ratio of at most 0.36; the amount is a multiple of 100 and not above the request, half the income or 100,000); the sample applications; the contract between the process and the decision (the decision id exists, the result variable, every key the gateway reads); the REST script with a fake client and a loopback server; the validator rules with broken models; the pictures looked at; both models imported into the moddle libraries.
- **Mutation check:** I changed the models 21 ways and the script once, restored the files after each, and ran the tests of the day: a band range closed at the wrong end (three ways, one of them an open end that leaves a hole), the reject limit 0.44 instead of 0.43, `<` for `<=` at 0.36, `>` for `>=` at 18, eleven months of payments, FIRST turned into ANY, COLLECT into UNIQUE, `needsReview` always true, rounding to tens, the band B limit, the cap, band C added to the approval rule, two flag thresholds, the gateway conditions, the result variable, a dashed decision id, the default flow pointing at the offer, and the script path. Each change made at least one test fail (1 to 61 tests).
- **Not verified, needs a cluster:** deploying the two files; whether Camunda's own engine agrees with the stand-in on every sample (that is the main thing to do next); what the engine does when no UNIQUE or FIRST rule fits, with a missing input variable, with a null in `min` or `max`, and with a value that has the wrong type; which `typeRef` conversions succeed; whether `?` and a plain equality in one unary test are told apart as I read them; `deployment` binding with separately deployed files; the format of `failureMessage` inside an answer that is not an error; whether the evaluation is allowed without the permission; the FEEL in Camunda's own engine, including decimal arithmetic; opening the models in Camunda Modeler.
- **Not built, deliberately:** a decision requirements graph with a knowledge source or a business knowledge model (the Modeler supports both; I did not need them); a decision table in several tabs of one DRD; tenant ids; a second decision model that calls this one; a DMN dependency on a different file; versioning with version tags; and a real credit policy. Lending also has legal rules about which data a decision may use and how it must be explained. This table uses age only as a legal minimum.
- **Changed from earlier days:** `tools/feel_subset.py` and `tools/validate_bpmn.py` grew, so the day 23 and day 24 snapshot copies are no longer byte-identical to them. `tests/test_day23_repo.py` and `tests/test_day24_repo.py` now check that the old copies still load and agree with the current ones on what those days used them for, as the day 22 and day 23 tests did before.

## Sources

Read on 2026-12-22 (Asia/Kolkata), docs version 8.10.

- [DMN in Camunda Modeler](https://docs.camunda.io/docs/components/modeler/dmn/)
- [Decision tables](https://docs.camunda.io/docs/components/modeler/dmn/decision-table/)
- [Hit policy](https://docs.camunda.io/docs/components/modeler/dmn/decision-table-hit-policy/)
- [Decision table input](https://docs.camunda.io/docs/components/modeler/dmn/decision-table-input/)
- [Decision table output](https://docs.camunda.io/docs/components/modeler/dmn/decision-table-output/)
- [Decision table rule](https://docs.camunda.io/docs/components/modeler/dmn/decision-table-rule/)
- [Decision literal expression](https://docs.camunda.io/docs/components/modeler/dmn/decision-literal-expression/)
- [Decision requirements graph](https://docs.camunda.io/docs/components/modeler/dmn/decision-requirements-graph/)
- [DMN data types](https://docs.camunda.io/docs/components/modeler/dmn/dmn-data-types/)
- [Business rule tasks](https://docs.camunda.io/docs/components/modeler/bpmn/business-rule-tasks/)
- [FEEL unary tests](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-unary-tests/)
- [FEEL data types](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-data-types/)
- [FEEL numeric functions](https://docs.camunda.io/docs/components/modeler/feel/builtin-functions/feel-built-in-functions-numeric/)
- [FEEL list functions](https://docs.camunda.io/docs/components/modeler/feel/builtin-functions/feel-built-in-functions-list/)
- [Evaluate decision (REST API)](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/evaluate-decision/)
- [Create deployment (REST API)](https://docs.camunda.io/docs/apis-tools/orchestration-cluster-api-rest/specifications/create-deployment/)
