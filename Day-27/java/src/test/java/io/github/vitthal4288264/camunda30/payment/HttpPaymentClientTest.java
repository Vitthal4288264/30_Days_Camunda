package io.github.vitthal4288264.camunda30.payment;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.math.BigDecimal;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTimeoutPreemptively;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The client against a real HTTP server on this machine, the one built into the JDK. No payment system needed. */
class HttpPaymentClientTest {

    private static final PaymentRequest REQUEST =
            new PaymentRequest("A-1001", "C-1001", new BigDecimal("1499.5"), "INR");
    private static final String APPROVED = "{\"paymentId\":\"pay-1\",\"status\":\"APPROVED\"}";

    /** Held by handlers that must not answer in time, released after each test. */
    private final CountDownLatch release = new CountDownLatch(1);

    private HttpServer server;
    private ExecutorService executor;

    private volatile int status = 201;
    private volatile String body = APPROVED;
    private volatile String method;
    private volatile String path;
    private volatile Headers headers;
    private volatile String received;

    @BeforeEach
    void startServer() throws IOException {
        server = HttpServer.create(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), 0), 0);
        executor = Executors.newCachedThreadPool();
        server.setExecutor(executor);
        server.createContext("/payments", this::answer);
        server.start();
    }

    @AfterEach
    void stopServer() {
        release.countDown();
        server.stop(0);
        executor.shutdownNow();
    }

    private void answer(HttpExchange exchange) throws IOException {
        method = exchange.getRequestMethod();
        path = exchange.getRequestURI().getPath();
        headers = exchange.getRequestHeaders();
        received = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length == 0 ? -1 : bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    private HttpPaymentClient client(String token, Duration timeout) {
        URI base = URI.create("http://127.0.0.1:" + server.getAddress().getPort());
        return new HttpPaymentClient(new PaymentApiSettings(base, token, timeout));
    }

    private PaymentResponse charge() {
        return client(null, Duration.ofSeconds(10)).charge(REQUEST, REQUEST.idempotencyKey());
    }

    private PaymentApiException failure() {
        return assertThrows(PaymentApiException.class, this::charge);
    }

    @Test
    void postsTheOrderAsJsonWithTheIdempotencyKeyAndTheToken() throws IOException {
        client("test-token", Duration.ofSeconds(10)).charge(REQUEST, REQUEST.idempotencyKey());

        assertEquals("POST", method);
        assertEquals("/payments", path);
        assertEquals("application/json", headers.getFirst("Content-Type"));
        assertEquals("application/json", headers.getFirst("Accept"));
        assertEquals("order-A-1001", headers.getFirst("Idempotency-Key"));
        assertEquals("Bearer test-token", headers.getFirst("Authorization"));

        JsonNode json = new ObjectMapper().readTree(received);
        assertEquals(4, json.size(), received);
        assertEquals("A-1001", json.get("orderId").textValue());
        assertEquals("C-1001", json.get("customerId").textValue());
        assertEquals("INR", json.get("currency").textValue());
        assertTrue(json.get("amount").isNumber(), "amount must be a JSON number");
        assertTrue(received.contains("\"amount\":1499.50"), received);
    }

    @Test
    void sendsNoAuthorizationHeaderWithoutAToken() {
        charge();

        assertNull(headers.getFirst("Authorization"));
    }

    @Test
    void readsAnApprovalAndIgnoresFieldsItDoesNotKnow() {
        status = 200;
        body = "{\"paymentId\":\"pay-1\",\"status\":\"APPROVED\",\"processedAt\":\"2026-12-08T10:00:00Z\",\"x\":{}}";

        assertEquals(new PaymentResponse("pay-1", PaymentResponse.Status.APPROVED, null), charge());
    }

    @Test
    void treatsADeclineAsAnAnswerNotAnError() {
        body = "{\"paymentId\":\"pay-2\",\"status\":\"DECLINED\",\"declineReason\":\"limit exceeded\"}";

        assertEquals(new PaymentResponse("pay-2", PaymentResponse.Status.DECLINED, "limit exceeded"), charge());
    }

    @Test
    void reportsTheStatusOfAnErrorResponseWithoutQuotingItsBody() {
        for (int error : new int[] {302, 400, 401, 409, 429, 500, 503}) {
            status = error;
            body = "{\"detail\":\"card 4111 for C-1001\"}";

            PaymentApiException thrown = failure();

            assertEquals(error, thrown.statusCode().orElseThrow());
            assertEquals("payment API answered HTTP " + error, thrown.getMessage());
        }
    }

    @Test
    void rejectsASuccessStatusWithABodyItCannotTrust() {
        String[] bodies = {
                "", "null", "[]", "<html>ok</html>",
                "{\"status\":\"APPROVED\"}",
                "{\"paymentId\":\"  \",\"status\":\"APPROVED\"}",
                "{\"paymentId\":\"pay-1\"}",
                "{\"paymentId\":\"pay-1\",\"status\":\"PENDING\"}",
                // Jackson's defaults would read both of these as APPROVED, the first constant of the enum.
                "{\"paymentId\":\"pay-1\",\"status\":0}",
                "{\"paymentId\":\"pay-1\",\"status\":\"0\"}",
        };
        for (String candidate : bodies) {
            body = candidate;

            PaymentApiException thrown = assertThrows(PaymentApiException.class, this::charge, candidate);

            assertEquals(201, thrown.statusCode().orElseThrow(), candidate);
            assertNull(thrown.getCause(), "a parser error could quote the body");
        }
    }

    @Test
    void givesUpWhenTheAnswerDoesNotArriveInTime() {
        server.createContext("/slow/payments", exchange -> awaitRelease());
        URI base = URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/slow");
        HttpPaymentClient client =
                new HttpPaymentClient(new PaymentApiSettings(base, null, Duration.ofMillis(500)));

        assertTimeoutPreemptively(Duration.ofSeconds(10), () -> {
            PaymentApiException thrown = assertThrows(PaymentApiException.class,
                    () -> client.charge(REQUEST, REQUEST.idempotencyKey()));
            assertTrue(thrown.getMessage().startsWith("payment API did not answer within"), thrown.getMessage());
            assertFalse(thrown.statusCode().isPresent());
        });
    }

    /** Headers and the first byte arrive, then nothing. The request timeout of JDK 21 alone does not end this. */
    @Test
    void givesUpWhenTheBodyStallsAfterTheHeaders() {
        server.createContext("/stall/payments", exchange -> {
            exchange.getRequestBody().readAllBytes();
            exchange.sendResponseHeaders(201, 0);
            exchange.getResponseBody().write('{');
            exchange.getResponseBody().flush();
            awaitRelease();
        });
        URI base = URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/stall");
        HttpPaymentClient client =
                new HttpPaymentClient(new PaymentApiSettings(base, null, Duration.ofMillis(500)));

        assertTimeoutPreemptively(Duration.ofSeconds(10), () -> {
            PaymentApiException thrown = assertThrows(PaymentApiException.class,
                    () -> client.charge(REQUEST, REQUEST.idempotencyKey()));
            assertTrue(thrown.getMessage().startsWith("payment API did not answer within"), thrown.getMessage());
        });
    }

    @Test
    void reportsAnUnreachableApiWithoutAStatus() {
        HttpPaymentClient client = client(null, Duration.ofSeconds(5));
        server.stop(0);

        PaymentApiException thrown = assertThrows(PaymentApiException.class,
                () -> client.charge(REQUEST, REQUEST.idempotencyKey()));

        assertFalse(thrown.statusCode().isPresent());
        assertTrue(thrown.getMessage().startsWith("payment API "), thrown.getMessage());
    }

    private void awaitRelease() {
        try {
            release.await(30, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
