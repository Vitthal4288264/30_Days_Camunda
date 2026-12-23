package io.github.vitthal4288264.camunda30.spring;

import io.github.vitthal4288264.camunda30.worker.WorkerCapacity;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.time.Duration;

/**
 * Checks the payment worker's settings against the sizing rule at startup and writes the result to the log.
 *
 * <p>The payment worker is the one that blocks: each job waits for an HTTP call that may take as long as
 * {@code payment.api.timeout}, so that is its worst-case handler duration. The properties are read in their
 * canonical form (lower case, dashes), with the starter's documented defaults when they are not set. Spring Boot's
 * relaxed binding should then also find them under environment variable names; I did not check that. Nothing is
 * changed and nothing fails: a bad combination is a warning, because the decision is the operator's.
 */
@Configuration(proxyBeanMethods = false)
public class CapacityConfiguration {

    private static final Logger LOG = LoggerFactory.getLogger(CapacityConfiguration.class);

    @Bean
    public WorkerCapacity.Report paymentWorkerCapacity(
            @Value("${camunda.client.execution-threads:1}") int executionThreads,
            @Value("${camunda.client.worker.override.process-payment.max-jobs-active:32}") int maxJobsActive,
            @Value("${camunda.client.worker.override.process-payment.timeout:PT5M}") String jobTimeout,
            @Value("${payment.api.timeout:PT10S}") String paymentApiTimeout) {
        WorkerCapacity.Report report = WorkerCapacity.assess(
                PaymentJobs.JOB_TYPE, executionThreads, maxJobsActive,
                Duration.parse(jobTimeout), Duration.parse(paymentApiTimeout));
        LOG.info("worker {}: {} execution thread(s), max-jobs-active {} (largest safe value {}), job timeout {}, "
                        + "handler up to {}, at most {} jobs per second",
                report.worker(), report.executionThreads(), report.maxJobsActive(), report.largestSafeMaxJobsActive(),
                report.jobTimeout(), report.handlerDuration(), report.jobsPerSecond());
        report.problems().forEach(problem -> LOG.warn("worker {}: {}", report.worker(), problem));
        return report;
    }
}
