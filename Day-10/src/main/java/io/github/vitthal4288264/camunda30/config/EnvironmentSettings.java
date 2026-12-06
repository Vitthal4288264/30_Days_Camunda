package io.github.vitthal4288264.camunda30.config;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

/**
 * Reads {@link ConnectionSettings} from environment variables and rejects half-finished or contradictory
 * setups before any request is sent.
 *
 * <p>The names are the ones the Camunda Java client reads itself, except {@link #CLUSTER_ID} and
 * {@link #CLUSTER_REGION}, which belong to this project. Which variables are set picks the mode:
 *
 * <ol>
 *   <li>a cluster id or region: SaaS</li>
 *   <li>else a basic auth username or password: basic authentication</li>
 *   <li>else any OIDC variable: OIDC client credentials</li>
 *   <li>else: no authentication</li>
 * </ol>
 *
 * <p>A blank value counts as unset, so a copied {@code .env.example} with empty lines is harmless.
 */
public final class EnvironmentSettings {

    public static final String REST_ADDRESS = "CAMUNDA_REST_ADDRESS";
    public static final String GRPC_ADDRESS = "CAMUNDA_GRPC_ADDRESS";
    public static final String USERNAME = "CAMUNDA_BASIC_AUTH_USERNAME";
    public static final String PASSWORD = "CAMUNDA_BASIC_AUTH_PASSWORD";
    public static final String CLIENT_ID = "CAMUNDA_CLIENT_ID";
    public static final String CLIENT_SECRET = "CAMUNDA_CLIENT_SECRET";
    public static final String AUDIENCE = "CAMUNDA_TOKEN_AUDIENCE";
    public static final String SCOPE = "CAMUNDA_TOKEN_SCOPE";
    public static final String AUTHORIZATION_SERVER_URL = "CAMUNDA_AUTHORIZATION_SERVER_URL";
    public static final String WELL_KNOWN_CONFIGURATION_URL = "CAMUNDA_WELL_KNOWN_CONFIGURATION_URL";
    public static final String ISSUER_URL = "CAMUNDA_ISSUER_URL";
    public static final String CLUSTER_ID = "CAMUNDA_CLUSTER_ID";
    public static final String CLUSTER_REGION = "CAMUNDA_CLUSTER_REGION";

    public static final URI DEFAULT_REST_ADDRESS = URI.create("http://localhost:8080");
    public static final URI DEFAULT_GRPC_ADDRESS = URI.create("http://localhost:26500");

    private static final String[] BASIC_NAMES = {USERNAME, PASSWORD};
    private static final String[] TOKEN_URL_NAMES =
            {AUTHORIZATION_SERVER_URL, WELL_KNOWN_CONFIGURATION_URL, ISSUER_URL};
    private static final String[] OIDC_NAMES = {CLIENT_ID, CLIENT_SECRET, AUDIENCE, SCOPE,
            AUTHORIZATION_SERVER_URL, WELL_KNOWN_CONFIGURATION_URL, ISSUER_URL};

    private final Map<String, String> env;

    private EnvironmentSettings(Map<String, String> env) {
        this.env = env;
    }

    /**
     * @param env usually {@code System.getenv()}
     * @throws ConfigurationException if the variables do not describe exactly one usable connection
     */
    public static ConnectionSettings load(Map<String, String> env) {
        return new EnvironmentSettings(env).read();
    }

    private ConnectionSettings read() {
        if (anySet(CLUSTER_ID, CLUSTER_REGION)) {
            return saas();
        }
        URI rest = restAddress();
        URI grpc = value(GRPC_ADDRESS) == null ? DEFAULT_GRPC_ADDRESS : url(GRPC_ADDRESS);
        return new ConnectionSettings.SelfManaged(rest, grpc, authentication());
    }

    private ConnectionSettings saas() {
        require("SaaS", CLUSTER_ID, CLUSTER_REGION, CLIENT_ID, CLIENT_SECRET);
        forbid("SaaS", REST_ADDRESS, GRPC_ADDRESS);
        forbid("SaaS", BASIC_NAMES);
        forbid("SaaS", AUDIENCE, SCOPE);
        forbid("SaaS", TOKEN_URL_NAMES);
        return new ConnectionSettings.Saas(value(CLUSTER_ID), value(CLUSTER_REGION), value(CLIENT_ID),
                value(CLIENT_SECRET));
    }

    private Authentication authentication() {
        if (anySet(BASIC_NAMES)) {
            require("basic authentication", BASIC_NAMES);
            forbid("basic authentication", OIDC_NAMES);
            return new Authentication.Basic(value(USERNAME), value(PASSWORD));
        }
        if (anySet(OIDC_NAMES)) {
            require("OIDC", CLIENT_ID, CLIENT_SECRET, AUDIENCE);
            if (!anySet(TOKEN_URL_NAMES)) {
                throw new ConfigurationException("OIDC needs one of " + String.join(", ", TOKEN_URL_NAMES));
            }
            return new Authentication.Oidc(value(CLIENT_ID), value(CLIENT_SECRET), value(AUDIENCE), value(SCOPE),
                    optionalUrl(AUTHORIZATION_SERVER_URL), optionalUrl(WELL_KNOWN_CONFIGURATION_URL),
                    optionalUrl(ISSUER_URL));
        }
        return new Authentication.None();
    }

    private URI restAddress() {
        if (value(REST_ADDRESS) == null) {
            return DEFAULT_REST_ADDRESS;
        }
        URI address = url(REST_ADDRESS);
        String path = address.getPath();
        if (path.endsWith("/v2") || path.endsWith("/v2/")) {
            throw new ConfigurationException(REST_ADDRESS + " must not end in /v2, the Java client adds it");
        }
        return address;
    }

    private String optionalUrl(String name) {
        return value(name) == null ? null : url(name).toString();
    }

    /** An absolute http or https URL without credentials in it. */
    private URI url(String name) {
        String text = value(name).strip();
        URI uri;
        try {
            uri = new URI(text);
        } catch (URISyntaxException e) {
            throw new ConfigurationException(name + " is not a valid URL");
        }
        String scheme = uri.getScheme();
        boolean web = "http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme);
        if (!web || uri.getHost() == null) {
            throw new ConfigurationException(name + " must look like http://host:port or https://host:port");
        }
        if (uri.getRawUserInfo() != null) {
            throw new ConfigurationException(name + " must not contain a username or password");
        }
        return uri;
    }

    private String value(String name) {
        String value = env.get(name);
        return value == null || value.isBlank() ? null : value;
    }

    private boolean anySet(String... names) {
        return Arrays.stream(names).anyMatch(name -> value(name) != null);
    }

    private void require(String mode, String... names) {
        List<String> missing = Arrays.stream(names).filter(name -> value(name) == null).toList();
        if (!missing.isEmpty()) {
            throw new ConfigurationException(mode + " also needs " + String.join(", ", missing));
        }
    }

    private void forbid(String mode, String... names) {
        List<String> extra = new ArrayList<>();
        for (String name : names) {
            if (value(name) != null) {
                extra.add(name);
            }
        }
        if (!extra.isEmpty()) {
            throw new ConfigurationException(mode + " does not use " + String.join(", ", extra) + ", unset it");
        }
    }
}
