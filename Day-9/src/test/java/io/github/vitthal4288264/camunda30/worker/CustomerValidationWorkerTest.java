package io.github.vitthal4288264.camunda30.worker;

import io.camunda.client.CamundaClient;
import io.camunda.client.api.CamundaFuture;
import io.camunda.client.api.command.CompleteJobCommandStep1;
import io.camunda.client.api.response.ActivatedJob;
import io.camunda.client.api.response.CompleteJobResponse;
import io.camunda.client.api.worker.JobClient;
import io.camunda.client.api.worker.JobWorker;
import io.camunda.client.api.worker.JobWorkerBuilderStep1;
import io.github.vitthal4288264.camunda30.validation.CustomerValidator;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.Mockito.RETURNS_SELF;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/** The client is mocked: these tests show which commands the worker issues, not how a cluster answers them. */
class CustomerValidationWorkerTest {

    private final CustomerValidationWorker worker = new CustomerValidationWorker(new CustomerValidator());

    private final JobClient jobClient = mock(JobClient.class);
    private final ActivatedJob job = mock(ActivatedJob.class);
    private final CompleteJobCommandStep1 complete = mock(CompleteJobCommandStep1.class);
    @SuppressWarnings("unchecked")
    private final CamundaFuture<CompleteJobResponse> sent = mock(CamundaFuture.class);

    @BeforeEach
    void wireTheCompleteCommand() {
        when(jobClient.newCompleteCommand(job)).thenReturn(complete);
        when(complete.variables(anyMap())).thenReturn(complete);
        when(complete.send()).thenReturn(sent);
    }

    private void jobCarries(Map<String, Object> variables) {
        when(job.getVariablesAsMap()).thenReturn(variables);
    }

    private void verifyCompletedWith(boolean valid, List<String> errors) {
        Map<String, Object> expected = Map.of("customerValid", valid, "customerValidationErrors", errors);
        verify(complete).variables(expected);
        verify(complete).send();
        verify(sent).join();
        verify(jobClient, never()).newFailCommand(job);
    }

    @Test
    void completesTheJobForAValidCustomer() {
        jobCarries(Map.of("customer", Map.of(
                "customerId", "C-1001", "name", "Asha Rao", "email", "asha.rao@example.com", "country", "IN")));

        worker.handle(jobClient, job);

        verifyCompletedWith(true, List.of());
    }

    @Test
    void completesRatherThanFailsForAnInvalidCustomer() {
        jobCarries(Map.of("customer", Map.of(
                "customerId", "C-1002", "name", "Ola Nordmann", "email", "ola", "country", "NO")));

        worker.handle(jobClient, job);

        verifyCompletedWith(false, List.of("email is not a valid address"));
    }

    @Test
    void throwsWhenThereIsNoCustomerVariable() {
        jobCarries(Map.of());

        assertThrows(IllegalArgumentException.class, () -> worker.handle(jobClient, job));

        verify(jobClient, never()).newCompleteCommand(job);
    }

    @Test
    void throwsWhenTheCustomerIsNotAnObject() {
        jobCarries(Map.of("customer", "Asha Rao"));

        assertThrows(IllegalArgumentException.class, () -> worker.handle(jobClient, job));

        verify(jobClient, never()).newCompleteCommand(job);
    }

    @Test
    void letsAFailedCompletionReachTheClient() {
        jobCarries(Map.of("customer", Map.of()));
        IllegalStateException rejected = new IllegalStateException("completion rejected");
        when(sent.join()).thenThrow(rejected);

        assertSame(rejected, assertThrows(IllegalStateException.class, () -> worker.handle(jobClient, job)));
    }

    @Test
    void opensAWorkerForItsJobType() {
        CamundaClient client = mock(CamundaClient.class);
        JobWorkerBuilderStep1 step1 = mock(JobWorkerBuilderStep1.class);
        JobWorkerBuilderStep1.JobWorkerBuilderStep2 step2 =
                mock(JobWorkerBuilderStep1.JobWorkerBuilderStep2.class);
        JobWorkerBuilderStep1.JobWorkerBuilderStep3 step3 =
                mock(JobWorkerBuilderStep1.JobWorkerBuilderStep3.class, RETURNS_SELF);
        JobWorker opened = mock(JobWorker.class);
        when(client.newWorker()).thenReturn(step1);
        when(step1.jobType("validate-customer")).thenReturn(step2);
        when(step2.handler(worker)).thenReturn(step3);
        when(step3.open()).thenReturn(opened);

        assertSame(opened, worker.open(client));

        verify(step3).name("customer-validation-java");
        verify(step3).timeout(Duration.ofSeconds(30));
        verify(step3).maxJobsActive(10);
        verify(step3).fetchVariables("customer");
    }
}
