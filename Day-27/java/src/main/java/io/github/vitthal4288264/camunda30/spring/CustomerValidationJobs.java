package io.github.vitthal4288264.camunda30.spring;

import io.camunda.client.annotation.JobKey;
import io.camunda.client.annotation.JobWorker;
import io.camunda.client.annotation.ProcessInstanceKey;
import io.camunda.client.annotation.Variable;
import io.github.vitthal4288264.camunda30.validation.CustomerValidator;
import io.github.vitthal4288264.camunda30.validation.ValidationResult;
import io.github.vitthal4288264.camunda30.worker.CustomerValidationWorker;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * The day 9 worker, written the Spring way: a method on a bean instead of a {@code JobHandler} that opens its own
 * worker.
 *
 * <p>What Spring and the Camunda starter do here, compared with day 9:
 * <ul>
 *   <li>the validator arrives through the constructor;</li>
 *   <li>the starter opens the worker for the job type and closes it on shutdown;</li>
 *   <li>the {@code customer} variable is injected, and it is the only variable fetched;</li>
 *   <li>the returned map is sent as the variables of a complete command (auto-complete is on by default);</li>
 *   <li>an exception fails the job through the client's default handling.</li>
 * </ul>
 *
 * <p>Timeout and the number of jobs held at once are not set here. They are operational settings and live in
 * {@code application.yaml}, under {@code camunda.client.worker.override}.
 */
@Component
public class CustomerValidationJobs {

    /** Same job type as the day 9 worker and the model, so the same process can use either application. */
    public static final String JOB_TYPE = CustomerValidationWorker.JOB_TYPE;
    public static final String WORKER_NAME = "customer-validation-spring";
    public static final String CUSTOMER_VARIABLE = CustomerValidationWorker.CUSTOMER_VARIABLE;
    public static final String VALID_VARIABLE = CustomerValidationWorker.VALID_VARIABLE;
    public static final String ERRORS_VARIABLE = CustomerValidationWorker.ERRORS_VARIABLE;

    private static final Logger LOG = LoggerFactory.getLogger(CustomerValidationJobs.class);

    private final CustomerValidator validator;

    public CustomerValidationJobs(CustomerValidator validator) {
        this.validator = validator;
    }

    /**
     * Validates the customer and returns the variables to set on the process instance.
     *
     * <p>A customer that breaks a rule is a normal result. A missing {@code customer} is a fault in the process
     * data, so this method throws and the job is failed with one retry fewer.
     *
     * <p>{@code @Variable} has an {@code optional} attribute that defaults to {@code true}, and a GitHub issue on
     * the starter says a variable that does not exist arrives as {@code null}. That is the case handled below. What
     * the starter does with a value that is not an object was not checked; I expect its conversion to throw, which
     * fails the job as well.
     */
    @JobWorker(type = JOB_TYPE, name = WORKER_NAME)
    public Map<String, Object> validateCustomer(
            @Variable(name = CUSTOMER_VARIABLE) Map<String, Object> customer,
            @JobKey long jobKey,
            @ProcessInstanceKey long processInstanceKey) {
        if (customer == null) {
            throw new IllegalArgumentException(
                    "variable '" + CUSTOMER_VARIABLE + "' is missing or is not an object");
        }
        ValidationResult result = validator.validate(customer);
        LOG.info("job {} of process instance {} handled, {}={}",
                jobKey, processInstanceKey, VALID_VARIABLE, result.valid());
        return Map.of(
                VALID_VARIABLE, result.valid(),
                ERRORS_VARIABLE, result.errors());
    }
}
