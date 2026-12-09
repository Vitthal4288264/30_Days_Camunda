package io.github.vitthal4288264.camunda30.order;

import io.github.vitthal4288264.camunda30.Concurrently;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Callable;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class InMemoryInventoryTest {

    /** An order for the given sku and quantity pairs, such as {@code order("B-1", "A", 2, "B", 1)}. */
    private static OrderRequest order(String orderId, Object... skuAndQuantity) {
        List<OrderRequest.Line> lines = new ArrayList<>();
        for (int i = 0; i < skuAndQuantity.length; i += 2) {
            lines.add(new OrderRequest.Line((String) skuAndQuantity[i], (Integer) skuAndQuantity[i + 1]));
        }
        return new OrderRequest(orderId, lines);
    }

    // ---- one thread at a time ----

    @Test
    void reservesTheStockOfEveryLine() {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 10, "B", 5));

        Reservation reservation = inventory.reserve(order("B-1", "A", 4, "B", 2));

        assertEquals(Reservation.reserved("res-1", "B-1"), reservation);
        assertEquals(6, inventory.available("A"));
        assertEquals(3, inventory.available("B"));
        assertEquals(1, inventory.reservedOrders());
    }

    @Test
    void numbersTheReservationsInTheOrderTheyAreMade() {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 10));

        assertEquals("res-1", inventory.reserve(order("B-1", "A", 1)).reservationId());
        assertEquals("res-2", inventory.reserve(order("B-2", "A", 1)).reservationId());
    }

    @Test
    void takesNothingWhenOneLineIsShort() {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 10, "B", 1));

        Reservation reservation = inventory.reserve(order("B-1", "A", 5, "B", 2));

        assertEquals(Reservation.Status.OUT_OF_STOCK, reservation.status());
        assertNull(reservation.reservationId());
        assertEquals("not enough stock for B", reservation.reason());
        assertEquals(10, inventory.available("A"), "the line that was in stock must not be taken");
        assertEquals(1, inventory.available("B"));
        assertEquals(0, inventory.reservedOrders());
    }

    @Test
    void reportsEveryProblemLineAndTreatsAnUnknownSkuAsOutOfStock() {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 1));

        Reservation reservation = inventory.reserve(order("B-1", "A", 2, "X", 1));

        assertEquals("not enough stock for A; unknown sku X", reservation.reason());
    }

    @Test
    void canTakeTheLastUnit() {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 3));

        assertEquals(Reservation.Status.RESERVED, inventory.reserve(order("B-1", "A", 3)).status());
        assertEquals(0, inventory.available("A"));
        assertEquals(Reservation.Status.OUT_OF_STOCK, inventory.reserve(order("B-2", "A", 1)).status());
    }

    @Test
    void theSameOrderAgainGetsTheSameAnswerAndTakesNothing() {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 10));
        OrderRequest request = order("B-1", "A", 4);

        Reservation first = inventory.reserve(request);
        Reservation second = inventory.reserve(request);
        Reservation third = inventory.reserve(order("B-1", "A", 4));

        assertEquals(first, second);
        assertEquals(first, third);
        assertEquals(6, inventory.available("A"));
        assertEquals(1, inventory.reservedOrders());
        assertEquals("res-2", inventory.reserve(order("B-2", "A", 1)).reservationId(),
                "a repeat must not use up a reservation number");
    }

    @Test
    void anOrderThatWasOutOfStockStaysOutOfStockWhenItComesAgain() {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 1));
        Reservation first = inventory.reserve(order("B-1", "A", 5));

        inventory.reserve(order("B-2", "A", 1)); // takes the unit; B-1 is asked again afterwards

        assertEquals(first, inventory.reserve(order("B-1", "A", 5)));
    }

    @Test
    void theOrderOfTheLinesDoesNotMakeAnotherOrder() {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 10, "B", 10));
        Reservation first = inventory.reserve(order("B-1", "A", 1, "B", 2));

        assertEquals(first, inventory.reserve(order("B-1", "B", 2, "A", 1)));
        assertEquals(9, inventory.available("A"));
    }

    @Test
    void refusesAnOrderIdThatComesBackWithOtherQuantities() {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 10));
        inventory.reserve(order("B-1", "A", 4));

        ConflictingOrderException conflict =
                assertThrows(ConflictingOrderException.class, () -> inventory.reserve(order("B-1", "A", 5)));

        assertEquals("the order id was reserved before with different quantities", conflict.getMessage());
        assertEquals(6, inventory.available("A"));
    }

    @Test
    void anUnknownSkuHasNoStock() {
        assertEquals(0, new InMemoryInventory(Map.of("A", 1)).available("X"));
    }

    @Test
    void refusesStockThatIsNegativeTooLargeOrNamedBadly() {
        assertThrows(IllegalArgumentException.class, () -> new InMemoryInventory(Map.of("A", -1)));
        assertThrows(IllegalArgumentException.class, () -> new InMemoryInventory(Map.of("A", 1_000_001)));
        assertThrows(IllegalArgumentException.class, () -> new InMemoryInventory(Map.of("bad sku", 1)));
    }

    @Test
    void doesNotShareItsStockWithTheMapItWasGiven() {
        Map<String, Integer> start = new LinkedHashMap<>(Map.of("A", 5));
        InMemoryInventory inventory = new InMemoryInventory(start);

        start.put("A", 500);

        assertEquals(5, inventory.available("A"));
    }

    // ---- the stock list of the configuration ----

    @Test
    void readsAStockList() {
        assertEquals(Map.of("BOLT-10", 100, "NUT-20", 0), InMemoryInventory.parseStock(" BOLT-10=100 , NUT-20 = 0,, "));
        assertEquals(Map.of(), InMemoryInventory.parseStock(""));
        assertEquals(Map.of(), InMemoryInventory.parseStock(null));
    }

    @Test
    void refusesABrokenStockList() {
        assertEquals("a stock entry must look like SKU=quantity",
                assertThrows(IllegalArgumentException.class, () -> InMemoryInventory.parseStock("BOLT-10")).getMessage());
        assertEquals("a stock quantity must be a whole number",
                assertThrows(IllegalArgumentException.class, () -> InMemoryInventory.parseStock("A=many")).getMessage());
        assertEquals("a stock quantity must be from 0 to 1000000",
                assertThrows(IllegalArgumentException.class, () -> InMemoryInventory.parseStock("A=-1")).getMessage());
        assertEquals("a sku appears twice in the stock list",
                assertThrows(IllegalArgumentException.class, () -> InMemoryInventory.parseStock("A=1,A=2")).getMessage());
        assertThrows(IllegalArgumentException.class, () -> InMemoryInventory.parseStock("bad sku=1"));
    }

    // ---- many threads at once ----

    private static long count(List<Reservation> results, Reservation.Status status) {
        return results.stream().filter(reservation -> reservation.status() == status).count();
    }

    /** 200 orders for one unit each race for 20 units: exactly 20 win, nobody oversells, no id is used twice. */
    @Test
    void manyOrdersCompetingForTheLastUnitsNeverOversell() throws Exception {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 20));
        List<Callable<Reservation>> calls = new ArrayList<>();
        for (int i = 0; i < 200; i++) {
            OrderRequest request = order("B-" + i, "A", 1);
            calls.add(() -> inventory.reserve(request));
        }

        List<Reservation> results = Concurrently.run(16, calls);

        assertEquals(20, count(results, Reservation.Status.RESERVED));
        assertEquals(180, count(results, Reservation.Status.OUT_OF_STOCK));
        assertEquals(0, inventory.available("A"));
        assertEquals(20, inventory.reservedOrders());
        Set<String> ids = new HashSet<>();
        results.stream().map(Reservation::reservationId).filter(id -> id != null).forEach(ids::add);
        assertEquals(20, ids.size(), "every reservation has its own id");
    }

    /** The same order from 64 threads at once, as when a timed-out job is handed out again while the first runs. */
    @Test
    void theSameOrderOn64ThreadsTakesTheStockOnceAndEveryoneGetsTheSameAnswer() throws Exception {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 20));
        OrderRequest request = order("B-1", "A", 5);
        List<Callable<Reservation>> calls = new ArrayList<>();
        for (int i = 0; i < 64; i++) {
            calls.add(() -> inventory.reserve(request));
        }

        List<Reservation> results = Concurrently.run(64, calls);

        assertEquals(1, new HashSet<>(results).size(), "all 64 callers must see one reservation");
        assertEquals(Reservation.Status.RESERVED, results.get(0).status());
        assertEquals(15, inventory.available("A"));
        assertEquals(1, inventory.reservedOrders());
    }

    /**
     * Orders with one or two lines compete for two skus. Whatever the interleaving, the stock taken from each sku
     * is exactly what the reserved orders asked for: no order was reserved in part, and nothing went below zero.
     */
    @Test
    void ordersWithSeveralLinesAreReservedWholeOrNotAtAllWhileCompeting() throws Exception {
        InMemoryInventory inventory = new InMemoryInventory(Map.of("A", 30, "B", 12));
        List<OrderRequest> requests = new ArrayList<>();
        for (int i = 0; i < 60; i++) {
            requests.add(i % 3 == 0 ? order("B-" + i, "A", 1) : order("B-" + i, "A", 2, "B", 1));
        }
        List<Callable<Reservation>> calls = new ArrayList<>();
        requests.forEach(request -> calls.add(() -> inventory.reserve(request)));

        List<Reservation> results = Concurrently.run(12, calls);

        int takenFromA = 0;
        int takenFromB = 0;
        for (int i = 0; i < requests.size(); i++) {
            if (results.get(i).status() == Reservation.Status.RESERVED) {
                takenFromA += requests.get(i).quantities().get("A");
                takenFromB += requests.get(i).quantities().getOrDefault("B", 0);
            }
        }
        assertEquals(30 - takenFromA, inventory.available("A"));
        assertEquals(12 - takenFromB, inventory.available("B"));
        assertTrue(inventory.available("A") >= 0 && inventory.available("B") >= 0);
        assertTrue(takenFromB > 0 && takenFromA > 0, "some orders must have been reserved");
        assertEquals(count(results, Reservation.Status.RESERVED), inventory.reservedOrders());
    }
}
