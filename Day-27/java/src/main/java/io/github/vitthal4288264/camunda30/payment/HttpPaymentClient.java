package io.github.vitthal4288264.camunda30.payment;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/**
 * {@link PaymentClient} over HTTP and JSON, with the JDK's {@link HttpClient} and Jackson. No Spring and no Camunda
 * types, so it can be tested against a local HTTP server and reused anywhere.
 *
 * <p>The contract of this (made up) API: {@code POST {base}/payments} with a JSON {@link PaymentRequest} and an
 * {@code Idempotency-Key} header. {@code 200} or {@code 201} with a JSON {@link PaymentResponse} is an answer,
 * everything else is a {@link PaymentApiException}. The client does not retry: retries belong to the job.
 */
public final class HttpPaymentClient implements PaymentClient {

    private final PaymentApiSettings settings;
    private final HttpClient http;

    /**
     * By default Jackson reads the number 0, and the text "0", as the first constant of an enum. Here that constant
     * is APPROVED, so numbers are rejected.
     */
    private final ObjectMapper json = new ObjectMapper().enable(DeserializationFeature.FAIL_ON_NUMBERS_FOR_ENUMS);

    public HttpPaymentClient(PaymentApiSettings settings) {
        this.settings = settings;
        this.http = HttpClient.newBuilder().connectTimeout(settings.timeout()).build();
    }

    @Override
    public PaymentResponse charge(PaymentRequest request, String idempotencyKey) {
        HttpRequest.Builder call = HttpRequest.newBuilder(settings.paymentsUri())
                .timeout(settings.timeout())
                .header("Content-Type", "application/json")
                .header("Accept", "application/json")
                .header("Idempotency-Key", idempotencyKey)
                .POST(HttpRequest.BodyPublishers.ofByteArray(write(request)));
        if (settings.token() != null) {
            call.header("Authorization", "Bearer " + settings.token());
        }

        HttpResponse<String> response = exchange(call.build());
        int status = response.statusCode();
        if (status != 200 && status != 201) {
            throw new PaymentApiException("payment API answered HTTP " + status, status);
        }
        return read(response.body(), status);
    }

    /**
     * Sends the request and waits at most the configured timeout for the whole answer. {@code HttpRequest.timeout}
     * alone is not enough on JDK 21: once the response headers have arrived, a body that stalls is not cut off.
     */
    private HttpResponse<String> exchange(HttpRequest request) {
        CompletableFuture<HttpResponse<String>> pending =
                http.sendAsync(request, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        try {
            return pending.get(settings.timeout().toNanos(), TimeUnit.NANOSECONDS);
        } catch (TimeoutException e) {
            pending.cancel(true);
            throw timedOut(e);
        } catch (ExecutionException e) {
            Throwable cause = e.getCause();
            if (cause instanceof HttpTimeoutException) {
                throw timedOut(cause);
            }
            throw new PaymentApiException("payment API call failed: " + cause.getClass().getSimpleName(), cause);
        } catch (InterruptedException e) {
            pending.cancel(true);
            Thread.currentThread().interrupt();
            throw new PaymentApiException("interrupted while calling the payment API", e);
        }
    }

    private PaymentApiException timedOut(Throwable cause) {
        return new PaymentApiException("payment API did not answer within " + settings.timeout(), cause);
    }

    private byte[] write(PaymentRequest request) {
        try {
            return json.writeValueAsBytes(request);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("a PaymentRequest could not be written as JSON", e);
        }
    }

    private PaymentResponse read(String body, int status) {
        PaymentResponse response;
        try {
            response = json.readValue(body, PaymentResponse.class);
        } catch (JsonProcessingException e) {
            // Jackson's message can quote the body, so it is not chained.
            throw new PaymentApiException("payment API answered HTTP " + status + " with unreadable JSON", status);
        }
        if (response == null || response.status() == null
                || response.paymentId() == null || response.paymentId().isBlank()) {
            throw new PaymentApiException(
                    "payment API answered HTTP " + status + " without paymentId and status", status);
        }
        return response;
    }
}
