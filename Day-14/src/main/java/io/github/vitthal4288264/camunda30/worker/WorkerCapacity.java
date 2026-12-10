package io.github.vitthal4288264.camunda30.worker;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

/**
 * Arithmetic for sizing a job worker that runs on a fixed number of execution threads. No Spring and no Camunda
 * types.
 *
 * <p>The 8.10 "Writing good workers" page gives two rules for the Java client:
 * <ul>
 * <li>throughput is {@code execution threads / handler duration}; {@code max-jobs-active} does not change it;</li>
 * <li>{@code max-jobs-active} stays below {@code threads x (job timeout / handler duration)}, or jobs wait in the
 * worker's queue longer than their timeout, are handed out again, and are worked on twice.</li>
 * </ul>
 * The page says to use the worst-case duration of the handler, not the average. The page also says the formula
 * belongs to the Java client's worker; other clients size their capacity differently.
 */
public final class WorkerCapacity {

    private WorkerCapacity() {
    }

    /** The result of {@link #assess}: the numbers behind a worker's settings and what is wrong with them. */
    public record Report(
            String worker,
            int executionThreads,
            int maxJobsActive,
            Duration jobTimeout,
            Duration handlerDuration,
            double jobsPerSecond,
            long largestSafeMaxJobsActive,
            List<String> problems) {

        public boolean ok() {
            return problems.isEmpty();
        }
    }

    /** Jobs per second the execution threads can finish if every handler takes {@code handlerDuration}. */
    public static double jobsPerSecond(int executionThreads, Duration handlerDuration) {
        requireSizing(executionThreads, 1, handlerDuration, handlerDuration);
        return executionThreads * 1000.0 / handlerDuration.toMillis();
    }

    /**
     * The largest {@code max-jobs-active} that is still strictly below {@code threads x (timeout / duration)}. It is
     * 0 when the bound is 1 or less, for example one thread and a handler longer than the job timeout. A handler
     * that can take as long as the timeout is a problem of its own, and {@link #assess} reports it as one.
     */
    public static long largestSafeMaxJobsActive(int executionThreads, Duration jobTimeout, Duration handlerDuration) {
        requireSizing(executionThreads, 1, jobTimeout, handlerDuration);
        long bound = Math.multiplyExact((long) executionThreads, jobTimeout.toMillis());
        // ceil(bound / duration) - 1 is the largest whole number strictly below the exact quotient.
        return Math.max(0, Math.ceilDiv(bound, handlerDuration.toMillis()) - 1);
    }

    /**
     * Checks one worker's settings.
     *
     * @param handlerDuration the worst case of one handler call, not the average
     */
    public static Report assess(
            String worker, int executionThreads, int maxJobsActive, Duration jobTimeout, Duration handlerDuration) {
        requireSizing(executionThreads, maxJobsActive, jobTimeout, handlerDuration);
        long safe = largestSafeMaxJobsActive(executionThreads, jobTimeout, handlerDuration);
        List<String> problems = new ArrayList<>();
        if (handlerDuration.compareTo(jobTimeout) >= 0) {
            problems.add("a handler can take as long as the job timeout (" + handlerDuration + " against "
                    + jobTimeout + "), so a job can be handed out again while it is still running");
        } else if (maxJobsActive > safe) {
            problems.add("max-jobs-active " + maxJobsActive + " is above " + safe + ": with " + executionThreads
                    + " execution thread(s), jobs queued behind busy threads can wait longer than the job timeout "
                    + jobTimeout + " with handlers of " + handlerDuration);
        }
        return new Report(worker, executionThreads, maxJobsActive, jobTimeout, handlerDuration,
                jobsPerSecond(executionThreads, handlerDuration), safe, List.copyOf(problems));
    }

    private static void requireSizing(int executionThreads, int maxJobsActive, Duration jobTimeout, Duration handler) {
        if (executionThreads < 1) {
            throw new IllegalArgumentException("execution threads must be at least 1");
        }
        if (maxJobsActive < 1) {
            throw new IllegalArgumentException("max jobs active must be at least 1");
        }
        if (jobTimeout == null || jobTimeout.toMillis() < 1 || handler == null || handler.toMillis() < 1) {
            throw new IllegalArgumentException("durations must be at least one millisecond");
        }
    }
}
