package io.github.vitthal4288264.camunda30.spring;

import io.github.vitthal4288264.camunda30.Concurrently;
import io.github.vitthal4288264.camunda30.order.InMemoryInventory;
import io.github.vitthal4288264.camunda30.order.InventoryService;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Random;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * The worker method called the way the Camunda client calls it: from a fixed pool of execution threads, several jobs
 * at the same moment, some of them for an order that was already handed out. A fixed pool of this test stands in for
 * {@code camunda.client.execution-threads}; the real client and its queue are not involved.
 */
class OrderJobsConcurrencyTest {

    private static Map<String, Object> order(String orderId, int quantity) {
        Map<String, Object> item = new HashMap<>();
        item.put("sku", "BOLT-10");
        item.put("quantity", quantity);
        Map<String, Object> order = new HashMap<>();
        order.put("orderId", orderId);
        order.put("items", List.of(item));
        return order;
    }

    /**
     * The handlers run on as many threads as the pool has: all of them at once, and never more. The first handlers
     * wait inside the inventory until the whole pool is there, so the test only passes if that many ran together.
     */
    @Test
    void runsAsManyHandlersAtOnceAsThereAreThreadsAndNoMore() throws Exception {
        int threads = 4;
        InMemoryInventory real = new InMemoryInventory(Map.of("BOLT-10", 1000));
        AtomicInteger inside = new AtomicInteger();
        AtomicInteger peak = new AtomicInteger();
        CountDownLatch pool = new CountDownLatch(threads);
        InventoryService watched = request -> {
            peak.accumulateAndGet(inside.incrementAndGet(), Math::max);
            pool.countDown();
            try {
                assertTrue(pool.await(10, TimeUnit.SECONDS), "fewer than " + threads + " handlers ran together");
                return real.reserve(request);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException(interrupted);
            } finally {
                inside.decrementAndGet();
            }
        };
        OrderJobs jobs = new OrderJobs(watched);
        List<Callable<Map<String, Object>>> deliveries = new ArrayList<>();
        for (int i = 0; i < 40; i++) {
            Map<String, Object> order = order("B-" + i, 1);
            long key = i;
            deliveries.add(() -> jobs.reserveInventory(order, key, key));
        }

        Concurrently.run(threads, deliveries);

        assertEquals(threads, peak.get());
        assertEquals(960, real.available("BOLT-10"));
    }

    /**
     * 30 orders, each delivered three times in a shuffled mix, as when jobs time out and are handed out again.
     * Every delivery of an order gets the same variables, and the stock is taken 30 times, not 90.
     */
    @Test
    void jobsHandedOutThreeTimesTakeTheStockOnceAndAnswerTheSame() throws Exception {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("BOLT-10", 100));
        OrderJobs jobs = new OrderJobs(inventory);
        List<Callable<Map.Entry<String, Map<String, Object>>>> deliveries = new ArrayList<>();
        long key = 0;
        for (int round = 0; round < 3; round++) {
            for (int i = 0; i < 30; i++) {
                String orderId = "B-" + i;
                Map<String, Object> order = order(orderId, 2);
                long jobKey = key++;
                deliveries.add(() -> Map.entry(orderId, jobs.reserveInventory(order, jobKey, jobKey)));
            }
        }
        Collections.shuffle(deliveries, new Random(13));

        List<Map.Entry<String, Map<String, Object>>> results = Concurrently.run(8, deliveries);

        Map<String, Set<Map<String, Object>>> answersByOrder = new HashMap<>();
        for (Map.Entry<String, Map<String, Object>> result : results) {
            answersByOrder.computeIfAbsent(result.getKey(), id -> new HashSet<>()).add(result.getValue());
        }
        assertEquals(30, answersByOrder.size());
        answersByOrder.values().forEach(answers -> assertEquals(1, answers.size(), "one answer per order"));
        assertEquals(100 - 30 * 2, inventory.available("BOLT-10"));
        assertEquals(30, inventory.reservedOrders());
    }
}
