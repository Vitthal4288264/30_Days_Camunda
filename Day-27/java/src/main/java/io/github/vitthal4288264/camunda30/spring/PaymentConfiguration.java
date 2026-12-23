package io.github.vitthal4288264.camunda30.spring;

import io.github.vitthal4288264.camunda30.payment.HttpPaymentClient;
import io.github.vitthal4288264.camunda30.payment.PaymentApiSettings;
import io.github.vitthal4288264.camunda30.payment.PaymentClient;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.net.URI;
import java.time.Duration;

/**
 * Builds the payment client from the {@code payment.api.*} properties.
 *
 * <p>The URL and the duration are read as text and converted here, so the same code works in a plain Spring context
 * (the test) and in the Spring Boot application. The token has no entry in {@code application.yaml}: set the
 * environment variable {@code PAYMENT_API_TOKEN}.
 */
@Configuration(proxyBeanMethods = false)
public class PaymentConfiguration {

    @Bean
    public PaymentApiSettings paymentApiSettings(
            @Value("${payment.api.base-url}") String baseUrl,
            @Value("${payment.api.token:}") String token,
            @Value("${payment.api.timeout:PT10S}") String timeout) {
        return new PaymentApiSettings(URI.create(baseUrl), token, Duration.parse(timeout));
    }

    @Bean
    public PaymentClient paymentClient(PaymentApiSettings settings) {
        return new HttpPaymentClient(settings);
    }
}
