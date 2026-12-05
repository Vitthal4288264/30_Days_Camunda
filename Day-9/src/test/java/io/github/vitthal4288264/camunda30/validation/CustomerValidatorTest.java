package io.github.vitthal4288264.camunda30.validation;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class CustomerValidatorTest {

    private final CustomerValidator validator = new CustomerValidator();

    private static Map<String, Object> customer() {
        Map<String, Object> customer = new HashMap<>();
        customer.put("customerId", "C-1001");
        customer.put("name", "Asha Rao");
        customer.put("email", "asha.rao@example.com");
        customer.put("country", "IN");
        return customer;
    }

    private List<String> errorsWith(String field, Object value) {
        Map<String, Object> customer = customer();
        customer.put(field, value);
        return validator.validate(customer).errors();
    }

    @Test
    void acceptsACompleteCustomer() {
        ValidationResult result = validator.validate(customer());

        assertTrue(result.valid());
        assertEquals(List.of(), result.errors());
    }

    @Test
    void ignoresFieldsItHasNoRuleFor() {
        assertEquals(List.of(), errorsWith("nickname", 7));
    }

    @Test
    void reportsEveryMissingFieldAtOnce() {
        ValidationResult result = validator.validate(Map.of());

        assertFalse(result.valid());
        assertEquals(List.of("customerId is required", "name is required", "email is required",
                "country is required"), result.errors());
    }

    @Test
    void treatsNullAndBlankAsMissing() {
        assertEquals(List.of("name is required"), errorsWith("name", null));
        assertEquals(List.of("name is required"), errorsWith("name", "   "));
    }

    @Test
    void rejectsValuesThatAreNotText() {
        assertEquals(List.of("customerId must be text"), errorsWith("customerId", 1001));
        assertEquals(List.of("email must be text"), errorsWith("email", List.of("asha.rao@example.com")));
    }

    @ParameterizedTest
    @ValueSource(strings = {"asha.example.com", "asha@example", "asha@@example.com", "asha@example..com",
            "asha rao@example.com", " asha@example.com", "@example.com"})
    void rejectsBadEmailAddresses(String email) {
        assertEquals(List.of("email is not a valid address"), errorsWith("email", email));
    }

    @ParameterizedTest
    @ValueSource(strings = {"XX", "in", "IND", "India"})
    void rejectsUnknownCountryCodes(String country) {
        assertEquals(List.of("country must be a two-letter ISO 3166 code in upper case"),
                errorsWith("country", country));
    }

    @Test
    void errorsDoNotRepeatTheRejectedValue() {
        String errors = String.join(" ", errorsWith("email", "secret-person-at-nowhere"));

        assertFalse(errors.contains("secret-person"), errors);
    }

    @Test
    void theResultCannotBeChanged() {
        List<String> errors = validator.validate(Map.of()).errors();

        assertThrows(UnsupportedOperationException.class, errors::clear);
    }
}
