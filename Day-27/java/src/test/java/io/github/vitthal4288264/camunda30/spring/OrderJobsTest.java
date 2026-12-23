package io.github.vitthal4288264.camunda30.spring;

import io.camunda.client.annotation.JobWorker;
import io.camunda.client.annotation.Variable;
import io.camunda.client.exception.JobError;
import io.github.vitthal4288264.camunda30.order.ConflictingOrderException;
import io.github.vitthal4288264.camunda30.order.InMemoryInventory;
import io.github.vitthal4288264.camunda30.order.InventoryService;
import io.github.vitthal4288264.camunda30.order.OrderRequest;
import org.junit.jupiter.api.Test;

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
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The inventory worker method on its own: a real in-memory inventory, no Spring context, no cluster. */
class OrderJobsTest {

    private final InMemoryInventory inventory = new InMemoryInventory(Map.of("BOLT-10", 10, "NUT-20", 2));
    private final List<OrderRequest> calls = new ArrayList<>();

    private OrderJobs jobs() {
        InventoryService counting = order -> {
            calls.add(order);
            return inventory.reserve(order);
        };
        return new OrderJobs(counting);
    }

    private static Map<String, Object> item(String sku, Object quantity) {
        Map<String, Object> item = new HashMap<>();
        item.put("sku", sku);
        item.put("quantity", quantity);
        return item;
    }

    @SafeVarargs
    private static Map<String, Object> orderOf(String orderId, Map<String, Object>... items) {
        Map<String, Object> order = new HashMap<>();
        order.put("orderId", orderId);
        order.put("customerId", "C-1001");
        order.put("items", Arrays.asList(items));
        return order;
    }

    private static Map<String, Object> expected(String status, String reservationId, String reason) {
        Map<String, Object> variables = new LinkedHashMap<>();
        variables.put("reservationStatus", status);
        variables.put("reservationId", reservationId);
        variables.put("reservationReason", reason);
        return variables;
    }

    @Test
    void reservesTheItemsAndReturnsTheReservation() {
        Map<String, Object> result = jobs().reserveInventory(orderOf("B-1", item("BOLT-10", 4)), 1L, 2L);

        assertEquals(expected("RESERVED", "res-1", null), result);
        assertEquals(6, inventory.available("BOLT-10"));
    }

    @Test
    void returnsAnOrderThatIsOutOfStockAsAResultAndDoesNotThrow() {
        Map<String, Object> result =
                jobs().reserveInventory(orderOf("B-1", item("BOLT-10", 1), item("NUT-20", 3)), 1L, 2L);

        assertEquals(expected("OUT_OF_STOCK", null, "not enough stock for NUT-20"), result);
        assertEquals(10, inventory.available("BOLT-10"));
    }

    @Test
    void theSameOrderDeliveredTwiceGivesTheSameVariablesAndTakesTheStockOnce() {
        OrderJobs jobs = jobs();

        Map<String, Object> first = jobs.reserveInventory(orderOf("B-1", item("BOLT-10", 4)), 1L, 2L);
        Map<String, Object> again = jobs.reserveInventory(orderOf("B-1", item("BOLT-10", 4)), 99L, 2L);

        assertEquals(first, again);
        assertEquals(6, inventory.available("BOLT-10"));
    }

    @Test
    void raisesAnIncidentAtOnceForAMissingOrBrokenOrderAndDoesNotTouchTheInventory() {
        OrderJobs jobs = jobs();

        JobError missing = assertThrows(JobError.class, () -> jobs.reserveInventory(null, 1L, 2L));
        assertTrue(missing.getErrorMessage().contains("'order'"));
        assertEquals(0, missing.getRetries());

        JobError broken = assertThrows(JobError.class,
                () -> jobs.reserveInventory(orderOf("B-1", item("BOLT-10", 0)), 1L, 2L));
        assertEquals("quantity must be a whole number from 1 to 1000", broken.getErrorMessage());
        assertEquals(0, broken.getRetries());
        assertEquals(Duration.ZERO, broken.getRetryBackoff().apply(0));

        assertTrue(calls.isEmpty());
    }

    @Test
    void raisesAnIncidentAtOnceWhenAnOrderIdComesBackWithOtherQuantities() {
        OrderJobs jobs = jobs();
        jobs.reserveInventory(orderOf("B-1", item("BOLT-10", 4)), 1L, 2L);

        JobError conflict = assertThrows(JobError.class,
                () -> jobs.reserveInventory(orderOf("B-1", item("BOLT-10", 5)), 3L, 4L));

        assertEquals("the order id was reserved before with different quantities", conflict.getErrorMessage());
        assertEquals(0, conflict.getRetries());
        assertTrue(conflict.getCause() instanceof ConflictingOrderException);
        assertEquals(6, inventory.available("BOLT-10"));
    }

    @Test
    void letsAnUnexpectedFailureThroughForTheStartersDefaultHandling() {
        IllegalStateException bug = new IllegalStateException("the database is gone");
        OrderJobs jobs = new OrderJobs(order -> {
            throw bug;
        });

        IllegalStateException thrown = assertThrows(IllegalStateException.class,
                () -> jobs.reserveInventory(orderOf("B-1", item("BOLT-10", 1)), 1L, 2L));

        assertSame(bug, thrown);
    }

    /** What the starter reads by reflection when it registers the worker. */
    @Test
    void declaresTheWorkerAndFetchesOnlyTheOrder() throws NoSuchMethodException {
        Method method = OrderJobs.class.getMethod("reserveInventory", Map.class, long.class, long.class);

        JobWorker worker = method.getAnnotation(JobWorker.class);
        assertNotNull(worker, "@JobWorker is missing");
        assertEquals("reserve-inventory", worker.type());
        assertEquals("order-spring", worker.name());
        assertEquals(0, worker.autoComplete().length, "auto-complete should stay at the starter's default");
        assertEquals(0, worker.fetchVariables().length, "the variable to fetch comes from @Variable");

        Annotation variable = Arrays.stream(method.getParameterAnnotations()[0])
                .filter(Variable.class::isInstance)
                .findFirst()
                .orElseThrow();
        assertEquals("order", ((Variable) variable).name());
    }
}
