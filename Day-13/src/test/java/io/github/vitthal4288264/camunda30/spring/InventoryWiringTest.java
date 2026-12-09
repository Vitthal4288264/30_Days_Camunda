package io.github.vitthal4288264.camunda30.spring;

import io.github.vitthal4288264.camunda30.order.InMemoryInventory;
import io.github.vitthal4288264.camunda30.order.InventoryService;
import io.github.vitthal4288264.camunda30.worker.WorkerCapacity;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.core.env.MapPropertySource;

import java.time.Duration;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The inventory and the capacity check in a plain Spring context. No Camunda client is started. */
class InventoryWiringTest {

    private static AnnotationConfigApplicationContext context(Map<String, Object> properties, Class<?>... classes) {
        AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext();
        context.getEnvironment().getPropertySources().addFirst(new MapPropertySource("test", properties));
        context.register(classes);
        context.refresh();
        return context;
    }

    @Test
    void buildsTheInventoryFromTheSeedAndInjectsItIntoTheWorker() {
        try (AnnotationConfigApplicationContext context = context(
                Map.of("inventory.seed", "BOLT-10=100, NUT-20=5"), InventoryConfiguration.class, OrderJobs.class)) {
            InventoryService inventory = context.getBean(InventoryService.class);
            assertTrue(inventory instanceof InMemoryInventory);
            assertEquals(5, ((InMemoryInventory) inventory).available("NUT-20"));

            Map<String, Object> item = new HashMap<>();
            item.put("sku", "NUT-20");
            item.put("quantity", 2);
            Map<String, Object> order = new HashMap<>();
            order.put("orderId", "B-1");
            order.put("items", List.of(item));
            Map<String, Object> result = context.getBean(OrderJobs.class).reserveInventory(order, 1L, 2L);

            assertEquals("RESERVED", result.get("reservationStatus"));
            assertEquals(3, ((InMemoryInventory) inventory).available("NUT-20"));
        }
    }

    @Test
    void refusesToStartWithABrokenSeedOrWithoutOne() {
        assertThrows(RuntimeException.class,
                () -> context(Map.of("inventory.seed", "BOLT-10"), InventoryConfiguration.class).close());
        assertThrows(RuntimeException.class, () -> context(Map.of(), InventoryConfiguration.class).close());
    }

    @Test
    void checksThePaymentWorkerAgainstTheSettingsOfThisApplication() {
        Map<String, Object> properties = Map.of(
                "camunda.client.execution-threads", "4",
                "camunda.client.worker.override.process-payment.max-jobs-active", "4",
                "camunda.client.worker.override.process-payment.timeout", "PT60S",
                "payment.api.timeout", "PT10S");
        try (AnnotationConfigApplicationContext context = context(properties, CapacityConfiguration.class)) {
            WorkerCapacity.Report report = context.getBean(WorkerCapacity.Report.class);

            assertEquals("process-payment", report.worker());
            assertEquals(4, report.executionThreads());
            assertEquals(4, report.maxJobsActive());
            assertEquals(Duration.ofSeconds(60), report.jobTimeout());
            assertEquals(Duration.ofSeconds(10), report.handlerDuration());
            assertTrue(report.ok(), report.problems().toString());
        }
    }

    @Test
    void fallsBackToTheStartersDocumentedDefaultsAndThenHasSomethingToWarnAbout() {
        try (AnnotationConfigApplicationContext context = context(Map.of(), CapacityConfiguration.class)) {
            WorkerCapacity.Report report = context.getBean(WorkerCapacity.Report.class);

            assertEquals(1, report.executionThreads());
            assertEquals(32, report.maxJobsActive());
            assertEquals(Duration.ofMinutes(5), report.jobTimeout());
            assertEquals(Duration.ofSeconds(10), report.handlerDuration());
            assertFalse(report.ok());
            assertNotNull(report.problems().get(0));
        }
    }
}
