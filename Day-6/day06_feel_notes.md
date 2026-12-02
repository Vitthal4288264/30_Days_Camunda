# Day 6: FEEL and variables, my notes

A reference I wrote for myself while building the conditional routing model ([day06_conditional_routing.md](day06_conditional_routing.md)). Everything here comes from the 8.10 pages listed under Sources, read on 2026-12-03 (Asia/Kolkata), put in my own words. Where I am unsure I say so. None of it was run against Camunda's engine.

## Expressions and static values

- An attribute that accepts an expression is written in one of two ways: **static** (`PT2H`, `order-items`) or an **expression**, which starts with `=` (`= remainingTime`). Without the `=` the text is a static value: a string (for example a job type, no quotes needed) or a number (for example retries).
- A literal is also an expression: `= "foo"`, `= 21`, `= true`, `= [1,2,3]`, `= {x: 22}`.
- Some attributes **require** an expression, such as a sequence flow condition. Others take either, such as a timer definition.
- The language is **FEEL**, from the DMN specification. It has no side effects, a JSON-like data model (numbers, dates, strings, lists, contexts), a syntax meant for business people, and three-valued logic (true, false, null). Camunda 8 evaluates it with the feel-scala engine.
- Evaluation has a timeout, five seconds by default and configurable. An expression that runs longer is interrupted and an incident is raised.
- FEEL has no assignment. You cannot "set a variable" in an expression; variables come from the instance, from mappings, or from a result variable.

## Variables and scopes

- A variable is a name plus a JSON value. Names are case-sensitive, `camelCase` or `snake_case` are fine, `kebab-case` is not (the dash is an operator). A name may not start with a digit, contain whitespace or an operator, or be a literal or keyword. The Variables page lists `null`, `true`, `false`, `function`, `if`, `then`, `else`, `for`, `between`, `instance`, `of`, `not`; the FEEL variables page also names `return`, `in`, `and`, `or`, `some`, `every`, `satisfies`.
- Values are JSON: string, number, boolean, array, object, null. Integers are effectively 64-bit; other numbers are doubles (about 15 to 17 significant digits), so exact big numbers belong in strings or outside the process.
- A date-time with a zone id, such as the result of `now()`, is stored with the zone id in brackets, which some parsers reject. Converting to a fixed offset first, with `date and time(now(), "Z")`, avoids that.
- The payload of an instance is limited to 4 MB, and that includes engine data. The page suggests aiming at 1 MB or less for variables. So: keep big documents out of the process.
- **Scopes.** The process instance is the root scope. Entering a subprocess or an activity creates a new scope that sees its own variables and everything above. An inner variable with the same name covers the outer one. Created variables go to the root scope by default.
- **Propagation.** When variables are merged into an instance (job completed, message correlated), each one climbs from the activity's scope upwards and stops at the first scope that already has that name, updating it. If no scope has it, it is created in the root.
- **What propagates depends on the element.** Tasks propagate their result (the whole result, or only mapped variables if an output mapping exists). Embedded and event subprocesses propagate nothing unless an output mapping says so. A call activity propagates all child variables by default. Multi-instance propagates its output collection. Catch events propagate their payload. Throw and end events propagate only mapped variables, and error, terminate and compensation variants propagate nothing.
- **Local variables.** An input mapping on an element creates a local variable in that element's scope, even if the name did not exist. Local variables vanish when the scope is left unless an output mapping propagates them.
- **The trap.** If a local variable `x` exists and a job completes with `x`, the write finds the local one first and updates only that. The change is thrown away when the scope exits, and nothing reports an error. Use an output mapping, or use different names.
- **Engine variables.** `loopCounter` and the multi-instance input element are local to one iteration. Do not propagate them.
- A process variable named `camunda` would shadow `camunda.secrets.<name>`, so avoid it.

## Input and output mappings

- Each mapping has a `source` (an expression) and a `target` (a variable name or a nested path). If the source is missing or points at nothing, the value is `null`. If the target does not exist, it is created.
- Mappings run **in order**, so a later source can use an earlier target.
- **Input mappings** create local variables. They exist on service, script, business rule, send and user tasks, call activities, and subprocesses. A target with a path builds a nested object: two mappings into `sender.name` and `sender.iban` give one `sender` context. A target equal to a whole variable replaces it.
- **Output mappings** exist on most tasks, on subprocesses, call activities and many events. If there is at least one, the job or message variables become local, the mappings run on them, and **only the mapped variables** are merged into the parent scope. Unmapped result variables are dropped. Some result variables are therefore merged and others are not.
- An output target with a path, like `order.status`, writes only the leaf and merges it into the existing variable. I used none of these.
- `camunda.secrets.NAME` can be used as an input mapping source on elements that create a job, so a worker gets a secret that is never stored in the process state. It has to be an expression, not a quoted string. Days 8 and 27 will deal with secrets properly.

## FEEL data types

| Type | Written as | Notes |
|------|-----------|-------|
| null | `null` | no value; NaN and infinity also become `null` |
| number | `1`, `2.3`, `.4`, `-5` | one type for whole and decimal numbers |
| string | `"valid"` | double quotes only, escapes with a backslash |
| boolean | `true`, `false` | |
| date | `date("2017-03-10")` or `@"2017-03-10"` | no time part |
| time | `time("11:45:30")` | optional offset; a zone id is deprecated |
| date-time | `date and time("2015-09-18T10:31:10Z")` | offset or zone id allowed |
| days-time duration | `duration("P1DT6H")` | days, hours, minutes, seconds |
| years-months duration | `duration("P1Y6M")` | calendar based |
| list | `[1, 2, 3]`, `[]` | any element types |
| context | `{a: 1, b: {c: 2}}` | like a JSON object; keys are names or strings |

## Null and three-valued logic

- A variable that does not exist is `null`. So is a missing entry in a context, and a path into `null` (`a.b` when `a` is missing). The docs suggest a null check when a variable is optional: `a != null and a.b > 10`.
- **Equality against null never gives null.** `null = null` is true, `"foo" = null` is false, `{}.y = null` is true. A missing variable `= null` is true.
- **Any other comparison needs two values of the same type**, otherwise the result is `null`. That covers `<`, `<=`, `>`, `>=`, and so `x > 5` with a missing `x` is `null`, not false.
- **`and`:** true only if all are true; false if any is false; otherwise `null` (a non-boolean counts as that). `false and null` is false.
- **`or`:** true if any is true; false only if all are false; otherwise `null`. `true or null` is true.
- So a `null` term is harmless when another term decides the result, and poisonous when none does. That is the whole reason my conditions are shaped the way they are.
- `not(x)` flips a boolean and keeps `null`.
- `if c then a else b` takes `b` whenever `c` is not true, a `null` condition included. That makes `else` the safe place for "I could not tell".

## Conditions

- A sequence flow condition is a boolean expression over variables, and the flow is taken when it returns `true`. On an exclusive gateway: all flows but one need a condition, the one without must be named as the gateway's default, conditions run in XML order, the first fulfilled wins, no match means the default, and no match with no default means an incident.
- A condition that returns anything but true or false (for example `null`) creates an incident, along with a job with no retries left, a timer expression of the wrong type, an undecidable decision, and an uncaught BPMN error. To resolve one: fix the variables (set variables on the instance) and mark the incident resolved.
- Operators I used: `=` (one equals sign), `!=`, `<`, `<=`, `>`, `>=`, `and`, `or`, `not()`, `+` on strings, `instance of`, `if ... then ... else ...`, parentheses to separate parts and set precedence.
- **`instance of <type>`** tests a type: boolean, number, string, date, time, date and time, days and time duration, years and months duration, list, context, function, `Any`. `Any` means "not null": `null instance of Any` is false.
- **Camunda extensions** (marked on the functions page): `is defined(x)` is true when `x` is not null, and is false for a missing variable or a missing property (`is defined(x.y)`). Note the page flags this as a breaking change from older versions, where it returned true for null. `get or else(value, default)` gives the default only when the value is null. `assert(value, condition)` fails the evaluation when the condition is not met.
- **Backticks.** A name with a special character (whitespace, a dash) can be wrapped in single backticks: `` `first name` ``, `` order.`total price` ``. `get value(order, "total price")` reads an arbitrary key.
- **Unary tests and `in`:** `5 in (3..7)`, `5 in (3,5,7)`. **`between`:** `5 between 3 and 7`. I know them from the boolean page but did not use them today.
- **`for`:** `for x in [1,2,3] return x * 2` makes a list, and `partial` holds the results so far. Useful for multi-instance on day 23: `for i in 1..n return i` is the page's tip for "n times".
- **Comments** are allowed in an expression: `//` to the end of the line and `/* ... */`.

## Sources

Read on 2026-12-03 (Asia/Kolkata), docs version 8.10.

- [Expressions](https://docs.camunda.io/docs/components/concepts/expressions/)
- [Variables](https://docs.camunda.io/docs/components/concepts/variables/)
- [Incidents](https://docs.camunda.io/docs/components/concepts/incidents/)
- [Exclusive gateways](https://docs.camunda.io/docs/components/modeler/bpmn/exclusive-gateways/)
- [Multi-instance](https://docs.camunda.io/docs/components/modeler/bpmn/multi-instance/)
- [FEEL: data types](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-data-types/)
- [FEEL: boolean expressions](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-boolean-expressions/)
- [FEEL: variables](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-variables/)
- [FEEL: control flow](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-control-flow/)
- [FEEL: expressions introduction](https://docs.camunda.io/docs/components/modeler/feel/language-guide/feel-expressions-introduction/)
- [FEEL: boolean functions](https://docs.camunda.io/docs/components/modeler/feel/builtin-functions/feel-built-in-functions-boolean/)
