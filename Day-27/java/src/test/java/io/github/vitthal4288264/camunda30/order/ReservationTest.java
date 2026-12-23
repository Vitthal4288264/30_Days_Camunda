package io.github.vitthal4288264.camunda30.order;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

class ReservationTest {

    @Test
    void aReservedOrderHasAnIdAndNoReason() {
        Reservation reservation = Reservation.reserved("res-1", "B-1");

        assertEquals(Reservation.Status.RESERVED, reservation.status());
        assertEquals("res-1", reservation.reservationId());
        assertNull(reservation.reason());
    }

    @Test
    void anOrderOutOfStockHasAReasonAndNoId() {
        Reservation reservation = Reservation.outOfStock("B-1", "not enough stock for A");

        assertEquals(Reservation.Status.OUT_OF_STOCK, reservation.status());
        assertNull(reservation.reservationId());
        assertEquals("not enough stock for A", reservation.reason());
    }

    @Test
    void refusesAStatusThatDoesNotMatchTheId() {
        assertThrows(IllegalArgumentException.class,
                () -> new Reservation(null, "B-1", Reservation.Status.RESERVED, null));
        assertThrows(IllegalArgumentException.class,
                () -> new Reservation("res-1", "B-1", Reservation.Status.OUT_OF_STOCK, "x"));
    }

    @Test
    void needsAnOrderIdAndAStatus() {
        assertThrows(NullPointerException.class, () -> Reservation.reserved("res-1", null));
        assertThrows(NullPointerException.class, () -> new Reservation(null, "B-1", null, null));
    }
}
