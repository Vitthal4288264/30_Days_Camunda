package io.github.vitthal4288264.camunda30.payment;

import java.math.BigDecimal;
import java.util.Currency;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * What is sent to the payment API. The component names are the JSON field names.
 *
 * <p>An instance is always fit to send: the ids are safe to put in an HTTP header, and the amount is positive and has
 * exactly the number of decimals of its currency. Error messages name the field and never repeat its value.
 */
public record PaymentRequest(String orderId, String customerId, BigDecimal amount, String currency) {

    private static final Pattern ID = Pattern.compile("[A-Za-z0-9._-]{1,64}");

    /** A sanity limit of this project, not a rule of any payment system. */
    private static final int MAX_INTEGER_DIGITS = 12;

    public PaymentRequest {
        requireId("orderId", orderId);
        requireId("customerId", customerId);
        int decimals = decimalsOf(currency);
        if (amount == null || amount.signum() <= 0) {
            throw new IllegalArgumentException("amount must be greater than zero");
        }
        BigDecimal shortest = amount.stripTrailingZeros();
        if (shortest.scale() > decimals) {
            throw new IllegalArgumentException("amount has more decimals than the currency allows");
        }
        if ((long) shortest.precision() - shortest.scale() > MAX_INTEGER_DIGITS) {
            throw new IllegalArgumentException("amount is too large");
        }
        amount = shortest.setScale(decimals);
    }

    /**
     * Reads the {@code order} process variable: {@code orderId}, {@code customerId}, {@code amount} (a number) and
     * {@code currency}.
     */
    public static PaymentRequest fromOrder(Map<?, ?> order) {
        if (!(order.get("amount") instanceof Number amount)) {
            throw new IllegalArgumentException("amount must be a number");
        }
        // Through the text form, never new BigDecimal(double), which would copy the binary rounding error.
        return new PaymentRequest(
                text(order, "orderId"),
                text(order, "customerId"),
                new BigDecimal(amount.toString()),
                text(order, "currency"));
    }

    /**
     * Identifies the charge to the payment API. It is built from the order, not from the job, so a retry, a job
     * timeout, and a second process instance for the same order all send the same key.
     */
    public String idempotencyKey() {
        return "order-" + orderId;
    }

    private static String text(Map<?, ?> order, String field) {
        return order.get(field) instanceof String text ? text : null;
    }

    private static void requireId(String field, String value) {
        if (value == null || !ID.matcher(value).matches()) {
            throw new IllegalArgumentException(
                    field + " must be 1 to 64 letters, digits, dots, underscores or hyphens");
        }
    }

    private static int decimalsOf(String currency) {
        if (currency != null) {
            try {
                int decimals = Currency.getInstance(currency).getDefaultFractionDigits();
                if (decimals >= 0) {
                    return decimals;
                }
            } catch (IllegalArgumentException unknownCode) {
                // Reported below, without repeating the value.
            }
        }
        throw new IllegalArgumentException("currency must be an ISO 4217 currency code");
    }
}
