package io.github.vitthal4288264.camunda30.payment;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.io.IOException;
import java.time.Duration;

import static org.junit.jupiter.api.Assertions.assertEquals;

class PaymentFailurePolicyTest {

    private static PaymentFailurePolicy.Reaction reactionToStatus(int status) {
        return PaymentFailurePolicy.reactionTo(new PaymentApiException("payment API answered", status));
    }

    @Test
    void retriesWhenNoResponseArrived() {
        PaymentApiException noResponse = new PaymentApiException("payment API call failed", new IOException());

        assertEquals(PaymentFailurePolicy.Reaction.RETRY_LATER, PaymentFailurePolicy.reactionTo(noResponse));
    }

    @ParameterizedTest
    @ValueSource(ints = {200, 201, 202, 408, 429, 500, 502, 503, 504})
    void retriesStatusesThatMayRecoverAndUnusableSuccessAnswers(int status) {
        assertEquals(PaymentFailurePolicy.Reaction.RETRY_LATER, reactionToStatus(status));
    }

    @ParameterizedTest
    @ValueSource(ints = {409, 422})
    void rejectsAChargeTheApiRefuses(int status) {
        assertEquals(PaymentFailurePolicy.Reaction.REJECT, reactionToStatus(status));
    }

    @ParameterizedTest
    @ValueSource(ints = {101, 301, 302, 400, 401, 403, 404, 405, 415})
    void leavesEverythingElseToAnOperator(int status) {
        assertEquals(PaymentFailurePolicy.Reaction.NEEDS_OPERATOR, reactionToStatus(status));
    }

    @Test
    void waitsLongerBeforeTheLastAttempt() {
        assertEquals(Duration.ofSeconds(10), PaymentFailurePolicy.retryBackoff(2));
        assertEquals(Duration.ofSeconds(60), PaymentFailurePolicy.retryBackoff(1));
        assertEquals(Duration.ofSeconds(10), PaymentFailurePolicy.retryBackoff(5));
        assertEquals(Duration.ofSeconds(60), PaymentFailurePolicy.retryBackoff(0));
    }
}
