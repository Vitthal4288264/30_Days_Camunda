package io.github.vitthal4288264.camunda30.model;

import io.camunda.client.annotation.Deployment;
import io.camunda.client.annotation.JobWorker;
import io.github.vitthal4288264.camunda30.spring.CustomerValidationJobs;
import io.github.vitthal4288264.camunda30.spring.OrderJobs;
import io.github.vitthal4288264.camunda30.spring.PaymentJobs;
import io.github.vitthal4288264.camunda30.spring.ProcessDeployment;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * What the packaged model promises and what the packaged workers deliver, compared without running anything.
 *
 * <p>The failures this catches are the quiet kind: a job type that differs by one letter makes an instance wait at the
 * task for ever, and a typo in the deployment path only shows when the application starts against a cluster.
 */
class ModelContractTest {

    private static final List<Class<?>> WORKER_CLASSES =
            List.of(CustomerValidationJobs.class, OrderJobs.class, PaymentJobs.class);

    private static final String CLASSPATH = "classpath:";

    private static List<JobWorker> workers() {
        List<JobWorker> workers = new ArrayList<>();
        for (Class<?> type : WORKER_CLASSES) {
            for (Method method : type.getDeclaredMethods()) {
                JobWorker worker = method.getAnnotation(JobWorker.class);
                if (worker != null) {
                    workers.add(worker);
                }
            }
        }
        return workers;
    }

    private static ModelWalker model() {
        return ModelWalker.fromClasspath(ProcessDeployment.MODEL.substring(CLASSPATH.length()));
    }

    @Test
    void theModelsServiceTasksAndTheApplicationsWorkersUseTheSameJobTypes() {
        Set<String> inTheModel = new TreeSet<>(model().jobTypes());
        Set<String> inTheCode = new TreeSet<>();
        workers().forEach(worker -> inTheCode.add(worker.type()));

        assertEquals(inTheCode, inTheModel,
                "a task without a worker waits for ever, a worker without a task never gets a job");
        assertEquals(Set.of("validate-customer", "reserve-inventory", "process-payment"), inTheModel);
    }

    @Test
    void eachWorkerMethodHasItsOwnWorkerName() {
        List<String> names = workers().stream().map(JobWorker::name).toList();

        assertEquals(WORKER_CLASSES.size(), names.size(), "one worker method per class");
        assertEquals(names.size(), new TreeSet<>(names).size(), "worker names must differ: " + names);
        assertTrue(names.stream().noneMatch(String::isBlank));
    }

    @Test
    void theErrorTheBoundaryEventCatchesIsTheOneThePaymentWorkerThrows() {
        assertEquals(List.of(PaymentJobs.PAYMENT_REJECTED_ERROR), model().caughtErrorCodes());
    }

    @Test
    void theDeploymentAnnotationNamesAModelThatIsInTheJarAndHoldsTheProcessTheNotesTalkAbout() {
        Deployment deployment = ProcessDeployment.class.getAnnotation(Deployment.class);

        assertNotNull(deployment, "the starter finds the model by this annotation");
        assertEquals(List.of(ProcessDeployment.MODEL), List.of(deployment.resources()));
        assertTrue(ProcessDeployment.MODEL.startsWith(CLASSPATH));
        String resource = ProcessDeployment.MODEL.substring(CLASSPATH.length());
        assertNotNull(ProcessDeployment.class.getClassLoader().getResource(resource), resource + " is not on the classpath");
        assertEquals(ProcessDeployment.PROCESS_ID, model().processId());
    }
}
