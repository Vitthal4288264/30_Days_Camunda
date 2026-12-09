package io.github.vitthal4288264.camunda30.order;

/**
 * Reserves stock for orders. The worker depends on this interface, so a database-backed implementation can replace
 * {@link InMemoryInventory} without touching it.
 *
 * <p>Implementations must be safe to call from several threads at once, and must be idempotent per order id: the
 * same order reserved twice takes the stock once and gets the same answer both times. Camunda delivers jobs at
 * least once, and the client runs handlers on several threads, so both happen in practice.
 */
public interface InventoryService {

    /**
     * Reserves every line of the order, or none of them.
     *
     * @throws ConflictingOrderException if this order id was reserved before with different quantities
     */
    Reservation reserve(OrderRequest order);
}
