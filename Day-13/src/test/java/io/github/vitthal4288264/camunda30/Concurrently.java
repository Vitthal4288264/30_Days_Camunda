package io.github.vitthal4288264.camunda30;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Test helper: runs calls on a fixed pool of threads that all start at the same moment. */
public final class Concurrently {

    private Concurrently() {
    }

    /**
     * Submits every task, lets the pool start them together, and returns the results in the order of the tasks. A
     * task that throws makes this throw. Nothing waits longer than 30 seconds.
     *
     * <p>There may be more tasks than threads. The tasks wait for the start signal, which is given after all of them
     * are submitted, so the ones that have a thread start together and the rest follow as threads free up.
     */
    public static <T> List<T> run(int threads, List<? extends Callable<T>> tasks) throws Exception {
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        try {
            CountDownLatch start = new CountDownLatch(1);
            List<Future<T>> futures = new ArrayList<>();
            for (Callable<T> task : tasks) {
                futures.add(pool.submit(() -> {
                    start.await();
                    return task.call();
                }));
            }
            start.countDown();
            List<T> results = new ArrayList<>();
            for (Future<T> future : futures) {
                results.add(future.get(30, TimeUnit.SECONDS));
            }
            return results;
        } finally {
            pool.shutdownNow();
        }
    }
}
