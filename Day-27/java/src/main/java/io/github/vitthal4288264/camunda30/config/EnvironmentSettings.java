package io.github.vitthal4288264.camunda30.config;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Set;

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
 *
 * <p>Day 27: credentials are refused over plain http to any host but this machine, for the REST and gRPC addresses
 * and the token URLs, unless {@value #ALLOW_PLAINTEXT_CREDENTIALS} is {@code true}. That variable is this project's
 * own, like {@link #CLUSTER_ID}: it says that the network between the application and the cluster is trusted.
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
    public static final String ALLOW_PLAINTEXT_CREDENTIALS = "CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS";

    public static final URI DEFAULT_REST_ADDRESS = URI.create("http://localhost:8080");
    public static final URI DEFAULT_GRPC_ADDRESS = URI.create("http://localhost:26500");

    private static final String[] BASIC_NAMES = {USERNAME, PASSWORD};
    private static final String[] TOKEN_URL_NAMES =
            {AUTHORIZATION_SERVER_URL, WELL_KNOWN_CONFIGURATION_URL, ISSUER_URL};
    private static final Set<String> LOOPBACK_HOSTS = Set.of("localhost", "127.0.0.1", "::1", "[::1]");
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
        Authentication authentication = authentication();
        if (!(authentication instanceof Authentication.None) && !allowPlaintext()) {
            refusePlainHttp(REST_ADDRESS, rest);
            refusePlainHttp(GRPC_ADDRESS, grpc);
            if (authentication instanceof Authentication.Oidc oidc) {
                refusePlainHttp(AUTHORIZATION_SERVER_URL, oidc.authorizationServerUrl());
                refusePlainHttp(WELL_KNOWN_CONFIGURATION_URL, oidc.wellKnownConfigurationUrl());
                refusePlainHttp(ISSUER_URL, oidc.issuerUrl());
            }
        }
        return new ConnectionSettings.SelfManaged(rest, grpc, authentication);
    }

    private boolean allowPlaintext() {
        String flag = value(ALLOW_PLAINTEXT_CREDENTIALS);
        if (flag == null) {
            return false;
        }
        if (!"true".equalsIgnoreCase(flag.strip()) && !"false".equalsIgnoreCase(flag.strip())) {
            throw new ConfigurationException(ALLOW_PLAINTEXT_CREDENTIALS + " must be true or false");
        }
        return "true".equalsIgnoreCase(flag.strip());
    }

    /** The message names the variable, never the address: an address is not a secret, but it is not needed either. */
    private static void refusePlainHttp(String name, URI address) {
        refusePlainHttp(name, address == null ? null : address.toString());
    }

    private static void refusePlainHttp(String name, String address) {
        if (address == null) {
            return;
        }
        URI uri = URI.create(address);
        if ("http".equalsIgnoreCase(uri.getScheme()) && !LOOPBACK_HOSTS.contains(uri.getHost().toLowerCase())) {
            throw new ConfigurationException(name + " uses plain http, so the credentials would travel unencrypted. "
                    + "Use https, or set " + ALLOW_PLAINTEXT_CREDENTIALS
                    + "=true if the traffic stays on a network you trust");
        }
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
