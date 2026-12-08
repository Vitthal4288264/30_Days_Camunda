package io.github.vitthal4288264.camunda30.payment;

import org.junit.jupiter.api.Test;

import java.net.URI;
import java.time.Duration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class PaymentApiSettingsTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    private static PaymentApiSettings settings(String url, String token) {
        return new PaymentApiSettings(URI.create(url), token, TIMEOUT);
    }

    @Test
    void appendsThePaymentsPathWithOrWithoutATrailingSlash() {
        assertEquals(URI.create("https://pay.example.com/api/payments"),
                settings("https://pay.example.com/api", null).paymentsUri());
        assertEquals(URI.create("http://localhost:8089/payments"),
                settings("http://localhost:8089/", null).paymentsUri());
    }

    @Test
    void treatsABlankTokenAsNoToken() {
        assertNull(settings("http://localhost:8089", "   ").token());
        assertNull(settings("http://localhost:8089", "").token());
        assertEquals("abc123", settings("http://localhost:8089", " abc123\n").token());
    }

    @Test
    void sendsATokenOverPlainHttpOnlyToThisMachine() {
        assertEquals("abc", settings("http://127.0.0.1:8089", "abc").token());
        assertEquals("abc", settings("http://[::1]:8089", "abc").token());
        assertEquals("abc", settings("https://pay.example.com", "abc").token());
        assertThrows(IllegalArgumentException.class, () -> settings("http://pay.example.com", "abc"));
        assertNull(settings("http://pay.example.com", null).token());
    }

    @Test
    void rejectsATokenThatCannotGoIntoAHeaderWithoutRepeatingIt() {
        IllegalArgumentException thrown = assertThrows(IllegalArgumentException.class,
                () -> settings("https://pay.example.com", "top\nsecret"));

        assertFalse(thrown.getMessage().contains("secret"));
    }

    @Test
    void rejectsUrlsThatAreNotUsable() {
        for (String url : new String[] {"pay.example.com", "ftp://pay.example.com", "https:///payments",
                "https://user:pw@pay.example.com", "https://pay.example.com?key=1", "https://pay.example.com#x"}) {
            assertThrows(IllegalArgumentException.class, () -> settings(url, null), url);
        }
    }

    @Test
    void needsAPositiveTimeout() {
        URI url = URI.create("https://pay.example.com");
        assertThrows(IllegalArgumentException.class, () -> new PaymentApiSettings(url, null, Duration.ZERO));
        assertThrows(IllegalArgumentException.class,
                () -> new PaymentApiSettings(url, null, Duration.ofSeconds(-1)));
        assertThrows(IllegalArgumentException.class, () -> new PaymentApiSettings(url, null, null));
    }

    @Test
    void doesNotPrintTheToken() {
        String text = settings("https://pay.example.com", "very-secret-value").toString();

        assertFalse(text.contains("very-secret-value"));
        assertTrue(text.contains("token=set"));
    }
}
