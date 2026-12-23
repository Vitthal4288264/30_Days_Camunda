package io.github.vitthal4288264.camunda30.spring;

import io.github.vitthal4288264.camunda30.validation.CustomerValidator;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Registers the plain Java classes of the project as beans.
 *
 * <p>{@link CustomerValidator} has no Spring annotation on purpose: it is the same class the day 9 worker uses,
 * and it stays free of framework types. A {@code @Bean} method is how such a class joins the context.
 */
@Configuration(proxyBeanMethods = false)
public class WorkerConfiguration {

    @Bean
    public CustomerValidator customerValidator() {
        return new CustomerValidator();
    }
}
