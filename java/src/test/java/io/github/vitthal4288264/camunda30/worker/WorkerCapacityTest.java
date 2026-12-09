package io.github.vitthal4288264.camunda30.worker;

import org.junit.jupiter.api.Test;

import java.time.Duration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class WorkerCapacityTest {

    private static final Duration SECOND = Duration.ofSeconds(1);

    /** The example on the 8.10 "Writing good workers" page: 30 threads, 1,800 ms timeout, 300 ms handlers. */
    @Test
    void reproducesTheExampleOfTheDocs() {
        Duration timeout = Duration.ofMillis(1800);
        Duration handler = Duration.ofMillis(300);

        // "maxJobsActive should remain below 180", so 179 is the largest value that does.
        assertEquals(179, WorkerCapacity.largestSafeMaxJobsActive(30, timeout, handler));
        assertEquals(100.0, WorkerCapacity.jobsPerSecond(30, handler), 1e-9);
        assertTrue(WorkerCapacity.assess("w", 30, 179, timeout, handler).ok());
        assertFalse(WorkerCapacity.assess("w", 30, 180, timeout, handler).ok());
    }

    @Test
    void roundsDownToTheLargestWholeNumberBelowTheBound() {
        // 4 x 60 s / 7 s = 34.28...: 34 is below it, 35 is not.
        assertEquals(34, WorkerCapacity.largestSafeMaxJobsActive(4, Duration.ofSeconds(60), Duration.ofSeconds(7)));
        // 4 x 60 s / 10 s = 24 exactly: 24 is not below it.
        assertEquals(23, WorkerCapacity.largestSafeMaxJobsActive(4, Duration.ofSeconds(60), Duration.ofSeconds(10)));
    }

    @Test
    void throughputIsThreadsDividedByHandlerDurationAndIgnoresMaxJobsActive() {
        assertEquals(0.4, WorkerCapacity.jobsPerSecond(4, Duration.ofSeconds(10)), 1e-9);
        assertEquals(10.0, WorkerCapacity.jobsPerSecond(1, Duration.ofMillis(100)), 1e-9);
        assertEquals(WorkerCapacity.assess("w", 4, 1, Duration.ofMinutes(1), Duration.ofSeconds(10)).jobsPerSecond(),
                WorkerCapacity.assess("w", 4, 24, Duration.ofMinutes(1), Duration.ofSeconds(10)).jobsPerSecond());
    }

    @Test
    void theSettingsOfThisApplicationFitTheRule() {
        WorkerCapacity.Report report =
                WorkerCapacity.assess("process-payment", 4, 4, Duration.ofSeconds(60), Duration.ofSeconds(10));

        assertTrue(report.ok());
        assertEquals(23, report.largestSafeMaxJobsActive());
        assertEquals(0.4, report.jobsPerSecond(), 1e-9);
    }

    @Test
    void theSettingsOfDay12FitTheRuleToo() {
        // One thread, 4 jobs held, a 60 s timeout and calls of up to 10 s: 1 x 60 / 10 = 6, and 4 is below it.
        assertTrue(WorkerCapacity.assess("process-payment", 1, 4, Duration.ofSeconds(60), Duration.ofSeconds(10)).ok());
    }

    @Test
    void theStarterDefaultsDoNotFitACallThatMayTakeTenSeconds() {
        // The starter's documented defaults: 1 thread, 32 jobs held, a 5 minute timeout. 300 s / 10 s = 30.
        WorkerCapacity.Report report = WorkerCapacity.assess("w", 1, 32, Duration.ofMinutes(5), Duration.ofSeconds(10));

        assertFalse(report.ok());
        assertEquals(29, report.largestSafeMaxJobsActive());
        assertEquals(1, report.problems().size());
        assertTrue(report.problems().get(0).startsWith("max-jobs-active 32 is above 29"), report.problems().get(0));
    }

    @Test
    void warnsWhenAHandlerCanTakeAsLongAsTheJobTimeout() {
        WorkerCapacity.Report report = WorkerCapacity.assess("w", 4, 1, Duration.ofSeconds(10), Duration.ofSeconds(10));

        assertFalse(report.ok());
        assertEquals(1, report.problems().size());
        assertTrue(report.problems().get(0).contains("as long as the job timeout"), report.problems().get(0));
    }

    @Test
    void zeroIsTheAnswerWhenNotEvenOneJobFits() {
        assertEquals(0, WorkerCapacity.largestSafeMaxJobsActive(1, Duration.ofSeconds(5), Duration.ofSeconds(10)));
    }

    @Test
    void theProblemListCannotBeChanged() {
        WorkerCapacity.Report report = WorkerCapacity.assess("w", 1, 32, Duration.ofMinutes(5), Duration.ofSeconds(10));

        assertThrows(UnsupportedOperationException.class, () -> report.problems().add("x"));
    }

    @Test
    void refusesSettingsThatCannotBeRight() {
        assertThrows(IllegalArgumentException.class, () -> WorkerCapacity.assess("w", 0, 1, SECOND, SECOND));
        assertThrows(IllegalArgumentException.class, () -> WorkerCapacity.assess("w", 1, 0, SECOND, SECOND));
        assertThrows(IllegalArgumentException.class, () -> WorkerCapacity.assess("w", 1, 1, Duration.ZERO, SECOND));
        assertThrows(IllegalArgumentException.class, () -> WorkerCapacity.assess("w", 1, 1, SECOND, Duration.ZERO));
        assertThrows(IllegalArgumentException.class, () -> WorkerCapacity.assess("w", 1, 1, null, SECOND));
        assertThrows(IllegalArgumentException.class, () -> WorkerCapacity.jobsPerSecond(0, SECOND));
        assertThrows(IllegalArgumentException.class,
                () -> WorkerCapacity.largestSafeMaxJobsActive(1, SECOND, Duration.ofNanos(10)));
    }
}
