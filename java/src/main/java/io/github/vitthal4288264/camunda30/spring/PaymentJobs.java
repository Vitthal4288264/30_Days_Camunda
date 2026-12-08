package io.github.vitthal4288264.camunda30.spring;

import io.camunda.client.annotation.JobKey;
import io.camunda.client.annotation.JobWorker;
import io.camunda.client.annotation.ProcessInstanceKey;
import io.camunda.client.annotation.Variable;
import io.camunda.client.exception.CamundaError;
import io.camunda.client.exception.JobError;
import io.github.vitthal4288264.camunda30.payment.PaymentApiException;
import io.github.vitthal4288264.camunda30.payment.PaymentClient;
import io.github.vitthal4288264.camunda30.payment.PaymentFailurePolicy;
import io.github.vitthal4288264.camunda30.payment.PaymentRequest;
import io.github.vitthal4288264.camunda30.payment.PaymentResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.function.Function;

/**
 * Works jobs of type {@value #JOB_TYPE}: reads the {@code order} variable, charges it through the
 * {@link PaymentClient} and completes the job with the answer.
 *
 * <p>Approved and declined both complete the job; the gateway in the model tells them apart. Failures are handled in
 * three ways, chosen by {@link PaymentFailurePolicy}:
 * <ul>
 * <li>the call may work later: the job fails with one retry fewer and a back-off;</li>
 * <li>the API refuses the charge: the BPMN error {@value #PAYMENT_REJECTED_ERROR} is thrown, for the boundary event
 * in the model to catch;</li>
 * <li>the order variable or the setup is wrong: the job fails with no retries left, which raises an incident.</li>
 * </ul>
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
    public static final String PAYMENT_REJECTED_ERROR = "PAYMENT_REJECTED";
    public static final String FAILURE_VARIABLE = "paymentFailureReason";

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
        PaymentRequest request = readOrder(order);
        PaymentResponse response;
        try {
            response = payments.charge(request, request.idempotencyKey());
        } catch (PaymentApiException failure) {
            PaymentFailurePolicy.Reaction reaction = PaymentFailurePolicy.reactionTo(failure);
            LOG.warn("job {} of process instance {}: {}, reaction {}",
                    jobKey, processInstanceKey, failure.getMessage(), reaction);
            throw toCamundaError(reaction, failure);
        }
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

    private static PaymentRequest readOrder(Map<String, Object> order) {
        try {
            if (order == null) {
                throw new IllegalArgumentException("variable '" + ORDER_VARIABLE + "' is missing or is not an object");
            }
            return PaymentRequest.fromOrder(order);
        } catch (IllegalArgumentException invalid) {
            // A retry would read the same variable. Someone has to correct it first.
            throw incidentNow(invalid.getMessage(), invalid);
        }
    }

    private static CamundaError toCamundaError(PaymentFailurePolicy.Reaction reaction, PaymentApiException failure) {
        return switch (reaction) {
            case RETRY_LATER -> {
                // Retries stay null: the starter sends the job's retries minus one and passes that number to this.
                Function<Integer, Duration> backoff = PaymentFailurePolicy::retryBackoff;
                yield CamundaError.jobError(failure.getMessage(), null, null, backoff, failure);
            }
            case REJECT -> CamundaError.bpmnError(
                    PAYMENT_REJECTED_ERROR,
                    failure.getMessage(),
                    Map.of(FAILURE_VARIABLE, failure.getMessage()),
                    failure);
            case NEEDS_OPERATOR -> incidentNow(failure.getMessage(), failure);
        };
    }

    /** Failing with zero retries left raises an incident without further attempts. */
    private static JobError incidentNow(String message, Throwable cause) {
        return CamundaError.jobError(message, null, 0, Duration.ZERO, cause);
    }
}
