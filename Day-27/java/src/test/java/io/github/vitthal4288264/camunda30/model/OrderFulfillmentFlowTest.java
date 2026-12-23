package io.github.vitthal4288264.camunda30.model;

import io.camunda.client.exception.JobError;
import io.github.vitthal4288264.camunda30.model.ModelWalker.Ended;
import io.github.vitthal4288264.camunda30.model.ModelWalker.Failed;
import io.github.vitthal4288264.camunda30.order.InMemoryInventory;
import io.github.vitthal4288264.camunda30.order.InventoryService;
import io.github.vitthal4288264.camunda30.order.OrderRequest;
import io.github.vitthal4288264.camunda30.payment.PaymentApiException;
import io.github.vitthal4288264.camunda30.payment.PaymentClient;
import io.github.vitthal4288264.camunda30.payment.PaymentRequest;
import io.github.vitthal4288264.camunda30.payment.PaymentResponse;
import io.github.vitthal4288264.camunda30.spring.CustomerValidationJobs;
import io.github.vitthal4288264.camunda30.spring.OrderJobs;
import io.github.vitthal4288264.camunda30.spring.PaymentJobs;
import io.github.vitthal4288264.camunda30.validation.CustomerValidator;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.AdditionalAnswers;
import org.mockito.ArgumentCaptor;
import org.mockito.InOrder;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

/**
 * Every way the order model can end, driven with the real worker classes, a real inventory and a mocked payment API.
 *
 * <p>There is no engine and no Spring here. {@link ModelWalker} reads {@code bpmn/day14_order_fulfillment.bpmn} from the
 * classpath, which is the very file the application deploys at startup, so a test fails when the model and a worker stop
 * agreeing on a job type, a variable name or a value. What these tests cannot say is how the real engine behaves: for
 * that there are the process tests in {@code src/integration-test}, which need Docker.
 */
class OrderFulfillmentFlowTest {

    private static final String MODEL = "bpmn/day14_order_fulfillment.bpmn";
    private static final List<String> HAPPY_PATH = List.of("StartEvent_OrderPlaced", "Task_ValidateCustomer",
            "Gateway_CustomerValid", "Task_ReserveInventory", "Gateway_StockReserved", "Task_ChargePayment",
            "Gateway_PaymentApproved", "EndEvent_OrderFulfilled");

    private final PaymentClient payments = mock(PaymentClient.class);
    private InMemoryInventory stock;
    private InventoryService inventory;
    private ModelWalker walker;

    @BeforeEach
    void wireTheWorkersIntoTheModel() {
        stock = new InMemoryInventory(Map.of("BOLT-10", 10, "NUT-20", 1));
        // A mock that passes every call on to the real inventory, so calls can be verified and the stock still moves.
        inventory = mock(InventoryService.class, AdditionalAnswers.delegatesTo(stock));
        when(payments.charge(any(PaymentRequest.class), anyString()))
                .thenReturn(new PaymentResponse("pay-1", PaymentResponse.Status.APPROVED, null));

        CustomerValidationJobs customers = new CustomerValidationJobs(new CustomerValidator());
        OrderJobs orders = new OrderJobs(inventory);
        PaymentJobs charges = new PaymentJobs(payments);
        walker = ModelWalker.fromClasspath(MODEL)
                .worker(CustomerValidationJobs.JOB_TYPE, variables -> customers.validateCustomer(object(variables, "customer"), 1L, 100L))
                .worker(OrderJobs.JOB_TYPE, variables -> orders.reserveInventory(object(variables, "order"), 2L, 100L))
                .worker(PaymentJobs.JOB_TYPE, variables -> charges.processPayment(object(variables, "order"), 3L, 100L));
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> object(Map<String, Object> variables, String name) {
        return (Map<String, Object>) variables.get(name);
    }

    private static Map<String, Object> customer(String email) {
        Map<String, Object> customer = new HashMap<>();
        customer.put("customerId", "C-1001");
        customer.put("name", "Asha Rao");
        customer.put("email", email);
        customer.put("country", "IN");
        return customer;
    }

    private static Map<String, Object> order(String orderId, String sku, int quantity) {
        Map<String, Object> order = new HashMap<>();
        order.put("orderId", orderId);
        order.put("customerId", "C-1001");
        order.put("amount", 1499.5);
        order.put("currency", "INR");
        order.put("items", List.of(Map.of("sku", sku, "quantity", quantity)));
        return order;
    }

    private static Map<String, Object> start(Map<String, Object> customer, Map<String, Object> order) {
        return Map.of("customer", customer, "order", order);
    }

    private static Map<String, Object> goodOrder(String orderId) {
        return start(customer("asha@example.com"), order(orderId, "BOLT-10", 2));
    }

    @Test
    void aGoodOrderIsFulfilledThroughAllThreeWorkersInTheOrderOfTheModel() {
        Ended ended = assertInstanceOf(Ended.class, walker.run(goodOrder("A-1001")));

        assertEquals("EndEvent_OrderFulfilled", ended.endEventId());
        assertEquals(HAPPY_PATH, ended.path());
        assertEquals(true, ended.variables().get("customerValid"));
        assertEquals("RESERVED", ended.variables().get("reservationStatus"));
        assertEquals("APPROVED", ended.variables().get("paymentStatus"));
        assertEquals(8, stock.available("BOLT-10"));

        // The stock is taken before the money, and the charge carries the key built from the order id.
        InOrder inOrder = inOrder(inventory, payments);
        inOrder.verify(inventory).reserve(any(OrderRequest.class));
        ArgumentCaptor<PaymentRequest> charged = ArgumentCaptor.forClass(PaymentRequest.class);
        inOrder.verify(payments).charge(charged.capture(), eq("order-A-1001"));
        assertEquals("1499.50", charged.getValue().amount().toString());
        assertEquals("INR", charged.getValue().currency());
    }

    @Test
    void anInvalidCustomerEndsTheOrderBeforeStockOrMoneyAreTouched() {
        Ended ended = assertInstanceOf(Ended.class,
                walker.run(start(customer(null), order("A-1002", "BOLT-10", 2))));

        assertEquals("EndEvent_CustomerRejected", ended.endEventId());
        assertEquals(List.of("StartEvent_OrderPlaced", "Task_ValidateCustomer", "Gateway_CustomerValid",
                "EndEvent_CustomerRejected"), ended.path());
        assertEquals(false, ended.variables().get("customerValid"));
        assertEquals(List.of("email is required"), ended.variables().get("customerValidationErrors"));
        verifyNoInteractions(inventory, payments);
        assertEquals(10, stock.available("BOLT-10"));
    }

    @Test
    void anOrderThatCannotBeFilledNeverReachesThePaymentApi() {
        Ended ended = assertInstanceOf(Ended.class,
                walker.run(start(customer("asha@example.com"), order("A-1003", "NUT-20", 5))));

        assertEquals("EndEvent_OutOfStock", ended.endEventId());
        assertEquals("OUT_OF_STOCK", ended.variables().get("reservationStatus"));
        assertNull(ended.variables().get("reservationId"));
        assertTrue(String.valueOf(ended.variables().get("reservationReason")).contains("NUT-20"));
        verifyNoInteractions(payments);
        assertEquals(1, stock.available("NUT-20"), "a short order leaves the stock alone");
    }

    @Test
    void aDeclinedPaymentEndsAtItsOwnEndEventAndTheStockStaysReserved() {
        when(payments.charge(any(PaymentRequest.class), anyString()))
                .thenReturn(new PaymentResponse("pay-2", PaymentResponse.Status.DECLINED, "limit exceeded"));

        Ended ended = assertInstanceOf(Ended.class, walker.run(goodOrder("A-1004")));

        assertEquals("EndEvent_PaymentDeclined", ended.endEventId());
        assertEquals("DECLINED", ended.variables().get("paymentStatus"));
        assertEquals("limit exceeded", ended.variables().get("paymentDeclineReason"));
        // Known gap, written down on purpose: nothing releases the reservation yet. The compensation of day 26 will.
        assertEquals(8, stock.available("BOLT-10"));
    }

    @Test
    void aRefusedChargeIsABpmnErrorCaughtByTheBoundaryEvent() {
        when(payments.charge(any(PaymentRequest.class), anyString()))
                .thenThrow(new PaymentApiException("payment API answered HTTP 422", 422));

        Ended ended = assertInstanceOf(Ended.class, walker.run(goodOrder("A-1005")));

        assertEquals("EndEvent_NeedsReview", ended.endEventId());
        assertTrue(ended.path().contains("BoundaryEvent_PaymentRejected"));
        assertEquals("payment API answered HTTP 422", ended.variables().get("paymentFailureReason"));
        assertNull(ended.variables().get("paymentStatus"), "the task never completed, so it set no status");
    }

    @Test
    void aTemporaryApiFailureLeavesTheInstanceAtTheChargeTaskWithARetryToCome() {
        when(payments.charge(any(PaymentRequest.class), anyString()))
                .thenThrow(new PaymentApiException("payment API answered HTTP 503", 503));

        Failed failed = assertInstanceOf(Failed.class, walker.run(goodOrder("A-1006")));

        assertEquals("Task_ChargePayment", failed.elementId());
        JobError error = assertInstanceOf(JobError.class, failed.error());
        assertNull(error.getRetries(), "null means: the starter sends the job's retries minus one");
        assertEquals(8, stock.available("BOLT-10"));
    }

    @Test
    void aBrokenOrderIsAnIncidentAtTheFirstTaskThatReadsItAndNothingIsCharged() {
        Map<String, Object> broken = order("A-1007", "BOLT-10", 2);
        broken.remove("items");

        Failed failed = assertInstanceOf(Failed.class, walker.run(start(customer("asha@example.com"), broken)));

        assertEquals("Task_ReserveInventory", failed.elementId());
        assertEquals(0, assertInstanceOf(JobError.class, failed.error()).getRetries());
        verifyNoInteractions(payments);
    }

    @Test
    void theSameOrderTwiceTakesTheStockOnceAndSendsTheSameIdempotencyKey() {
        Ended first = assertInstanceOf(Ended.class, walker.run(goodOrder("A-1008")));
        Ended second = assertInstanceOf(Ended.class, walker.run(goodOrder("A-1008")));

        assertEquals("EndEvent_OrderFulfilled", second.endEventId());
        assertEquals(first.variables().get("reservationId"), second.variables().get("reservationId"));
        assertNotNull(second.variables().get("reservationId"));
        assertEquals(8, stock.available("BOLT-10"), "two deliveries, one reservation");
        verify(inventory, times(2)).reserve(any(OrderRequest.class));
        verify(payments, times(2)).charge(any(PaymentRequest.class), eq("order-A-1008"));
    }

    @Test
    void aReusedOrderIdWithOtherQuantitiesIsAnIncidentAndChargesNothingMore() {
        assertInstanceOf(Ended.class, walker.run(goodOrder("A-1009")));

        Failed failed = assertInstanceOf(Failed.class,
                walker.run(start(customer("asha@example.com"), order("A-1009", "BOLT-10", 5))));

        assertEquals("Task_ReserveInventory", failed.elementId());
        assertEquals(0, assertInstanceOf(JobError.class, failed.error()).getRetries());
        verify(payments, times(1)).charge(any(PaymentRequest.class), anyString());
        assertEquals(8, stock.available("BOLT-10"));
    }
}
