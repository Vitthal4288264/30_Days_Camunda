package io.github.vitthal4288264.camunda30.worker;

import io.camunda.client.CamundaClient;
import io.camunda.client.api.response.ActivatedJob;
import io.camunda.client.api.worker.JobClient;
import io.camunda.client.api.worker.JobHandler;
import io.camunda.client.api.worker.JobWorker;
import io.github.vitthal4288264.camunda30.validation.CustomerValidator;
import io.github.vitthal4288264.camunda30.validation.ValidationResult;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.time.Duration;
import java.util.Map;

/**
 * Works jobs of type {@value #JOB_TYPE}: validates the {@code customer} variable and completes the job with
 * {@code customerValid} and {@code customerValidationErrors}.
 *
 * <p>A customer that breaks a rule is a normal result, so the job is completed. A job without a
 * {@code customer} object is a fault in the process data: the handler throws, and the Java client then fails
 * the job with one retry fewer. With no retries left the cluster raises an incident.
 *
 * <p>The handler keeps no state between jobs, so it can be called from several threads, and running it twice
 * for the same job gives the same variables.
 */
public final class CustomerValidationWorker implements JobHandler {

    public static final String JOB_TYPE = "validate-customer";
    public static final String WORKER_NAME = "customer-validation-java";
    public static final String CUSTOMER_VARIABLE = "customer";
    public static final String VALID_VARIABLE = "customerValid";
    public static final String ERRORS_VARIABLE = "customerValidationErrors";

    /** How long an activated job stays reserved for this worker. */
    static final Duration JOB_TIMEOUT = Duration.ofSeconds(30);

    /** How many jobs this worker holds at once. */
    static final int MAX_JOBS_ACTIVE = 10;

    private static final Logger LOG = LoggerFactory.getLogger(CustomerValidationWorker.class);

    private final CustomerValidator validator;

    public CustomerValidationWorker(CustomerValidator validator) {
        this.validator = validator;
    }

    /** Starts asking the cluster for jobs. The caller owns the returned worker and must close it. */
    public JobWorker open(CamundaClient client) {
        return client.newWorker()
                .jobType(JOB_TYPE)
                .handler(this)
                .name(WORKER_NAME)
                .timeout(JOB_TIMEOUT)
                .maxJobsActive(MAX_JOBS_ACTIVE)
                .fetchVariables(CUSTOMER_VARIABLE)
                .open();
    }

    @Override
    public void handle(JobClient client, ActivatedJob job) {
        Object customer = job.getVariablesAsMap().get(CUSTOMER_VARIABLE);
        if (!(customer instanceof Map<?, ?> fields)) {
            throw new IllegalArgumentException(
                    "variable '" + CUSTOMER_VARIABLE + "' is missing or is not an object");
        }
        ValidationResult result = validator.validate(fields);
        Map<String, Object> variables = Map.of(
                VALID_VARIABLE, result.valid(),
                ERRORS_VARIABLE, result.errors());
        client.newCompleteCommand(job)
                .variables(variables)
                .send()
                .join();
        LOG.info("job {} of process instance {} completed, {}={}",
                job.getKey(), job.getProcessInstanceKey(), VALID_VARIABLE, result.valid());
    }
}
