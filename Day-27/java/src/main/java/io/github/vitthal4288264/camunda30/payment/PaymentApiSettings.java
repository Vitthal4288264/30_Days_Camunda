package io.github.vitthal4288264.camunda30.payment;

import java.net.URI;
import java.time.Duration;
import java.util.Set;

/**
 * Where the payment API is and how to talk to it.
 *
 * @param baseUrl for example {@code https://payments.example.com/api}; {@code /payments} is appended
 * @param token   bearer token, or {@code null}. A blank value counts as {@code null}
 * @param timeout the longest one call may take, from start to the last byte of the answer
 */
public record PaymentApiSettings(URI baseUrl, String token, Duration timeout) {

    private static final Set<String> LOOPBACK = Set.of("localhost", "127.0.0.1", "[::1]");

    public PaymentApiSettings {
        String scheme = baseUrl.getScheme();
        boolean https = "https".equalsIgnoreCase(scheme);
        if (!(https || "http".equalsIgnoreCase(scheme)) || baseUrl.getHost() == null) {
            throw new IllegalArgumentException("payment.api.base-url must be an http or https URL with a host");
        }
        if (baseUrl.getRawUserInfo() != null || baseUrl.getRawQuery() != null || baseUrl.getRawFragment() != null) {
            throw new IllegalArgumentException(
                    "payment.api.base-url must not contain credentials, a query or a fragment");
        }
        token = token == null || token.isBlank() ? null : token.strip();
        // The JDK quotes a header value it rejects in its exception, which would put the token into a log.
        if (token != null && !token.chars().allMatch(c -> c > ' ' && c < 127)) {
            throw new IllegalArgumentException("payment.api.token has characters that cannot go into a header");
        }
        if (token != null && !https && !LOOPBACK.contains(baseUrl.getHost())) {
            throw new IllegalArgumentException("refusing to send payment.api.token over plain http to another host");
        }
        if (timeout == null || timeout.isZero() || timeout.isNegative()) {
            throw new IllegalArgumentException("payment.api.timeout must be a positive duration");
        }
    }

    public URI paymentsUri() {
        String base = baseUrl.toString();
        return URI.create((base.endsWith("/") ? base.substring(0, base.length() - 1) : base) + "/payments");
    }

    /** Records print every component by default. The token must not end up in a log. */
    @Override
    public String toString() {
        return "PaymentApiSettings[baseUrl=" + baseUrl + ", token=" + (token == null ? "none" : "set")
                + ", timeout=" + timeout + "]";
    }
}
