package io.github.vitthal4288264.camunda30;

import org.junit.jupiter.api.Test;

import java.io.ByteArrayOutputStream;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class WorkerAppTest {

    @Test
    void stopsBeforeOpeningAWorkerWhenTheSettingsAreWrong() throws InterruptedException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        ByteArrayOutputStream err = new ByteArrayOutputStream();

        int code = WorkerApp.run(Map.of("CAMUNDA_BASIC_AUTH_USERNAME", "demo"),
                new PrintStream(out, true, StandardCharsets.UTF_8),
                new PrintStream(err, true, StandardCharsets.UTF_8));

        assertEquals(WorkerApp.BAD_CONFIGURATION, code);
        assertTrue(err.toString(StandardCharsets.UTF_8).contains("CAMUNDA_BASIC_AUTH_PASSWORD"));
        assertEquals("", out.toString(StandardCharsets.UTF_8));
    }
}
