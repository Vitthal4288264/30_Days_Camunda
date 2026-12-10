package io.github.vitthal4288264.camunda30.spring;

import io.camunda.client.annotation.JobWorker;
import io.camunda.client.annotation.Variable;
import io.camunda.client.exception.BpmnError;
import io.camunda.client.exception.JobError;
import io.github.vitthal4288264.camunda30.payment.PaymentApiException;
import io.github.vitthal4288264.camunda30.payment.PaymentClient;
import io.github.vitthal4288264.camunda30.payment.PaymentRequest;
import io.github.vitthal4288264.camunda30.payment.PaymentResponse;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.lang.annotation.Annotation;
import java.lang.reflect.Method;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The payment worker method with a hand-written client: no HTTP, no cluster, no Spring context. */
class PaymentJobsTest {

    private final List<PaymentRequest> requests = new ArrayList<>();
    private final List<String> keys = new ArrayList<>();

    private PaymentJobs jobs(PaymentResponse answer) {
        PaymentClient client = (request, key) -> {
            requests.add(request);
            keys.add(key);
            return answer;
        };
        return new PaymentJobs(client);
    }

    private static Map<String, Object> order(Object amount) {
        Map<String, Object> order = new HashMap<>();
        order.put("orderId", "A-1001");
        order.put("customerId", "C-1001");
        order.put("amount", amount);
        order.put("currency", "INR");
        return order;
    }

    private static Map<String, Object> expected(String status, String paymentId, String reason) {
        Map<String, Object> variables = new LinkedHashMap<>();
        variables.put("paymentStatus", status);
        variables.put("paymentId", paymentId);
        variables.put("paymentDeclineReason", reason);
        return variables;
    }

    @Test
    void returnsTheAnswerOfAnApprovedPaymentAndClearsAnOldDeclineReason() {
        PaymentJobs jobs = jobs(new PaymentResponse("pay-1", PaymentResponse.Status.APPROVED, "left over"));

        assertEquals(expected("APPROVED", "pay-1", null), jobs.processPayment(order(1499.5), 1L, 2L));
        assertEquals("1499.50", requests.get(0).amount().toString());
    }

    @Test
    void returnsADeclineAsAResultAndDoesNotThrow() {
        PaymentJobs jobs = jobs(new PaymentResponse("pay-2", PaymentResponse.Status.DECLINED, "limit exceeded"));

        assertEquals(expected("DECLINED", "pay-2", "limit exceeded"), jobs.processPayment(order(20000), 1L, 2L));
    }

    @Test
    void sendsTheSameIdempotencyKeyForEveryJobOfTheSameOrder() {
        PaymentJobs jobs = jobs(new PaymentResponse("pay-1", PaymentResponse.Status.APPROVED, null));

        jobs.processPayment(order(10), 1L, 2L);
        jobs.processPayment(order(10), 1L, 2L);
        jobs.processPayment(order(10), 7L, 8L);

        assertEquals(List.of("order-A-1001", "order-A-1001", "order-A-1001"), keys);
    }

    @Test
    void raisesAnIncidentAtOnceForAMissingOrBrokenOrderAndDoesNotCallThePaymentApi() {
        PaymentJobs jobs = jobs(new PaymentResponse("pay-1", PaymentResponse.Status.APPROVED, null));

        JobError missing = assertThrows(JobError.class, () -> jobs.processPayment(null, 1L, 2L));
        assertTrue(missing.getErrorMessage().contains("'order'"));
        assertEquals(0, missing.getRetries());

        JobError broken = assertThrows(JobError.class, () -> jobs.processPayment(order(-1), 1L, 2L));
        assertEquals("amount must be greater than zero", broken.getErrorMessage());
        assertEquals(0, broken.getRetries());
        assertTrue(requests.isEmpty());
    }

    private static PaymentJobs failingWith(PaymentApiException failure) {
        return new PaymentJobs((request, key) -> {
            throw failure;
        });
    }

    private static <T extends Throwable> T thrownFor(Class<T> type, PaymentApiException failure) {
        return assertThrows(type, () -> failingWith(failure).processPayment(order(10), 1L, 2L));
    }

    @ParameterizedTest
    @ValueSource(ints = {200, 408, 429, 500, 503})
    void failsTheJobForALaterRetryWhenTheCallMayRecover(int status) {
        PaymentApiException failure = new PaymentApiException("payment API answered HTTP " + status, status);

        JobError error = thrownFor(JobError.class, failure);

        assertNull(error.getRetries(), "null lets the starter send the job's retries minus one");
        assertEquals(Duration.ofSeconds(10), error.getRetryBackoff().apply(2));
        assertEquals(Duration.ofSeconds(60), error.getRetryBackoff().apply(1));
        assertEquals(failure.getMessage(), error.getErrorMessage());
        assertSame(failure, error.getCause());
        assertNull(error.getVariables());
    }

    @Test
    void failsTheJobForALaterRetryWhenNoAnswerArrived() {
        PaymentApiException failure =
                new PaymentApiException("payment API did not answer within PT10S", new RuntimeException());

        JobError error = thrownFor(JobError.class, failure);

        assertNull(error.getRetries());
        assertEquals(Duration.ofSeconds(10), error.getRetryBackoff().apply(2));
    }

    @ParameterizedTest
    @ValueSource(ints = {409, 422})
    void throwsABpmnErrorWhenTheApiRefusesTheCharge(int status) {
        PaymentApiException failure = new PaymentApiException("payment API answered HTTP " + status, status);

        BpmnError error = thrownFor(BpmnError.class, failure);

        assertEquals("PAYMENT_REJECTED", error.getErrorCode());
        assertEquals(failure.getMessage(), error.getErrorMessage());
        assertEquals(Map.of("paymentFailureReason", failure.getMessage()), error.getVariables());
        assertSame(failure, error.getCause());
    }

    @ParameterizedTest
    @ValueSource(ints = {302, 400, 401, 403, 404})
    void raisesAnIncidentAtOnceWhenTheCallIsSetUpWrong(int status) {
        PaymentApiException failure = new PaymentApiException("payment API answered HTTP " + status, status);

        JobError error = thrownFor(JobError.class, failure);

        assertEquals(0, error.getRetries());
        assertEquals(Duration.ZERO, error.getRetryBackoff().apply(0));
        assertSame(failure, error.getCause());
    }

    /** What the starter reads by reflection when it registers the worker. */
    @Test
    void declaresTheWorkerAndFetchesOnlyTheOrder() throws NoSuchMethodException {
        Method method = PaymentJobs.class.getMethod("processPayment", Map.class, long.class, long.class);

        JobWorker worker = method.getAnnotation(JobWorker.class);
        assertNotNull(worker, "@JobWorker is missing");
        assertEquals("process-payment", worker.type());
        assertEquals("payment-spring", worker.name());
        assertEquals(0, worker.autoComplete().length, "auto-complete should stay at the starter's default");
        assertEquals(0, worker.fetchVariables().length, "the variable to fetch comes from @Variable");

        Annotation variable = Arrays.stream(method.getParameterAnnotations()[0])
                .filter(Variable.class::isInstance)
                .findFirst()
                .orElseThrow();
        assertEquals("order", ((Variable) variable).name());
    }
}
