package io.github.vitthal4288264.camunda30.integration;

import io.camunda.client.CamundaClient;
import io.camunda.client.api.response.ProcessInstanceEvent;
import io.camunda.process.test.api.CamundaProcessTestContext;
import io.camunda.process.test.api.CamundaSpringProcessTest;
import io.github.vitthal4288264.camunda30.spring.ProcessDeployment;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;

import java.util.List;
import java.util.Map;

import static io.camunda.process.test.api.CamundaAssert.assertThat;

/**
 * The model on a real engine, with the workers switched off and replaced by mocks of Camunda Process Test.
 *
 * <p>This isolates the process from the code: it checks the gateways, the default flows and the error boundary event as the
 * engine runs them, whatever the workers do. The mocks answer with the variables the real workers set, so these answers
 * are the contract between model and workers; {@code ModelContractTest} and {@code OrderFulfillmentFlowTest} keep the real
 * workers to that contract without Docker.
 *
 * <p>Needs Docker (Camunda Process Test starts the engine in a container). Run it with
 * {@code mvn -Pintegration test -Dtest='*ProcessTest'}. It has not been run by the author of this file on the day it was
 * written: the sandbox had no Docker daemon.
 */
@SpringBootTest(
        classes = ProcessTestApplication.class,
        properties = "camunda.client.worker.defaults.enabled=false")
@CamundaSpringProcessTest
class OrderFulfillmentModelProcessTest {

    @Autowired private CamundaClient client;
    @Autowired private CamundaProcessTestContext context;

    private ProcessInstanceEvent startOrder() {
        return client.newCreateInstanceCommand()
                .bpmnProcessId(ProcessDeployment.PROCESS_ID)
                .latestVersion()
                .send()
                .join();
    }

    private void customerIs(boolean valid) {
        context.mockJobWorker("validate-customer").thenComplete(Map.of(
                "customerValid", valid, "customerValidationErrors", valid ? List.of() : List.of("email is required")));
    }

    private void stockIs(String status) {
        context.mockJobWorker("reserve-inventory").thenComplete(Map.of("reservationStatus", status));
    }

    @Test
    void anOrderWithAGoodCustomerStockAndPaymentIsFulfilled() {
        customerIs(true);
        stockIs("RESERVED");
        context.mockJobWorker("process-payment").thenComplete(Map.of("paymentStatus", "APPROVED"));

        ProcessInstanceEvent instance = startOrder();

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElementsInOrder(
                "Task_ValidateCustomer", "Task_ReserveInventory", "Task_ChargePayment", "EndEvent_OrderFulfilled");
    }

    @Test
    void aRejectedCustomerEndsTheOrderBeforeAnyStepAfterValidation() {
        customerIs(false);

        ProcessInstanceEvent instance = startOrder();

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElements("Task_ValidateCustomer", "EndEvent_CustomerRejected");
        assertThat(instance).hasNotActivatedElements("Task_ReserveInventory", "Task_ChargePayment");
    }

    @Test
    void noStockEndsTheOrderBeforeThePayment() {
        customerIs(true);
        stockIs("OUT_OF_STOCK");

        ProcessInstanceEvent instance = startOrder();

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElements("Task_ReserveInventory", "EndEvent_OutOfStock");
        assertThat(instance).hasNotActivatedElements("Task_ChargePayment");
    }

    @Test
    void aDeclinedPaymentTakesTheDefaultFlowOfTheGateway() {
        customerIs(true);
        stockIs("RESERVED");
        context.mockJobWorker("process-payment").thenComplete(Map.of("paymentStatus", "DECLINED"));

        ProcessInstanceEvent instance = startOrder();

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElements("Task_ChargePayment", "EndEvent_PaymentDeclined");
    }

    @Test
    void aRefusedChargeIsCaughtByTheBoundaryEventAndKeepsItsReason() {
        customerIs(true);
        stockIs("RESERVED");
        context.mockJobWorker("process-payment")
                .thenThrowBpmnError("PAYMENT_REJECTED", Map.of("paymentFailureReason", "the bank refused"));

        ProcessInstanceEvent instance = startOrder();

        assertThat(instance).isCompleted();
        assertThat(instance).hasCompletedElements("BoundaryEvent_PaymentRejected", "EndEvent_NeedsReview");
        assertThat(instance).hasVariable("paymentFailureReason", "the bank refused");
    }
}
