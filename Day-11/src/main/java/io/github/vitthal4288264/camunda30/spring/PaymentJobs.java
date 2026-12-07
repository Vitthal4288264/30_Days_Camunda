package io.github.vitthal4288264.camunda30.spring;

import io.camunda.client.annotation.JobKey;
import io.camunda.client.annotation.JobWorker;
import io.camunda.client.annotation.ProcessInstanceKey;
import io.camunda.client.annotation.Variable;
import io.github.vitthal4288264.camunda30.payment.PaymentClient;
import io.github.vitthal4288264.camunda30.payment.PaymentRequest;
import io.github.vitthal4288264.camunda30.payment.PaymentResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Works jobs of type {@value #JOB_TYPE}: reads the {@code order} variable, charges it through the
 * {@link PaymentClient} and completes the job with the answer.
 *
 * <p>Approved and declined both complete the job; the gateway in the model tells them apart. Bad input and a failed
 * call throw, so the client fails the job with one retry fewer. Handling those two differently, with back-off and
 * BPMN errors, is day 12.
 *
 * <p>The same job can be delivered more than once. The charge carries an idempotency key built from the order id,
 * which only protects against a double charge if the payment API honours it.
 */
@Component
public class PaymentJobs {

    public static final String JOB_TYPE = "process-payment";
    public static final String WORKER_NAME = "payment-spring";
    public static final String ORDER_VARIABLE = "order";
    public static final String STATUS_VARIABLE = "paymentStatus";
    public static final String PAYMENT_ID_VARIABLE = "paymentId";
    public static final String DECLINE_REASON_VARIABLE = "paymentDeclineReason";

    private static final Logger LOG = LoggerFactory.getLogger(PaymentJobs.class);

    private final PaymentClient payments;

    public PaymentJobs(PaymentClient payments) {
        this.payments = payments;
    }

    @JobWorker(type = JOB_TYPE, name = WORKER_NAME)
    public Map<String, Object> processPayment(
            @Variable(name = ORDER_VARIABLE) Map<String, Object> order,
            @JobKey long jobKey,
            @ProcessInstanceKey long processInstanceKey) {
        if (order == null) {
            throw new IllegalArgumentException("variable '" + ORDER_VARIABLE + "' is missing or is not an object");
        }
        PaymentRequest request = PaymentRequest.fromOrder(order);
        PaymentResponse response = payments.charge(request, request.idempotencyKey());
        LOG.info("job {} of process instance {} handled, {}={}",
                jobKey, processInstanceKey, STATUS_VARIABLE, response.status());

        // Not Map.of: the decline reason is null for an approved payment, and it should overwrite an older one.
        Map<String, Object> variables = new LinkedHashMap<>();
        variables.put(STATUS_VARIABLE, response.status().name());
        variables.put(PAYMENT_ID_VARIABLE, response.paymentId());
        variables.put(DECLINE_REASON_VARIABLE,
                response.status() == PaymentResponse.Status.DECLINED ? response.declineReason() : null);
        return variables;
    }
}
