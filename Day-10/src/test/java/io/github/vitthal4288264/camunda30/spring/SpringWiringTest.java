package io.github.vitthal4288264.camunda30.spring;

import io.github.vitthal4288264.camunda30.validation.CustomerValidator;
import org.junit.jupiter.api.Test;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.Configuration;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTimeoutPreemptively;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Dependency injection checked with a plain Spring context. Neither the Spring Boot auto-configuration nor the
 * Camunda client is started, so no cluster is needed and no job worker is opened.
 */
class SpringWiringTest {

    @Test
    void theContextInjectsTheValidatorBeanIntoTheWorkerBean() {
        try (AnnotationConfigApplicationContext context =
                     new AnnotationConfigApplicationContext(WorkerConfiguration.class, CustomerValidationJobs.class)) {
            assertEquals(1, context.getBeansOfType(CustomerValidator.class).size());

            Map<String, Object> customer = new HashMap<>();
            customer.put("customerId", "C-1001");
            customer.put("name", "Asha Rao");
            customer.put("email", "asha.rao@example.com");
            customer.put("country", "IN");
            Map<String, Object> result = context.getBean(CustomerValidationJobs.class)
                    .validateCustomer(customer, 1L, 2L);

            assertEquals(Map.of("customerValid", true, "customerValidationErrors", List.of()), result);
        }
    }

    /** Component scanning starts in the package of the application class, so the beans must live at or below it. */
    @Test
    void theApplicationClassScansThePackageWithTheBeans() {
        String root = SpringWorkerApplication.class.getPackageName();

        assertNotNull(SpringWorkerApplication.class.getAnnotation(SpringBootApplication.class));
        assertNotNull(CustomerValidationJobs.class.getAnnotation(Component.class));
        assertNotNull(WorkerConfiguration.class.getAnnotation(Configuration.class));
        assertTrue(CustomerValidationJobs.class.getPackageName().startsWith(root));
        assertTrue(WorkerConfiguration.class.getPackageName().startsWith(root));
    }

    @Test
    void awaitCloseReturnsOnceTheContextIsClosed() throws Exception {
        AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext(WorkerConfiguration.class);
        CompletableFuture<Void> waiting = CompletableFuture.runAsync(() -> {
            try {
                SpringWorkerApplication.awaitClose(context);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException(e);
            }
        });

        context.close();

        waiting.get(10, TimeUnit.SECONDS);
    }

    @Test
    void awaitCloseReturnsAtOnceForAContextThatIsAlreadyClosed() {
        AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext(WorkerConfiguration.class);
        context.close();

        assertTimeoutPreemptively(Duration.ofSeconds(10), () -> SpringWorkerApplication.awaitClose(context));
    }
}
