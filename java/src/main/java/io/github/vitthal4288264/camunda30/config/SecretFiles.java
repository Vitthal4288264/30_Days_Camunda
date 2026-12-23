package io.github.vitthal4288264.camunda30.config;

import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.nio.file.InvalidPathException;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Secrets from files: {@code NAME_FILE=/path} instead of {@code NAME=value}, for the two secrets of the connection.
 *
 * <p>Docker and Kubernetes can mount a secret as a file. A file does not show up in {@code docker inspect}, in a crash
 * report that lists the environment, or in the environment of child processes, which a variable does.
 *
 * <p>The rules are the ones of {@code python/src/camunda30/secret_files.py}: one line, at most 8192 bytes, UTF-8, a
 * variable and its file never together. The messages name the variable and never quote the path or the content, so a
 * secret pasted into {@code NAME_FILE} by mistake does not end up in a log.
 *
 * <p>This covers the plain Java client of day 8 ({@link EnvironmentSettings}). The Spring Boot worker binds Spring
 * properties instead; it reads files with Spring's own configuration trees, see docs/day27_security.md.
 */
public final class SecretFiles {

    /** The secrets of the connection to Camunda, as in {@link EnvironmentSettings}. */
    public static final List<String> SECRET_VARIABLES =
            List.of(EnvironmentSettings.PASSWORD, EnvironmentSettings.CLIENT_SECRET);
    public static final String SUFFIX = "_FILE";
    /** A sanity limit of this project: a password or a token is far shorter. */
    public static final int MAX_SECRET_BYTES = 8192;

    private SecretFiles() {
    }

    /**
     * @return a copy of {@code env} in which every {@code NAME_FILE} that is set has put its content into {@code NAME}
     * @throws ConfigurationException listing every file that cannot be used
     */
    public static Map<String, String> resolve(Map<String, String> env) {
        Map<String, String> resolved = new HashMap<>(env);
        List<String> problems = new ArrayList<>();
        for (String name : SECRET_VARIABLES) {
            String fileVariable = name + SUFFIX;
            String path = blankToNull(env.get(fileVariable));
            if (path == null) {
                continue;
            }
            if (blankToNull(env.get(name)) != null) {
                problems.add(name + " and " + fileVariable + " are both set; set only one");
                continue;
            }
            readOne(fileVariable, path, name, resolved, problems);
        }
        if (!problems.isEmpty()) {
            throw new ConfigurationException(String.join("; ", problems));
        }
        return resolved;
    }

    private static void readOne(String fileVariable, String path, String name, Map<String, String> resolved,
                                List<String> problems) {
        byte[] data;
        String value;
        try (InputStream in = java.nio.file.Files.newInputStream(Path.of(path))) {
            data = in.readNBytes(MAX_SECRET_BYTES + 1);
            value = StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(data)).toString().strip(); // an editor or "echo" leaves a newline
        } catch (IOException | InvalidPathException e) {
            // CharacterCodingException is an IOException too: the file is not UTF-8.
            String kind = e instanceof CharacterCodingException ? "UnicodeDecodeError" : e.getClass().getSimpleName();
            problems.add(fileVariable + ": the file cannot be read (" + kind + ")");
            return;
        }
        if (data.length > MAX_SECRET_BYTES) {
            problems.add(fileVariable + ": the file is larger than " + MAX_SECRET_BYTES + " bytes");
        } else if (value.isEmpty()) {
            problems.add(fileVariable + ": the file is empty");
        } else if (value.indexOf('\n') >= 0 || value.indexOf('\r') >= 0) {
            problems.add(fileVariable + ": the file must hold one line");
        } else {
            resolved.put(name, value);
        }
    }

    private static String blankToNull(String value) {
        return value == null || value.isBlank() ? null : value.strip();
    }
}
