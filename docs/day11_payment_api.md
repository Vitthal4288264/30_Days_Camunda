# Day 11: calling a payment API from a job worker

**Plan topic:** REST API integration, external service calls, JSON serialization.
**Assignment:** integrate a payment API.
**Project:** `java/` (Maven, Java 21), growing from days 8 to 10.
**Model:** `bpmn/day11_order_payment.bpmn` (process id `order-payment`).

![Order payment process](diagrams/day11_order_payment.png)

The payment API is **made up** for this exercise. `tools/payment_stub.py` is a local stand-in for it. Nothing here talks to, or models, a real payment provider.

**Docs read:** on 2026-12-08 (Asia/Kolkata). The two docs.camunda.io pages on job workers under Sources are marked version 8.10.

**Build targeted:** `camunda-spring-boot-starter` and `camunda-client-java` **8.10.13**, Spring Boot 4.1.3 (both unchanged since day 10). New: `jackson-databind` **2.22.4**, the Jackson 2 version the published 8.10.13 poms of the client and the starter declare.

**Verification, plainly:**

- **`mvn test` did not run where this was written.** Maven Central is blocked there, as on days 8 to 10.
- What did run locally:
  - 30 of the 32 new Java tests (`PaymentRequestTest`, `PaymentApiSettingsTest`, `HttpPaymentClientTest`, `PaymentJobsTest`) with JDK 21, **real JUnit 5.10.1 and real Jackson 2.14** from Ubuntu's packages. These are older than the versions in the pom. `PaymentJobsTest` also needed hand-written stand-ins for the starter's annotations, SLF4J and `@Component`.
  - `HttpPaymentClient` against `tools/payment_stub.py` in a separate process: approve, replay of the same key, key reused with another amount (409), decline, missing token (401).
  - The stalled-body and the numeric-status tests were checked to fail when the guard they test is removed.
  - `python3 tools/validate_bpmn.py` and `pytest -q`.
- **Not run locally:** `PaymentWiringTest` (2 tests, needs real Spring), the tests of days 8 to 10, and anything with the real starter.
- **The Spring Boot application was never started**, and nothing was run against a Camunda cluster.
- The real check is the `java` job in GitHub Actions for this commit; its result was not known when this was written. For the record, that job passed for the day 10 commit (`ac1aa55`) with 58 tests, none skipped.

## What I built

A second worker in the Spring Boot application: it takes an order, charges it over HTTP and writes the answer back to the process.

| File under `java/src/main/` | Role |
|------|------|
| `java/.../payment/PaymentRequest.java` | the JSON sent; checks ids, currency and amount; builds the idempotency key |
| `java/.../payment/PaymentResponse.java` | the JSON read back: `paymentId`, `status`, `declineReason` |
| `java/.../payment/PaymentClient.java` | the interface the worker depends on |
| `java/.../payment/HttpPaymentClient.java` | the HTTP call with the JDK's `HttpClient` and Jackson |
| `java/.../payment/PaymentApiSettings.java` | URL, token and timeout, with the safety checks |
| `java/.../payment/PaymentApiException.java` | "no usable answer", with the HTTP status when there was one |
| `java/.../spring/PaymentConfiguration.java` | builds the settings and the client from `payment.api.*` |
| `java/.../spring/PaymentJobs.java` | the `@JobWorker` method for `process-payment` |
| `resources/application.yaml` | the new worker's timeout and job limit, the API URL and timeout |

Also: `pom.xml` (Jackson), `java/.env.example` (payment variables, commented out), `tools/payment_stub.py`, the model, tests. In the day 10 Python test, two checks no longer apply to a project that has grown: "there is only one worker override" and "`Day-10` equals `java/`". The second now lives in the day 11 test for `Day-11`.

The `payment` package has no Spring or Camunda types, like `validation` on day 9.

## The job contract

| | |
|---|---|
| Job type | `process-payment` |
| Input | `order`: object with `orderId`, `customerId` (1 to 64 of `A-Z a-z 0-9 . _ -`), `amount` (number), `currency` (ISO 4217) |
| Output | `paymentStatus` (`APPROVED` or `DECLINED`), `paymentId`, `paymentDeclineReason` (null when approved) |
| Declined | the job **completes**; the gateway takes the "No" path |
| Bad `order`, or no usable answer | the method throws and the client fails the job with one retry fewer |

Only `order` is fetched and only the three results are written back, which follows the data minimisation advice on the 8.10 "Writing good workers" page.

## The HTTP contract of the made-up API

`POST {base-url}/payments`

```
Content-Type: application/json
Accept: application/json
Idempotency-Key: order-A-1001
Authorization: Bearer <token>        (only when a token is configured)

{"orderId":"A-1001","customerId":"C-1001","amount":1499.50,"currency":"INR"}
```

`200` or `201`:

```
{"paymentId":"pay-1","status":"APPROVED"}
```

Anything else, or a body without `paymentId` and a known `status`, is a `PaymentApiException`.

## Design decisions

**The idempotency key comes from the order.** Camunda delivers jobs at least once: a crash, a lost connection or a job timeout can hand the same job to a worker again, after the charge has already happened. The 8.10 docs name passing a unique id and letting the target system reject duplicates as one strategy. A key built from `orderId` also covers a second process instance for the same order. The price: charging the same order a second time on purpose (after a decline, with another card) needs a different key. This only works if the API honours the key; the stub does, and a real provider's rules must be read before relying on it.

**The JDK's `HttpClient`, not a Spring client.** The application only makes outbound calls, so it needs no web starter and opens no port (a web starter would by default listen on 8080, where a local Camunda 8 Run already is). The class stays framework-free and its test uses the HTTP server built into the JDK.

**A timeout around the whole exchange.** `HttpRequest.timeout` alone did not cut off a response whose headers had arrived and whose body then stalled: in a probe on JDK 21.0.13 with a 1 second timeout, `send` returned after the full 4 seconds the server waited. The client therefore uses `sendAsync` and waits with its own limit.

**Numbers are not enum values.** With Jackson's defaults, `"status": 0` and `"status": "0"` both deserialized to `APPROVED`, the first constant (probe with Jackson 2.14.0). `FAIL_ON_NUMBERS_FOR_ENUMS` rejects both, and a test covers it with whatever Jackson version Maven resolves.

**Money is never rounded.** The amount goes from the process variable to `BigDecimal` through its text form, gets exactly the decimals of its currency (as the JDK's `Currency` table knows them), and is rejected if it has more. A Java double sum such as `0.1 + 0.2` is rejected, not charged as `0.30`.

**Nothing sensitive in errors.** Exception messages carry the status code, not the token, the body or the order data. The settings' `toString` hides the token. A token with a line break is rejected early, because the JDK quotes a rejected header value in its exception. A token is only sent over `https`, or over `http` to this machine. Redirects are not followed (the JDK default), so a `302` is an error.

## Configuration

```yaml
camunda:
  client:
    worker:
      override:
        process-payment:
          timeout: PT60S
          max-jobs-active: 4

payment:
  api:
    base-url: http://localhost:8089
    timeout: PT10S
```

- By default the client has **one** job execution thread (a client setting), and this call blocks it. Jobs the worker already holds wait their turn while their job timeout runs. With 4 held jobs and calls of at most 10 seconds, the last one can finish after about 40 seconds, inside the 60 second job timeout. A Python test keeps that inequality true.
- The validation worker from day 10 runs in the same application. I expect it to share that thread, so a slow payment API would delay validation too. Threads are day 13.
- Environment variables: `PAYMENT_API_BASEURL`, `PAYMENT_API_TIMEOUT`, `PAYMENT_API_TOKEN`. The placeholders use kebab-case names (`${payment.api.base-url}`), which the Spring Boot docs say lets a variable without the dash match.

## How to run it

Tests (needs Maven Central, no cluster and no payment system):

```bash
cd java
mvn -q test
```

Checks that need no Maven:

```bash
python tools/validate_bpmn.py
pytest -q
```

The stub alone, which needs nothing but Python:

```bash
python tools/payment_stub.py
curl -s -X POST http://localhost:8089/payments -H 'Idempotency-Key: order-A-1001' \
  -d '{"orderId":"A-1001","customerId":"C-1001","amount":1499.50,"currency":"INR"}'
```

The whole process against a local cluster (**documented, not executed**). Start Camunda 8 Run as in the [day 7 notes](day07_deploy_and_troubleshoot.md), then:

```bash
# terminal 1: the payment stub
python tools/payment_stub.py

# terminal 2: deploy both models and run the application
python tools/camunda_ops.py deploy bpmn/day11_order_payment.bpmn bpmn/day09_customer_validation.bpmn
cd java
mvn -q compile exec:java -Dexec.mainClass=io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication

# terminal 3, from the repo root: approved
python tools/camunda_ops.py start --process-id order-payment \
  --variables '{"order": {"orderId": "A-1001", "customerId": "C-1001", "amount": 1499.50, "currency": "INR"}}'

# declined: the stub's limit is 10000
python tools/camunda_ops.py start --process-id order-payment \
  --variables '{"order": {"orderId": "A-1002", "customerId": "C-1001", "amount": 25000, "currency": "INR"}}'
```

Expected: the first instance ends at "Order paid", the second at "Payment declined". Stop the stub and start a third order to see the job fail three times and raise an incident.

## What the tests cover

- `PaymentRequestTest`: number types, decimals per currency, every rejection, no values in messages, the key.
- `PaymentApiSettingsTest`: URL rules, token rules, timeout, `toString`.
- `HttpPaymentClientTest`: the exact request, approval, decline, error statuses, untrustworthy bodies, a late answer, a stalled body, an unreachable server. All against a real local HTTP server.
- `PaymentJobsTest`: the returned variables, the same key on repeats, no call for bad input, the exception passing through, the annotations.
- `PaymentWiringTest`: the beans and properties in a plain Spring context.
- `tests/test_day11_payment.py`: model, worker and settings agree; the stub's behaviour; the `Day-11` snapshot.

## What I learned

- A decline and a failure are different things. A decline is a result the model should route on; a failure means nobody knows whether money moved, which is why the key matters.
- "At least once" turns every external write into a design question. The key has to be chosen from what must happen only once (this order), not from what happens to be at hand (this job).
- A timeout setting does not always bound what its name suggests. Testing a stalled body found what testing a slow response would not.
- Library defaults for reading JSON can be too lenient for money.
- Job timeout, held jobs, thread count and HTTP timeout are one calculation, not four settings.
- Putting the HTTP call behind a one-method interface lets the worker test use a lambda and the client test use a real server.

## Questions answered

**Why not return the whole API response as a variable?** The process needs three values. Everything else would be stored in the cluster and could overwrite variables.

**What happens when the payment API is down?** The method throws, and the client's default handling fails the job with one retry fewer and no back-off (day 10 notes). With `retries="3"` a short outage can use all of them up almost at once and leave an incident. Back-off and a different path for errors that retrying cannot fix are day 12.

**Is the call safe to retry?** Only because of the idempotency key, and only if the API honours it.

**Could a connector do this without code?** Camunda has a [REST connector](https://docs.camunda.io/docs/components/connectors/protocol/rest/) for calling HTTP endpoints from a service task. I wrote a worker because the plan asks for Java and because the checks above are mine to control. I have not compared the two.

**Where is the database?** None yet. The final project plans PostgreSQL; the stub keeps its payments in memory.

## Not covered or not verified

- Whether the starter converts the `order` variable into the `Map` with the number types the code expects is not verified by a run. The code accepts any `Number`.
- That a `null` in the returned map reaches the process as a null variable and overwrites an older value is an assumption about the starter's JSON mapper.
- That the failed job's error message contains the exception text is an assumption; the messages are written as if it does.
- Behaviour behind an HTTP proxy, TLS settings, connection pooling and rate limits (`429` is treated like any other error).
- An amount with more significant digits than a double holds can already be rounded before this code sees it, if the JSON mapper reads it as a double.
- BPMN errors, retry back-off, non-retryable failures: day 12. Concurrency: day 13. Packaging: day 14. OAuth2 for the payment API: not planned before day 27.

## Sources

- [Writing good workers](https://docs.camunda.io/docs/components/best-practices/development/writing-good-workers/) (8.10): at-least-once delivery, idempotency strategies, data minimisation, one thread by default
- [Job workers](https://docs.camunda.io/docs/components/concepts/job-workers/) (8.10): timeouts, retries, retry back-off
- [REST connector](https://docs.camunda.io/docs/components/connectors/protocol/rest/) (seen as a search result only)
- [Spring Boot: externalized configuration](https://docs.spring.io/spring-boot/reference/features/external-config.html): kebab-case names in `@Value` and environment variables (the page shows the current release, newer than 4.1.3)
- Maven Central: [camunda-client-java 8.10.13 pom](https://repo1.maven.org/maven2/io/camunda/camunda-client-java/8.10.13/camunda-client-java-8.10.13.pom), [camunda-spring-boot-starter 8.10.13 pom](https://repo1.maven.org/maven2/io/camunda/camunda-spring-boot-starter/8.10.13/camunda-spring-boot-starter-8.10.13.pom)
