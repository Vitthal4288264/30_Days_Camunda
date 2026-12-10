package io.github.vitthal4288264.camunda30.order;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class OrderRequestTest {

    private static Map<String, Object> item(Object sku, Object quantity) {
        Map<String, Object> item = new HashMap<>();
        item.put("sku", sku);
        item.put("quantity", quantity);
        return item;
    }

    private static Map<String, Object> order(Object items) {
        Map<String, Object> order = new HashMap<>();
        order.put("orderId", "B-1001");
        order.put("customerId", "C-1001");
        order.put("items", items);
        return order;
    }

    private static String problemWith(Map<String, Object> order) {
        return assertThrows(IllegalArgumentException.class, () -> OrderRequest.fromOrder(order)).getMessage();
    }

    @Test
    void readsTheOrderIdAndTheLinesAndIgnoresOtherFields() {
        OrderRequest request =
                OrderRequest.fromOrder(order(List.of(item("BOLT-10", 4), item("NUT-20", 2))));

        assertEquals("B-1001", request.orderId());
        assertEquals(List.of(new OrderRequest.Line("BOLT-10", 4), new OrderRequest.Line("NUT-20", 2)), request.lines());
        assertEquals(Map.of("BOLT-10", 4, "NUT-20", 2), request.quantities());
    }

    @Test
    void acceptsAWholeNumberInAnyNumericType() {
        // A JSON number can reach the worker as Integer, Long or Double, and 2 and 2.0 are the same quantity.
        OrderRequest request = OrderRequest.fromOrder(order(List.of(
                item("A", 2), item("B", 3L), item("C", 4.0), item("D", new BigDecimal("5.00")))));

        assertEquals(Map.of("A", 2, "B", 3, "C", 4, "D", 5), request.quantities());
    }

    @Test
    void sameQuantitiesAreTheSameOrderWhateverTheOrderOfTheLines() {
        OrderRequest first = OrderRequest.fromOrder(order(List.of(item("A", 1), item("B", 2))));
        OrderRequest second = OrderRequest.fromOrder(order(List.of(item("B", 2), item("A", 1))));

        assertEquals(first.quantities(), second.quantities());
    }

    @Test
    void keepsItsOwnCopyOfTheLines() {
        List<OrderRequest.Line> lines = new ArrayList<>(List.of(new OrderRequest.Line("A", 1)));
        OrderRequest request = new OrderRequest("B-1", lines);

        lines.add(new OrderRequest.Line("B", 1));

        assertEquals(1, request.lines().size());
        assertThrows(UnsupportedOperationException.class, () -> request.lines().add(new OrderRequest.Line("C", 1)));
    }

    @Test
    void refusesItemsThatAreMissingEmptyOrNotAList() {
        Map<String, Object> withoutItems = new HashMap<>(order(List.of()));
        withoutItems.remove("items");

        assertEquals("items must be a list", problemWith(withoutItems));
        assertEquals("items must be a list", problemWith(order("BOLT-10")));
        assertEquals("items must hold at least one line", problemWith(order(List.of())));
        assertEquals("each item must be an object", problemWith(order(List.of("BOLT-10"))));
    }

    @Test
    void refusesMoreLinesThanTheLimit() {
        List<Object> items = new ArrayList<>();
        for (int i = 0; i <= OrderRequest.MAX_LINES; i++) {
            items.add(item("SKU-" + i, 1));
        }

        assertEquals("items must hold at most 50 lines", problemWith(order(items)));
    }

    @Test
    void refusesASkuThatIsNotAPlainId() {
        String expected = "sku must be 1 to 64 letters, digits, dots, underscores or hyphens";

        assertEquals(expected, problemWith(order(List.of(item(null, 1)))));
        assertEquals(expected, problemWith(order(List.of(item("", 1)))));
        assertEquals(expected, problemWith(order(List.of(item("bad sku!", 1)))));
        assertEquals(expected, problemWith(order(List.of(item(42, 1)))));
    }

    @Test
    void refusesAnOrderIdThatIsNotAPlainId() {
        Map<String, Object> order = order(List.of(item("A", 1)));
        order.put("orderId", "../etc");

        assertEquals("orderId must be 1 to 64 letters, digits, dots, underscores or hyphens", problemWith(order));
        order.remove("orderId");
        assertEquals("orderId must be 1 to 64 letters, digits, dots, underscores or hyphens", problemWith(order));
    }

    @Test
    void refusesTheSameSkuTwice() {
        assertEquals("a sku may appear only once in items",
                problemWith(order(List.of(item("A", 1), item("A", 2)))));
    }

    @ParameterizedTest
    @ValueSource(ints = {0, -1, 1001, Integer.MAX_VALUE})
    void refusesAQuantityOutsideTheRange(int quantity) {
        assertEquals("quantity must be a whole number from 1 to 1000", problemWith(order(List.of(item("A", quantity)))));
    }

    @Test
    void refusesAQuantityThatIsNotAWholeNumber() {
        String expected = "quantity must be a whole number from 1 to 1000";

        assertEquals(expected, problemWith(order(List.of(item("A", 1.5)))));
        assertEquals(expected, problemWith(order(List.of(item("A", Double.NaN)))));
        assertEquals(expected, problemWith(order(List.of(item("A", Double.POSITIVE_INFINITY)))));
        assertEquals(expected, problemWith(order(List.of(item("A", 1e300)))));
        assertEquals(expected, problemWith(order(List.of(item("A", "3")))));
        assertEquals(expected, problemWith(order(List.of(item("A", null)))));
    }

    @Test
    void messagesNameTheFieldAndNeverRepeatTheValue() {
        String message = problemWith(order(List.of(item("secret sku!", 1))));

        assertTrue(message.contains("sku"));
        assertFalse(message.contains("secret"));
    }
}
