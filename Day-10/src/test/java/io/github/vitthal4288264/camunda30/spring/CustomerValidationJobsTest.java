package io.github.vitthal4288264.camunda30.spring;

import io.camunda.client.annotation.JobKey;
import io.camunda.client.annotation.JobWorker;
import io.camunda.client.annotation.ProcessInstanceKey;
import io.camunda.client.annotation.Variable;
import io.github.vitthal4288264.camunda30.validation.CustomerValidator;
import org.junit.jupiter.api.Test;

import java.lang.annotation.Annotation;
import java.lang.reflect.Method;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The worker method called directly, the way a unit test needs no cluster and no Spring context. */
class CustomerValidationJobsTest {

    private static final long JOB_KEY = 2251799813685249L;
    private static final long PROCESS_INSTANCE_KEY = 2251799813685251L;

    private final CustomerValidationJobs jobs = new CustomerValidationJobs(new CustomerValidator());

    private static Map<String, Object> customer(String email, String country) {
        Map<String, Object> customer = new HashMap<>();
        customer.put("customerId", "C-1001");
        customer.put("name", "Asha Rao");
        customer.put("email", email);
        customer.put("country", country);
        return customer;
    }

    @Test
    void returnsTheVariablesForAValidCustomer() {
        Map<String, Object> result = jobs.validateCustomer(
                customer("asha.rao@example.com", "IN"), JOB_KEY, PROCESS_INSTANCE_KEY);

        assertEquals(Map.of("customerValid", true, "customerValidationErrors", List.of()), result);
    }

    @Test
    void reportsEveryBrokenRuleAsAResultAndDoesNotThrow() {
        Map<String, Object> result = jobs.validateCustomer(customer("ola", "XX"), JOB_KEY, PROCESS_INSTANCE_KEY);

        assertEquals(false, result.get("customerValid"));
        assertEquals(List.of("email is not a valid address",
                        "country must be a two-letter ISO 3166 code in upper case"),
                result.get("customerValidationErrors"));
    }

    @Test
    void doesNotCopyCustomerValuesIntoTheResult() {
        Map<String, Object> result = jobs.validateCustomer(
                customer("not-an-email@@example", "IN"), JOB_KEY, PROCESS_INSTANCE_KEY);

        assertFalse(result.toString().contains("not-an-email"));
        assertFalse(result.toString().contains("Asha"));
    }

    @Test
    void throwsWhenThereIsNoCustomerSoTheClientFailsTheJob() {
        IllegalArgumentException thrown = assertThrows(IllegalArgumentException.class,
                () -> jobs.validateCustomer(null, JOB_KEY, PROCESS_INSTANCE_KEY));

        assertTrue(thrown.getMessage().contains("'customer'"));
    }

    @Test
    void usesTheNamesTheModelAndTheDay9WorkerUse() {
        assertEquals("validate-customer", CustomerValidationJobs.JOB_TYPE);
        assertEquals("customer", CustomerValidationJobs.CUSTOMER_VARIABLE);
        assertEquals("customerValid", CustomerValidationJobs.VALID_VARIABLE);
        assertEquals("customerValidationErrors", CustomerValidationJobs.ERRORS_VARIABLE);
    }

    /** What the starter reads by reflection when it registers the worker. */
    @Test
    void declaresTheWorkerAndItsParametersWithTheStartersAnnotations() throws NoSuchMethodException {
        Method method = CustomerValidationJobs.class.getMethod(
                "validateCustomer", Map.class, long.class, long.class);

        JobWorker worker = method.getAnnotation(JobWorker.class);
        assertNotNull(worker, "@JobWorker is missing");
        assertEquals("validate-customer", worker.type());
        assertEquals("customer-validation-spring", worker.name());
        assertEquals(0, worker.autoComplete().length, "auto-complete should stay at the starter's default");
        assertEquals(0, worker.fetchVariables().length, "the variable to fetch comes from @Variable");

        Annotation[][] parameters = method.getParameterAnnotations();
        Variable variable = find(parameters[0], Variable.class);
        assertNotNull(variable, "@Variable is missing on the first parameter");
        assertEquals("customer", variable.name());
        assertNotNull(find(parameters[1], JobKey.class), "@JobKey is missing on the second parameter");
        assertNotNull(find(parameters[2], ProcessInstanceKey.class),
                "@ProcessInstanceKey is missing on the third parameter");
    }

    private static <A extends Annotation> A find(Annotation[] annotations, Class<A> type) {
        for (Annotation annotation : annotations) {
            if (type.isInstance(annotation)) {
                return type.cast(annotation);
            }
        }
        return null;
    }
}
