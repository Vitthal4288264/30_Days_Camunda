package io.github.vitthal4288264.camunda30.spring;

import io.camunda.client.annotation.JobKey;
import io.camunda.client.annotation.JobWorker;
import io.camunda.client.annotation.ProcessInstanceKey;
import io.camunda.client.annotation.Variable;
import io.camunda.client.exception.CamundaError;
import io.camunda.client.exception.JobError;
import io.github.vitthal4288264.camunda30.order.ConflictingOrderException;
import io.github.vitthal4288264.camunda30.order.InventoryService;
import io.github.vitthal4288264.camunda30.order.OrderRequest;
import io.github.vitthal4288264.camunda30.order.Reservation;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Works jobs of type {@value #JOB_TYPE}: reads the {@code order} variable, reserves its items through the
 * {@link InventoryService} and completes the job with the answer.
 *
 * <p>This method runs on several threads at the same moment, and the same order can arrive more than once. The class
 * itself holds no state, so all of that is the business of the {@link InventoryService}:
 * <ul>
 * <li>how many jobs run at once is set by {@code camunda.client.execution-threads} and, per worker, by
 * {@code max-jobs-active} (see {@code application.yaml}), not by this class;</li>
 * <li>a job handed out twice for one order, on one thread after the other or on two threads together, takes the
 * stock once and returns the same answer;</li>
 * <li>"not enough stock" is a result the gateway in the model routes on, like a declined payment on day 11.</li>
 * </ul>
 *
 * <p>A broken {@code order}, or an order id that came back with other quantities, fails the job with no retries
 * left: asking again gives the same answer, so a person has to look. Anything else that is thrown gets the starter's
 * default handling.
 */
@Component
public class OrderJobs {

    public static final String JOB_TYPE = "reserve-inventory";
    public static final String WORKER_NAME = "order-spring";
    public static final String ORDER_VARIABLE = "order";
    public static final String STATUS_VARIABLE = "reservationStatus";
    public static final String RESERVATION_ID_VARIABLE = "reservationId";
    public static final String REASON_VARIABLE = "reservationReason";

    private static final Logger LOG = LoggerFactory.getLogger(OrderJobs.class);

    private final InventoryService inventory;

    public OrderJobs(InventoryService inventory) {
        this.inventory = inventory;
    }

    @JobWorker(type = JOB_TYPE, name = WORKER_NAME)
    public Map<String, Object> reserveInventory(
            @Variable(name = ORDER_VARIABLE) Map<String, Object> order,
            @JobKey long jobKey,
            @ProcessInstanceKey long processInstanceKey) {
        OrderRequest request = readOrder(order);
        Reservation reservation;
        try {
            reservation = inventory.reserve(request);
        } catch (ConflictingOrderException conflict) {
            LOG.warn("job {} of process instance {}: {}", jobKey, processInstanceKey, conflict.getMessage());
            throw incidentNow(conflict.getMessage(), conflict);
        }
        // The thread name shows which execution thread ran the job. The order data stays out of the log.
        LOG.info("job {} of process instance {} handled on {}, {}={}, {}={}", jobKey, processInstanceKey,
                Thread.currentThread().getName(), STATUS_VARIABLE, reservation.status(),
                RESERVATION_ID_VARIABLE, reservation.reservationId());

        // Not Map.of: reservationId and reason are null for one of the two outcomes, and a null should overwrite
        // the value an earlier pass over the same instance may have left.
        Map<String, Object> variables = new LinkedHashMap<>();
        variables.put(STATUS_VARIABLE, reservation.status().name());
        variables.put(RESERVATION_ID_VARIABLE, reservation.reservationId());
        variables.put(REASON_VARIABLE, reservation.reason());
        return variables;
    }

    private static OrderRequest readOrder(Map<String, Object> order) {
        try {
            if (order == null) {
                throw new IllegalArgumentException("variable '" + ORDER_VARIABLE + "' is missing or is not an object");
            }
            return OrderRequest.fromOrder(order);
        } catch (IllegalArgumentException invalid) {
            // A retry would read the same variable. Someone has to correct it first.
            throw incidentNow(invalid.getMessage(), invalid);
        }
    }

    /** Failing with zero retries left raises an incident without further attempts (the same call as on day 12). */
    private static JobError incidentNow(String message, Throwable cause) {
        return CamundaError.jobError(message, null, 0, Duration.ZERO, cause);
    }
}
