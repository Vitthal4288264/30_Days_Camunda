package io.github.vitthal4288264.camunda30.order;

/**
 * An order id came back with different quantities than the first time. Asking again gives the same answer, so this
 * is a problem for a person, not a reason to retry. The message never repeats order data.
 */
public class ConflictingOrderException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    public ConflictingOrderException(String message) {
        super(message);
    }
}
