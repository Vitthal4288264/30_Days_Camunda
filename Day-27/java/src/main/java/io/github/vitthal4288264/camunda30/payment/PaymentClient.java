package io.github.vitthal4288264.camunda30.payment;

/** The one thing the worker needs from a payment system. An interface, so worker tests need no HTTP server. */
@FunctionalInterface
public interface PaymentClient {

    /**
     * Charges once per idempotency key.
     *
     * @return the API's answer, approved or declined
     * @throws PaymentApiException if no usable answer arrived. The charge may or may not have happened.
     */
    PaymentResponse charge(PaymentRequest request, String idempotencyKey);
}
