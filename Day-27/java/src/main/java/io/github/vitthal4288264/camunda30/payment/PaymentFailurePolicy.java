package io.github.vitthal4288264.camunda30.payment;

import java.time.Duration;

/**
 * Decides what a failed payment call should lead to, and how long to wait before trying again. No Spring and no
 * Camunda types.
 *
 * <p>The status codes are read the way the made-up API of this project uses them. A real payment provider documents
 * its own meanings, and those decide.
 */
public final class PaymentFailurePolicy {

    /** What the worker should do about a failure. */
    public enum Reaction {
        /** The same call may work later. It will carry the same idempotency key. */
        RETRY_LATER,
        /** The API refused this charge. Sending it again gives the same answer, so the process has to decide. */
        REJECT,
        /** The setup or the shape of the request is wrong. Someone has to fix it before another try makes sense. */
        NEEDS_OPERATOR
    }

    private static final Duration FIRST_BACKOFF = Duration.ofSeconds(10);
    private static final Duration LAST_BACKOFF = Duration.ofSeconds(60);

    private PaymentFailurePolicy() {
    }

    public static Reaction reactionTo(PaymentApiException failure) {
        if (failure.statusCode().isEmpty()) {
            // No response at all: a timeout, a refused or a broken connection.
            return Reaction.RETRY_LATER;
        }
        int status = failure.statusCode().getAsInt();
        if (status == 409 || status == 422) {
            return Reaction.REJECT;
        }
        // A 2xx ends up here when the answer was unusable. The charge may have happened, and asking again with the
        // same key is how to find out.
        boolean mayRecover = status == 408 || status == 429 || status >= 500 || (status >= 200 && status < 300);
        return mayRecover ? Reaction.RETRY_LATER : Reaction.NEEDS_OPERATOR;
    }

    /**
     * How long the engine should wait before the job can be activated again.
     *
     * @param retriesLeft the retries the job will have after this failure. With {@code retries="3"} in the model
     *                    that is 2 after the first failure and 1 after the second; at 0 there is an incident and the
     *                    wait does not matter
     */
    public static Duration retryBackoff(int retriesLeft) {
        return retriesLeft >= 2 ? FIRST_BACKOFF : LAST_BACKOFF;
    }
}
