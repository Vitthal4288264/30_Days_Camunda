package io.github.vitthal4288264.camunda30.order;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * Stock held in memory. It stands in for the database of the final project (PostgreSQL), so the concurrency rules
 * can be written down and tested before there is a database.
 *
 * <p>Three rules, all kept by one lock:
 * <ul>
 * <li><b>All or nothing.</b> Every line of an order is checked before any stock is taken, and the check and the
 * taking happen in one step. Two orders cannot both see the last unit, and a short order leaves the stock alone.</li>
 * <li><b>Once per order id.</b> The decision for an order id is kept. The same order again, from a job that was
 * handed out twice or from a second process instance, gets the same answer and takes nothing. This holds when the
 * two calls run at the same moment on different threads.</li>
 * <li><b>A reused id with other quantities is refused</b> with a {@link ConflictingOrderException}.</li>
 * </ul>
 *
 * <p>What this stand-in cannot do: the decisions are lost when the process stops, they are kept forever, and a second
 * worker instance has its own copy. A real store needs the order id as a unique key inside the same transaction as
 * the stock change. A lock in one JVM does not give that.
 */
public final class InMemoryInventory implements InventoryService {

    private static final Pattern SKU = Pattern.compile("[A-Za-z0-9._-]{1,64}");
    private static final int MAX_STOCK = 1_000_000;

    /** What was decided for an order id, with the quantities it was decided for. */
    private record Decision(Map<String, Integer> quantities, Reservation reservation) {
    }

    // The three fields below are guarded by "this".
    private final Map<String, Integer> stock;
    private final Map<String, Decision> decisions = new HashMap<>();
    private long lastReservationNumber;

    public InMemoryInventory(Map<String, Integer> initialStock) {
        Map<String, Integer> copy = new HashMap<>();
        initialStock.forEach((sku, quantity) -> {
            requireStock(sku, quantity);
            copy.put(sku, quantity);
        });
        this.stock = copy;
    }

    @Override
    public synchronized Reservation reserve(OrderRequest order) {
        Map<String, Integer> wanted = order.quantities();
        Decision known = decisions.get(order.orderId());
        if (known != null) {
            if (!known.quantities().equals(wanted)) {
                throw new ConflictingOrderException("the order id was reserved before with different quantities");
            }
            return known.reservation();
        }

        List<String> problems = new ArrayList<>();
        wanted.forEach((sku, quantity) -> {
            Integer available = stock.get(sku);
            if (available == null) {
                problems.add("unknown sku " + sku);
            } else if (available < quantity) {
                problems.add("not enough stock for " + sku);
            }
        });

        Reservation result;
        if (problems.isEmpty()) {
            wanted.forEach((sku, quantity) -> stock.merge(sku, -quantity, Integer::sum));
            result = Reservation.reserved("res-" + (++lastReservationNumber), order.orderId());
        } else {
            result = Reservation.outOfStock(order.orderId(), String.join("; ", problems));
        }
        decisions.put(order.orderId(), new Decision(wanted, result));
        return result;
    }

    /** Units left of a sku. A sku this inventory has never held counts as zero. */
    public synchronized int available(String sku) {
        return stock.getOrDefault(sku, 0);
    }

    /** How many order ids hold a reservation. */
    public synchronized int reservedOrders() {
        return (int) decisions.values().stream()
                .filter(decision -> decision.reservation().status() == Reservation.Status.RESERVED)
                .count();
    }

    /**
     * Reads a stock list such as {@code BOLT-10=100,NUT-20=100}. Blank entries are skipped. Error messages say what
     * is wrong, not what was read.
     */
    public static Map<String, Integer> parseStock(String text) {
        Map<String, Integer> stock = new LinkedHashMap<>();
        if (text == null) {
            return stock;
        }
        for (String entry : text.split(",")) {
            String trimmed = entry.trim();
            if (trimmed.isEmpty()) {
                continue;
            }
            int equals = trimmed.indexOf('=');
            if (equals < 0) {
                throw new IllegalArgumentException("a stock entry must look like SKU=quantity");
            }
            String sku = trimmed.substring(0, equals).trim();
            int quantity;
            try {
                quantity = Integer.parseInt(trimmed.substring(equals + 1).trim());
            } catch (NumberFormatException notANumber) {
                throw new IllegalArgumentException("a stock quantity must be a whole number");
            }
            requireStock(sku, quantity);
            if (stock.put(sku, quantity) != null) {
                throw new IllegalArgumentException("a sku appears twice in the stock list");
            }
        }
        return stock;
    }

    private static void requireStock(String sku, int quantity) {
        if (sku == null || !SKU.matcher(sku).matches()) {
            throw new IllegalArgumentException("a stock sku must be 1 to 64 letters, digits, dots, underscores or hyphens");
        }
        if (quantity < 0 || quantity > MAX_STOCK) {
            throw new IllegalArgumentException("a stock quantity must be from 0 to " + MAX_STOCK);
        }
    }
}
