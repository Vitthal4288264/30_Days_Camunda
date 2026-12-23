package io.github.vitthal4288264.camunda30.payment;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;

/**
 * The part of the payment API's answer that this application uses. Other fields are ignored, so the API can add
 * some without breaking the worker.
 *
 * @param declineReason only meaningful for {@link Status#DECLINED}, may be {@code null}
 */
@JsonIgnoreProperties(ignoreUnknown = true)
public record PaymentResponse(String paymentId, Status status, String declineReason) {

    /** A decline is an answer, not an error: the call worked and the process decides what happens next. */
    public enum Status {
        APPROVED,
        DECLINED
    }
}
