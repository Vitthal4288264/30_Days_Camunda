package io.github.vitthal4288264.camunda30.payment;

import java.util.OptionalInt;

/**
 * The payment API gave no usable answer.
 *
 * <p>The message never contains the token, the request or the response body, because a failed job carries it to
 * the cluster and logs.
 */
public class PaymentApiException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    private final Integer statusCode;

    public PaymentApiException(String message, Throwable cause) {
        super(message, cause);
        this.statusCode = null;
    }

    public PaymentApiException(String message, int statusCode) {
        super(message);
        this.statusCode = statusCode;
    }

    /** The HTTP status, when a response arrived. {@link PaymentFailurePolicy} decides what to do from it. */
    public OptionalInt statusCode() {
        return statusCode == null ? OptionalInt.empty() : OptionalInt.of(statusCode);
    }
}
