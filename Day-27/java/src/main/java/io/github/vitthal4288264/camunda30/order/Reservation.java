package io.github.vitthal4288264.camunda30.order;

import java.util.Objects;

/**
 * The answer of the inventory step for one order.
 *
 * <p>Both outcomes are results the process routes on. An order that cannot be filled is not an error. A reserved
 * order has a {@code reservationId}; an order out of stock has none, and a {@code reason} instead.
 */
public record Reservation(String reservationId, String orderId, Status status, String reason) {

    public enum Status {
        RESERVED,
        OUT_OF_STOCK
    }

    public Reservation {
        Objects.requireNonNull(orderId, "orderId");
        Objects.requireNonNull(status, "status");
        if (status == Status.RESERVED && reservationId == null) {
            throw new IllegalArgumentException("a reserved order needs a reservation id");
        }
        if (status == Status.OUT_OF_STOCK && reservationId != null) {
            throw new IllegalArgumentException("an order out of stock has no reservation id");
        }
    }

    public static Reservation reserved(String reservationId, String orderId) {
        return new Reservation(reservationId, orderId, Status.RESERVED, null);
    }

    public static Reservation outOfStock(String orderId, String reason) {
        return new Reservation(null, orderId, Status.OUT_OF_STOCK, reason);
    }
}
