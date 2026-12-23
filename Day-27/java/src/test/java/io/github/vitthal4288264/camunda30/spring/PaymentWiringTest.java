package io.github.vitthal4288264.camunda30.spring;

import io.github.vitthal4288264.camunda30.payment.HttpPaymentClient;
import io.github.vitthal4288264.camunda30.payment.PaymentApiSettings;
import io.github.vitthal4288264.camunda30.payment.PaymentClient;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.core.env.MapPropertySource;

import java.net.URI;
import java.time.Duration;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The payment beans in a plain Spring context. Nothing is sent: building the client opens no connection. */
class PaymentWiringTest {

    private static AnnotationConfigApplicationContext context(Map<String, Object> properties) {
        AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext();
        context.getEnvironment().getPropertySources().addFirst(new MapPropertySource("test", properties));
        context.register(PaymentConfiguration.class, PaymentJobs.class);
        context.refresh();
        return context;
    }

    @Test
    void buildsTheClientFromThePropertiesAndInjectsItIntoTheWorker() {
        try (AnnotationConfigApplicationContext context = context(Map.of(
                "payment.api.base-url", "https://pay.example.com/api",
                "payment.api.token", "test-token",
                "payment.api.timeout", "PT3S"))) {
            assertEquals(
                    new PaymentApiSettings(URI.create("https://pay.example.com/api"), "test-token",
                            Duration.ofSeconds(3)),
                    context.getBean(PaymentApiSettings.class));
            assertTrue(context.getBean(PaymentClient.class) instanceof HttpPaymentClient);
            assertNotNull(context.getBean(PaymentJobs.class));
        }
    }

    @Test
    void worksWithoutATokenAndWithoutATimeout() {
        try (AnnotationConfigApplicationContext context =
                     context(Map.of("payment.api.base-url", "http://localhost:8089"))) {
            PaymentApiSettings settings = context.getBean(PaymentApiSettings.class);
            assertNull(settings.token());
            assertEquals(Duration.ofSeconds(10), settings.timeout());
        }
    }
}
