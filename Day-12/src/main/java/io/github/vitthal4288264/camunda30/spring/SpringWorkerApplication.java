package io.github.vitthal4288264.camunda30.spring;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.ApplicationListener;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.event.ContextClosedEvent;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * The day 10 worker as a Spring Boot application.
 *
 * <p>Starting it creates the Camunda client from the {@code camunda.client.*} properties and opens one job worker
 * for every {@code @JobWorker} method found on a bean. Stop it with Ctrl+C: Spring's shutdown hook closes the
 * context, and that closes the client and the workers.
 *
 * <p>Component scanning starts in this package, so only the classes under {@code ...camunda30.spring} are picked up.
 * The plain Java classes from days 8 and 9 stay out of the context.
 */
@SpringBootApplication
public class SpringWorkerApplication {

    public static void main(String[] args) throws InterruptedException {
        awaitClose(SpringApplication.run(SpringWorkerApplication.class, args));
    }

    /**
     * Blocks until the context has been closed. A Spring Boot application without a web server has nothing else
     * to keep {@code main} busy, and I did not check whether the threads of the Camunda client are daemon threads.
     * Waiting here makes the lifetime of the program explicit instead of depending on that.
     *
     * <p>The close event wakes the wait at once. The one-second check of {@code isActive()} covers a close that
     * began before the listener was added.
     */
    static void awaitClose(ConfigurableApplicationContext context) throws InterruptedException {
        CountDownLatch closed = new CountDownLatch(1);
        context.addApplicationListener((ApplicationListener<ContextClosedEvent>) event -> closed.countDown());
        while (context.isActive()) {
            if (closed.await(1, TimeUnit.SECONDS)) {
                return;
            }
        }
    }
}
