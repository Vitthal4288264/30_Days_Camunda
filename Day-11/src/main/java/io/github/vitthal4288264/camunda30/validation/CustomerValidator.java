package io.github.vitthal4288264.camunda30.validation;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * The rules a new customer has to meet. There are no Camunda types here, so the rules can be tested and reused
 * on their own.
 *
 * <p>Error messages name the field and never repeat its value, so they can be stored and logged without copying
 * personal data around.
 */
public final class CustomerValidator {

    /** A deliberately loose shape check: something, one {@code @}, and a domain with at least one dot. */
    private static final Pattern EMAIL = Pattern.compile("[^@\\s]+@[^@\\s.]+(\\.[^@\\s.]+)+");

    private static final Set<String> COUNTRIES = Set.of(Locale.getISOCountries());

    /** @param customer the fields of the {@code customer} process variable */
    public ValidationResult validate(Map<?, ?> customer) {
        List<String> errors = new ArrayList<>();
        text(customer, "customerId", errors);
        text(customer, "name", errors);
        String email = text(customer, "email", errors);
        if (email != null && !EMAIL.matcher(email).matches()) {
            errors.add("email is not a valid address");
        }
        String country = text(customer, "country", errors);
        if (country != null && !COUNTRIES.contains(country)) {
            errors.add("country must be a two-letter ISO 3166 code in upper case");
        }
        return new ValidationResult(errors);
    }

    /** The field as non-blank text, or null after recording why it is not. */
    private static String text(Map<?, ?> customer, String field, List<String> errors) {
        Object value = customer.get(field);
        if (value != null && !(value instanceof String)) {
            errors.add(field + " must be text");
            return null;
        }
        String text = (String) value;
        if (text == null || text.isBlank()) {
            errors.add(field + " is required");
            return null;
        }
        return text;
    }
}
