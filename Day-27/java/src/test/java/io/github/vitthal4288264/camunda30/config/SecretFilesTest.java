package io.github.vitthal4288264.camunda30.config;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** Secrets from files (day 27): what is read, what is refused, and that no message gives a path or a value away. */
class SecretFilesTest {

    private static final String SECRET = "s3cret-value";

    private static String file(Path dir, String name, byte[] content) throws IOException {
        Path path = dir.resolve(name);
        Files.write(path, content);
        return path.toString();
    }

    private static String file(Path dir, String content) throws IOException {
        return file(dir, "secret", content.getBytes(StandardCharsets.UTF_8));
    }

    private static String problem(Map<String, String> env) {
        return assertThrows(ConfigurationException.class, () -> SecretFiles.resolve(env)).getMessage();
    }

    @Test
    void theContentOfTheFileBecomesTheVariableWithoutTheNewline(@TempDir Path dir) throws IOException {
        for (String name : SecretFiles.SECRET_VARIABLES) {
            Map<String, String> env = Map.of(name + "_FILE", file(dir, SECRET + "\n"));

            Map<String, String> resolved = SecretFiles.resolve(env);

            assertEquals(SECRET, resolved.get(name));
            assertFalse(env.containsKey(name)); // the map that came in is not changed
        }
    }

    @Test
    void withoutFileVariablesNothingChangesAndNothingIsRead() {
        Map<String, String> env = Map.of("CAMUNDA_CLIENT_SECRET", "direct", "CAMUNDA_CLIENT_SECRET_FILE", "  ",
                "OTHER_FILE", "/does/not/exist");

        assertEquals(env, SecretFiles.resolve(env));
    }

    @Test
    void theVariableAndItsFileTogetherAreRefused(@TempDir Path dir) throws IOException {
        Map<String, String> env = Map.of("CAMUNDA_BASIC_AUTH_PASSWORD", "direct",
                "CAMUNDA_BASIC_AUTH_PASSWORD_FILE", file(dir, SECRET));

        assertEquals("CAMUNDA_BASIC_AUTH_PASSWORD and CAMUNDA_BASIC_AUTH_PASSWORD_FILE are both set; set only one",
                problem(env));
    }

    @Test
    void aFileThatCannotBeASecretIsRefused(@TempDir Path dir) throws IOException {
        String variable = "CAMUNDA_CLIENT_SECRET_FILE";

        assertEquals(variable + ": the file is empty", problem(Map.of(variable, file(dir, ""))));
        assertEquals(variable + ": the file is empty", problem(Map.of(variable, file(dir, "  \n"))));
        assertEquals(variable + ": the file must hold one line", problem(Map.of(variable, file(dir, "first\nsecond\n"))));
        assertEquals(variable + ": the file must hold one line", problem(Map.of(variable, file(dir, "first\rsecond"))));
        assertEquals(variable + ": the file is larger than 8192 bytes",
                problem(Map.of(variable, file(dir, "big", "x".repeat(SecretFiles.MAX_SECRET_BYTES + 1)
                        .getBytes(StandardCharsets.UTF_8)))));
        assertEquals(variable + ": the file cannot be read (UnicodeDecodeError)",
                problem(Map.of(variable, file(dir, "binary", new byte[] {(byte) 0xff, (byte) 0xfe, (byte) 0xfd}))));
    }

    @Test
    void aFileOfExactlyTheLimitIsAccepted(@TempDir Path dir) throws IOException {
        String longest = "x".repeat(SecretFiles.MAX_SECRET_BYTES);

        Map<String, String> resolved = SecretFiles.resolve(Map.of("CAMUNDA_CLIENT_SECRET_FILE", file(dir, longest)));

        assertEquals(longest, resolved.get("CAMUNDA_CLIENT_SECRET"));
    }

    @Test
    void everyBadFileIsReportedAndNoMessageGivesAPathOrAValueAway(@TempDir Path dir) throws IOException {
        Map<String, String> env = Map.of(
                "CAMUNDA_BASIC_AUTH_PASSWORD_FILE", file(dir, SECRET + "\nsecond"),
                "CAMUNDA_CLIENT_SECRET_FILE", dir.resolve("missing").toString());

        String message = problem(env);

        assertTrue(message.contains("CAMUNDA_BASIC_AUTH_PASSWORD_FILE: the file must hold one line"), message);
        assertTrue(message.contains("CAMUNDA_CLIENT_SECRET_FILE: the file cannot be read (NoSuchFileException)"), message);
        assertFalse(message.contains(SECRET), message);
        assertFalse(message.contains(dir.toString()), message);
    }

    @Test
    void aPathWithANulCharacterIsAProblemNotACrash() {
        String message = problem(Map.of("CAMUNDA_CLIENT_SECRET_FILE", "/tmp/a\0b"));

        assertEquals("CAMUNDA_CLIENT_SECRET_FILE: the file cannot be read (InvalidPathException)", message);
    }

    @Test
    void theResolvedSecretIsWhatTheSettingsLayerReads(@TempDir Path dir) throws IOException {
        Map<String, String> env = Map.of("CAMUNDA_BASIC_AUTH_USERNAME", "demo",
                "CAMUNDA_BASIC_AUTH_PASSWORD_FILE", file(dir, SECRET + "\n"));

        ConnectionSettings.SelfManaged settings = (ConnectionSettings.SelfManaged)
                EnvironmentSettings.load(SecretFiles.resolve(env));

        assertEquals(new Authentication.Basic("demo", SECRET), settings.authentication());
    }
}
