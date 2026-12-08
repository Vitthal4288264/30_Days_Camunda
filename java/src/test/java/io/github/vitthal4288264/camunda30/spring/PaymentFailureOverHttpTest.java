package io.github.vitthal4288264.camunda30.spring;

import com.sun.net.httpserver.HttpServer;
import io.camunda.client.exception.BpmnError;
import io.camunda.client.exception.JobError;
import io.github.vitthal4288264.camunda30.payment.HttpPaymentClient;
import io.github.vitthal4288264.camunda30.payment.PaymentApiSettings;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The worker with the real HTTP client against a local server that misbehaves. No cluster and no Spring context. */
class PaymentFailureOverHttpTest {

    private static final Map<String, Object> ORDER =
            Map.of("orderId", "A-1001", "customerId", "C-1001", "amount", 10, "currency", "INR");

    private final CountDownLatch release = new CountDownLatch(1);
    private final ExecutorService handlers = Executors.newCachedThreadPool();
    private HttpServer server;

    @AfterEach
    void stopServer() {
        release.countDown();
        if (server != null) {
            server.stop(0);
        }
        handlers.shutdownNow();
    }

    /** A server that answers with the status, or, for status 0, not before the test is over. */
    private PaymentJobs jobsAgainstServerAnswering(int status, Duration timeout) throws IOException {
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        server.setExecutor(handlers);
        server.createContext("/payments", exchange -> {
            try (exchange) {
                exchange.getRequestBody().readAllBytes();
                if (status == 0) {
                    release.await(30, TimeUnit.SECONDS);
                    return;
                }
                exchange.sendResponseHeaders(status, -1);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        server.start();
        URI base = URI.create("http://127.0.0.1:" + server.getAddress().getPort());
        return new PaymentJobs(new HttpPaymentClient(new PaymentApiSettings(base, null, timeout)));
    }

    @Test
    void aCallThatTimesOutFailsTheJobForALaterRetry() throws IOException {
        PaymentJobs jobs = jobsAgainstServerAnswering(0, Duration.ofMillis(500));

        JobError error = assertThrows(JobError.class, () -> jobs.processPayment(ORDER, 1L, 2L));

        assertNull(error.getRetries());
        assertTrue(error.getErrorMessage().contains("did not answer"), error.getErrorMessage());
    }

    @Test
    void aConflictBecomesTheBpmnError() throws IOException {
        PaymentJobs jobs = jobsAgainstServerAnswering(409, Duration.ofSeconds(10));

        BpmnError error = assertThrows(BpmnError.class, () -> jobs.processPayment(ORDER, 1L, 2L));

        assertEquals("PAYMENT_REJECTED", error.getErrorCode());
        assertEquals("payment API answered HTTP 409", error.getErrorMessage());
    }
}
