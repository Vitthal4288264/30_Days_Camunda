package io.github.vitthal4288264.camunda30.integration;

import io.github.vitthal4288264.camunda30.payment.PaymentClient;
import io.github.vitthal4288264.camunda30.spring.CustomerValidationJobs;
import io.github.vitthal4288264.camunda30.spring.InventoryConfiguration;
import io.github.vitthal4288264.camunda30.spring.OrderJobs;
import io.github.vitthal4288264.camunda30.spring.PaymentJobs;
import io.github.vitthal4288264.camunda30.spring.ProcessDeployment;
import io.github.vitthal4288264.camunda30.spring.WorkerConfiguration;
import org.mockito.Mockito;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;

/**
 * The application the process tests start: the three workers, the inventory, and the model deployment of the real
 * application, with one change. The payment API is a Mockito mock, so no HTTP call leaves the test.
 *
 * <p>Camunda Process Test asks for a minimal test application in another package than the real one, because it does not
 * run {@code @PostConstruct} methods or a {@code CommandLineRunner} before each test (see the getting-started page of
 * Camunda Process Test). That is why this class lists what it needs with {@code @Import} and does not scan the package
 * of {@code SpringWorkerApplication}.
 */
@SpringBootApplication
@Import({
        CustomerValidationJobs.class,
        OrderJobs.class,
        PaymentJobs.class,
        WorkerConfiguration.class,
        InventoryConfiguration.class,
        ProcessDeployment.class
})
public class ProcessTestApplication {

    @Bean
    PaymentClient paymentClient() {
        return Mockito.mock(PaymentClient.class);
    }
}
