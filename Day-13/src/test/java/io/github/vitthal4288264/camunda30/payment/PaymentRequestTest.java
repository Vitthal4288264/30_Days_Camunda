package io.github.vitthal4288264.camunda30.payment;

import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.util.HashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;

class PaymentRequestTest {

    private static Map<String, Object> order(Object amount, Object currency) {
        Map<String, Object> order = new HashMap<>();
        order.put("orderId", "A-1001");
        order.put("customerId", "C-1001");
        order.put("amount", amount);
        order.put("currency", currency);
        return order;
    }

    private static String rejection(Map<String, Object> order) {
        return assertThrows(IllegalArgumentException.class, () -> PaymentRequest.fromOrder(order)).getMessage();
    }

    @Test
    void readsTheOrderVariable() {
        PaymentRequest request = PaymentRequest.fromOrder(order(1499.5, "INR"));

        assertEquals(new PaymentRequest("A-1001", "C-1001", new BigDecimal("1499.50"), "INR"), request);
    }

    /** A JSON mapper hands over whichever number type fits. */
    @Test
    void acceptsEveryNumberTypeAndGivesItTheDecimalsOfTheCurrency() {
        assertEquals("200.00", PaymentRequest.fromOrder(order(200, "INR")).amount().toString());
        assertEquals("200.00", PaymentRequest.fromOrder(order(200L, "EUR")).amount().toString());
        assertEquals("0.10", PaymentRequest.fromOrder(order(0.1, "USD")).amount().toString());
        assertEquals("10000000.00", PaymentRequest.fromOrder(order(1.0E7, "USD")).amount().toString());
        assertEquals("19.99", PaymentRequest.fromOrder(order(new BigDecimal("19.9900"), "USD")).amount().toString());
        assertEquals("500", PaymentRequest.fromOrder(order(500.0, "JPY")).amount().toString());
    }

    @Test
    void rejectsMoreDecimalsThanTheCurrencyHas() {
        assertEquals("amount has more decimals than the currency allows", rejection(order(10.005, "INR")));
        assertEquals("amount has more decimals than the currency allows", rejection(order(10.5, "JPY")));
        assertEquals("amount has more decimals than the currency allows",
                rejection(order(new BigDecimal("1E-1000000000"), "USD")));
    }

    /** What binary floating point makes of 0.1 + 0.2 is not silently rounded into a charge. */
    @Test
    void rejectsAFloatingPointSumInsteadOfRoundingIt() {
        assertEquals("amount has more decimals than the currency allows", rejection(order(0.1 + 0.2, "USD")));
    }

    @Test
    void rejectsAmountsThatAreNotAPositiveNumberOfSensibleSize() {
        assertEquals("amount must be greater than zero", rejection(order(0, "INR")));
        assertEquals("amount must be greater than zero", rejection(order(-5, "INR")));
        assertEquals("amount must be a number", rejection(order("100", "INR")));
        assertEquals("amount must be a number", rejection(order(null, "INR")));
        assertEquals("amount is too large", rejection(order(new BigDecimal("1E+1000000"), "INR")));
    }

    @Test
    void rejectsACurrencyThatIsUnknownOrHasNoMinorUnit() {
        String expected = "currency must be an ISO 4217 currency code";
        assertEquals(expected, rejection(order(10, "RUPEES")));
        assertEquals(expected, rejection(order(10, "inr")));
        assertEquals(expected, rejection(order(10, "XXX")));
        assertEquals(expected, rejection(order(10, null)));
    }

    @Test
    void rejectsIdsThatDoNotBelongInAHeaderWithoutRepeatingThem() {
        Map<String, Object> order = order(10, "INR");
        order.put("orderId", "A-1\r\nX-Injected: yes");

        String message = rejection(order);

        assertEquals("orderId must be 1 to 64 letters, digits, dots, underscores or hyphens", message);
        assertFalse(message.contains("Injected"));

        order = order(10, "INR");
        order.remove("customerId");
        assertEquals("customerId must be 1 to 64 letters, digits, dots, underscores or hyphens", rejection(order));
    }

    @Test
    void buildsTheIdempotencyKeyFromTheOrderOnly() {
        assertEquals("order-A-1001", PaymentRequest.fromOrder(order(10, "INR")).idempotencyKey());
        assertEquals("order-A-1001", PaymentRequest.fromOrder(order(99, "USD")).idempotencyKey());
    }
}
