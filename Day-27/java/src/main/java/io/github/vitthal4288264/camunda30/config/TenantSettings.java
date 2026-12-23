package io.github.vitthal4288264.camunda30.config;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * The tenants of a client: the default tenant of commands for one tenant (deploy, start an instance), and the tenants
 * whose jobs a worker fetches.
 *
 * <p>The variable names are the ones the Java client reads itself (Javadoc constants of 8.10.0-alpha3:
 * {@code CAMUNDA_DEFAULT_TENANT_ID} and {@code CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS}). The factory switches the
 * client's own reading of the environment off, so these are read, checked and applied here instead.
 *
 * <p>Without a setting the client uses the reserved tenant {@value #DEFAULT_TENANT}.
 *
 * @param defaultTenantId   null when not set
 * @param workerTenantIds   empty when not set
 */
public record TenantSettings(String defaultTenantId, List<String> workerTenantIds) {

    public static final String DEFAULT_TENANT_ID = "CAMUNDA_DEFAULT_TENANT_ID";
    public static final String WORKER_TENANT_IDS = "CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS";
    /** The reserved identifier of data that belongs to no tenant. */
    public static final String DEFAULT_TENANT = "<default>";
    /** Letters, digits, dash, underscore and dot, at most 31 characters (multi-tenancy page of the 8.10 docs). */
    private static final Pattern TENANT_ID = Pattern.compile("[A-Za-z0-9._-]{1,31}");

    public static final TenantSettings NONE = new TenantSettings(null, List.of());

    public TenantSettings {
        workerTenantIds = List.copyOf(workerTenantIds);
    }

    /** @throws ConfigurationException listing every problem found; no message repeats a value */
    public static TenantSettings load(Map<String, String> env) {
        List<String> problems = new ArrayList<>();
        String single = blankToNull(env.get(DEFAULT_TENANT_ID));
        if (single != null && !isValid(single)) {
            problems.add(notATenantId(DEFAULT_TENANT_ID));
        }
        List<String> many = new ArrayList<>();
        String raw = blankToNull(env.get(WORKER_TENANT_IDS));
        if (raw != null) {
            for (String entry : raw.split(",")) {
                if (!entry.isBlank()) {
                    many.add(entry.strip());
                }
            }
            if (many.stream().anyMatch(entry -> !isValid(entry))) {
                problems.add(notATenantId(WORKER_TENANT_IDS));
            }
            if (new HashSet<>(many).size() != many.size()) {
                problems.add(WORKER_TENANT_IDS + " lists a tenant more than once");
            }
        }
        if (!problems.isEmpty()) {
            throw new ConfigurationException(String.join("; ", problems));
        }
        return single == null && many.isEmpty() ? NONE : new TenantSettings(single, many);
    }

    /** A tenant id the docs allow, or the reserved {@value #DEFAULT_TENANT}. */
    public static boolean isValid(String value) {
        return DEFAULT_TENANT.equals(value) || TENANT_ID.matcher(value).matches();
    }

    /** One line for a log, empty when nothing is set. */
    public String describe() {
        List<String> parts = new ArrayList<>();
        if (defaultTenantId != null) {
            parts.add("tenant " + defaultTenantId);
        }
        if (!workerTenantIds.isEmpty()) {
            parts.add("job tenants " + String.join(", ", workerTenantIds));
        }
        return String.join(", ", parts);
    }

    private static String notATenantId(String name) {
        return name + " is not a tenant id: use letters, digits, dash, underscore and dot, at most 31 characters (or "
                + DEFAULT_TENANT + ")";
    }

    private static String blankToNull(String value) {
        return value == null || value.isBlank() ? null : value.strip();
    }
}
