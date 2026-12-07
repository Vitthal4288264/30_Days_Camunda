package io.github.vitthal4288264.camunda30.validation;

import java.util.List;

/** The outcome of one validation. No errors means the customer passed. */
public record ValidationResult(List<String> errors) {

    public ValidationResult {
        errors = List.copyOf(errors);
    }

    public boolean valid() {
        return errors.isEmpty();
    }
}
