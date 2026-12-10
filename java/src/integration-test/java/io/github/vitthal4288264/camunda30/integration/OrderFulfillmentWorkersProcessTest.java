package io.github.vitthal4288264.camunda30.integration;

import io.camunda.client.CamundaClient;
import io.camunda.client.api.response.ProcessInstanceEvent;
import io.camunda.process.test.api.CamundaSpringProcessTest;
import io.github.vitthal4288264.camunda30.payment.PaymentApiException;
import io.github.vitthal4288264.camunda30.payment.PaymentClient;
import io.github.vitthal4288264.camunda30.payment.PaymentRequest;
import io.github.vitthal4288264.camunda30.payment.PaymentResponse;
import io.github.vitthal4288264.camunda30.spring.ProcessDeployment;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static io.camunda.process.test.api.CamundaAssert.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

/**
 * The real workers and the real model on a real engine. Only the payment API is a mock.
 *
 * <p>This is the test that can tell what the offline tests cannot: that the starter finds the workers, that a variable
 * arrives in the form the worker expects, and that a job failure becomes an incident. Order ids are unique per test
 * because the inventory lives as long as the Spring context and remembers every order.
 *
 * <p>Needs Docker. Run it with {@code mvn -Pintegration test -Dtest='*ProcessTest'}. It has not been run by the author of
 * this file on the day it was written: the sandbox had no Docker daemon.
 */
@SpringBootTest(
        classes = ProcessTestApplication.class,
        properties = "inventory.seed=BOLT-10=20,NUT-20=1")
@CamundaSpringProcessTest
class OrderFulfillmentWorkersProcessTest {

    @Autowired private CamundaClient client;
    @Autowired private PaymentClient payments;

    @BeforeEach
    void approveEveryCharge() {
        Mockito.reset(payments);
        when(payments.charge(any(PaymentRequest.class), anyString()))
                .thenReturn(new PaymentResponse("pay-1", PaymentResponse.Status.APPROVED, null));
    }

    private ProcessInstanceEvent startOrder(String orderId, String sku, int quantity, String email) {
        Map<String, Object> customer = new HashMap<>();
        customer.put("customerId", "C-1001");
        customer.put("name", "Asha Rao");
        customer.put("email", email);
        customer.put("country", "IN");
        Map<String, Object> order = new HashMap<>();
        order.put("orderId", orderId);
        order.put("customerId", "C-1001");
        order.put("amount", 1499.5);
        order.put("currency", "INR");
        order.put("items", List.of(Map.of("sku", sku, "quantity", quantity)));
        return client.newCreateInstanceCommand()
                .bpmnProcessId(ProcessDeployment.PROCESS_ID)
                .latestVersion()
                .variables(Map.of("customer", customer, "order", order))
                .send()
                .join();
    }

    @Test
    void aGoodOrderRunsThroughAllThreeWorkers() {
        ProcessInstanceEvent instance = startOrder("IT-1001", "BOLT-10", 2, "asha@example.com");

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElementsInOrder(
                "Task_ValidateCustomer", "Task_ReserveInventory", "Task_ChargePayment", "EndEvent_OrderFulfilled");
        assertThat(instance).hasVariable("reservationStatus", "RESERVED");
        assertThat(instance).hasVariable("paymentStatus", "APPROVED");
        verify(payments).charge(any(PaymentRequest.class), eq("order-IT-1001"));
    }

    @Test
    void anInvalidCustomerIsRejectedWithoutTouchingStockOrPayment() {
        ProcessInstanceEvent instance = startOrder("IT-1002", "BOLT-10", 2, "not-an-address");

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElements("EndEvent_CustomerRejected");
        assertThat(instance).hasVariable("customerValid", false);
        verifyNoInteractions(payments);
    }

    @Test
    void anOrderBeyondTheStockEndsOutOfStockAndIsNeverCharged() {
        ProcessInstanceEvent instance = startOrder("IT-1003", "NUT-20", 5, "asha@example.com");

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElements("EndEvent_OutOfStock");
        assertThat(instance).hasVariable("reservationStatus", "OUT_OF_STOCK");
        verifyNoInteractions(payments);
    }

    @Test
    void aDeclinedPaymentEndsAtTheDeclinedEvent() {
        when(payments.charge(any(PaymentRequest.class), anyString()))
                .thenReturn(new PaymentResponse("pay-2", PaymentResponse.Status.DECLINED, "limit exceeded"));

        ProcessInstanceEvent instance = startOrder("IT-1004", "BOLT-10", 1, "asha@example.com");

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElements("EndEvent_PaymentDeclined");
        assertThat(instance).hasVariable("paymentDeclineReason", "limit exceeded");
    }

    @Test
    void aRefusedChargeBecomesABpmnErrorTheBoundaryEventCatches() {
        when(payments.charge(any(PaymentRequest.class), anyString()))
                .thenThrow(new PaymentApiException("payment API answered HTTP 422", 422));

        ProcessInstanceEvent instance = startOrder("IT-1005", "BOLT-10", 1, "asha@example.com");

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElements("BoundaryEvent_PaymentRejected", "EndEvent_NeedsReview");
        assertThat(instance).hasVariable("paymentFailureReason", "payment API answered HTTP 422");
    }

    @Test
    void aBrokenOrderRaisesAnIncidentAtOnce() {
        Map<String, Object> customer = Map.of(
                "customerId", "C-1001", "name", "Asha Rao", "email", "asha@example.com", "country", "IN");
        ProcessInstanceEvent instance = client.newCreateInstanceCommand()
                .bpmnProcessId(ProcessDeployment.PROCESS_ID)
                .latestVersion()
                .variables(Map.of("customer", customer, "order", Map.of("orderId", "IT-1006")))
                .send()
                .join();

        assertThat(instance).isActive();
        assertThat(instance).hasActiveIncidents();
        assertThat(instance).hasActiveElements("Task_ReserveInventory");
        verifyNoInteractions(payments);
    }
}
