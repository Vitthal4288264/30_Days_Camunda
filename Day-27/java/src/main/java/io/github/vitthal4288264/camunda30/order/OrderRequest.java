package io.github.vitthal4288264.camunda30.order;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * What the inventory step needs from the {@code order} process variable: the order id and the lines to reserve.
 *
 * <p>An instance is always well formed: the ids are plain, every quantity is a whole number in a sane range, and a
 * sku appears once. Error messages name the field and never repeat its value.
 */
public record OrderRequest(String orderId, List<Line> lines) {

    /** One sku and how many units of it the order needs. */
    public record Line(String sku, int quantity) {

        public Line {
            requireId("sku", sku);
            if (quantity < 1 || quantity > MAX_QUANTITY) {
                throw new IllegalArgumentException(QUANTITY_MESSAGE);
            }
        }
    }

    private static final Pattern ID = Pattern.compile("[A-Za-z0-9._-]{1,64}");

    /** Sanity limits of this project, not rules of any inventory system. */
    static final int MAX_LINES = 50;
    static final int MAX_QUANTITY = 1000;

    private static final String QUANTITY_MESSAGE = "quantity must be a whole number from 1 to " + MAX_QUANTITY;

    public OrderRequest {
        requireId("orderId", orderId);
        if (lines == null || lines.isEmpty()) {
            throw new IllegalArgumentException("items must hold at least one line");
        }
        if (lines.size() > MAX_LINES) {
            throw new IllegalArgumentException("items must hold at most " + MAX_LINES + " lines");
        }
        Set<String> seen = new HashSet<>();
        for (Line line : lines) {
            if (line == null) {
                throw new IllegalArgumentException("items must not hold an empty line");
            }
            if (!seen.add(line.sku())) {
                throw new IllegalArgumentException("a sku may appear only once in items");
            }
        }
        lines = List.copyOf(lines);
    }

    /**
     * Reads the {@code order} process variable: {@code orderId} and {@code items}, a list of objects with a
     * {@code sku} and a {@code quantity}. Other fields, such as {@code customerId}, are ignored.
     */
    public static OrderRequest fromOrder(Map<?, ?> order) {
        if (!(order.get("items") instanceof List<?> items)) {
            throw new IllegalArgumentException("items must be a list");
        }
        List<Line> lines = new ArrayList<>();
        for (Object item : items) {
            if (!(item instanceof Map<?, ?> fields)) {
                throw new IllegalArgumentException("each item must be an object");
            }
            lines.add(new Line(text(fields, "sku"), quantity(fields.get("quantity"))));
        }
        return new OrderRequest(text(order, "orderId"), lines);
    }

    /**
     * The units wanted per sku, in order of appearance. Two requests with the same quantities are the same order,
     * whatever the order of their lines.
     */
    public Map<String, Integer> quantities() {
        Map<String, Integer> quantities = new LinkedHashMap<>();
        for (Line line : lines) {
            quantities.put(line.sku(), line.quantity());
        }
        return quantities;
    }

    private static String text(Map<?, ?> fields, String name) {
        return fields.get(name) instanceof String text ? text : null;
    }

    private static int quantity(Object value) {
        if (value instanceof Number number) {
            try {
                // Through the text form: a JSON number can arrive as Integer, Long or Double (2 or 2.0).
                BigDecimal exact = new BigDecimal(number.toString()).stripTrailingZeros();
                if (exact.scale() <= 0 && exact.abs().compareTo(BigDecimal.valueOf(MAX_QUANTITY)) <= 0) {
                    return exact.intValueExact();
                }
            } catch (NumberFormatException | ArithmeticException notAnExactNumber) {
                // Reported below, without repeating the value. NaN and infinity end up here.
            }
        }
        throw new IllegalArgumentException(QUANTITY_MESSAGE);
    }

    private static void requireId(String field, String value) {
        if (value == null || !ID.matcher(value).matches()) {
            throw new IllegalArgumentException(
                    field + " must be 1 to 64 letters, digits, dots, underscores or hyphens");
        }
    }
}
