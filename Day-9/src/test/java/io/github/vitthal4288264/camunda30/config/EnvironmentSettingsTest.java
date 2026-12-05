package io.github.vitthal4288264.camunda30.config;

import org.junit.jupiter.api.Test;

import java.net.URI;
import java.util.HashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class EnvironmentSettingsTest {

    private static final Map<String, String> OIDC = Map.of(
            "CAMUNDA_CLIENT_ID", "worker",
            "CAMUNDA_CLIENT_SECRET", "top-secret",
            "CAMUNDA_TOKEN_AUDIENCE", "orchestration",
            "CAMUNDA_ISSUER_URL", "https://idp.example.com/realms/camunda");

    private static final Map<String, String> SAAS = Map.of(
            "CAMUNDA_CLUSTER_ID", "my-cluster",
            "CAMUNDA_CLUSTER_REGION", "bru-2",
            "CAMUNDA_CLIENT_ID", "worker",
            "CAMUNDA_CLIENT_SECRET", "top-secret");

    private static Map<String, String> with(Map<String, String> base, String name, String value) {
        Map<String, String> copy = new HashMap<>(base);
        copy.put(name, value);
        return copy;
    }

    private static Map<String, String> without(Map<String, String> base, String name) {
        Map<String, String> copy = new HashMap<>(base);
        copy.remove(name);
        return copy;
    }

    private static ConnectionSettings.SelfManaged selfManaged(Map<String, String> env) {
        return assertInstanceOf(ConnectionSettings.SelfManaged.class, EnvironmentSettings.load(env));
    }

    private static String problem(Map<String, String> env) {
        return assertThrows(ConfigurationException.class, () -> EnvironmentSettings.load(env)).getMessage();
    }

    @Test
    void nothingSetMeansALocalClusterWithoutAuthentication() {
        ConnectionSettings.SelfManaged settings = selfManaged(Map.of());

        assertEquals(URI.create("http://localhost:8080"), settings.restAddress());
        assertEquals(URI.create("http://localhost:26500"), settings.grpcAddress());
        assertInstanceOf(Authentication.None.class, settings.authentication());
    }

    @Test
    void blankValuesCountAsUnset() {
        ConnectionSettings.SelfManaged settings = selfManaged(Map.of(
                "CAMUNDA_REST_ADDRESS", "", "CAMUNDA_BASIC_AUTH_USERNAME", "  ", "CAMUNDA_CLUSTER_ID", ""));

        assertEquals(URI.create("http://localhost:8080"), settings.restAddress());
        assertInstanceOf(Authentication.None.class, settings.authentication());
    }

    @Test
    void addressesComeFromTheEnvironment() {
        ConnectionSettings.SelfManaged settings = selfManaged(Map.of(
                "CAMUNDA_REST_ADDRESS", "https://camunda.example.com/orchestration",
                "CAMUNDA_GRPC_ADDRESS", "https://zeebe.example.com:443"));

        assertEquals(URI.create("https://camunda.example.com/orchestration"), settings.restAddress());
        assertEquals(URI.create("https://zeebe.example.com:443"), settings.grpcAddress());
    }

    @Test
    void addressesNeedAnHttpSchemeAndAHost() {
        assertTrue(problem(Map.of("CAMUNDA_REST_ADDRESS", "localhost:8080")).startsWith("CAMUNDA_REST_ADDRESS"));
        assertTrue(problem(Map.of("CAMUNDA_GRPC_ADDRESS", "grpc://localhost:26500"))
                .startsWith("CAMUNDA_GRPC_ADDRESS"));
        assertTrue(problem(Map.of("CAMUNDA_REST_ADDRESS", "http://bad host")).startsWith("CAMUNDA_REST_ADDRESS"));
    }

    @Test
    void restAddressMustNotCarryTheApiVersion() {
        assertTrue(problem(Map.of("CAMUNDA_REST_ADDRESS", "http://localhost:8080/v2")).contains("/v2"));
        assertTrue(problem(Map.of("CAMUNDA_REST_ADDRESS", "http://localhost:8080/v2/")).contains("/v2"));
    }

    @Test
    void passwordInsideAUrlIsRefusedAndNotEchoed() {
        String message = problem(Map.of("CAMUNDA_REST_ADDRESS", "http://demo:hunter2@localhost:8080"));

        assertTrue(message.contains("CAMUNDA_REST_ADDRESS"));
        assertFalse(message.contains("hunter2"));
    }

    @Test
    void usernameAndPasswordGiveBasicAuthentication() {
        Authentication authentication = selfManaged(Map.of(
                "CAMUNDA_BASIC_AUTH_USERNAME", "demo", "CAMUNDA_BASIC_AUTH_PASSWORD", "hunter2")).authentication();

        assertEquals(new Authentication.Basic("demo", "hunter2"), authentication);
    }

    @Test
    void halfOfBasicAuthenticationIsAnError() {
        assertTrue(problem(Map.of("CAMUNDA_BASIC_AUTH_USERNAME", "demo")).contains("CAMUNDA_BASIC_AUTH_PASSWORD"));
        assertTrue(problem(Map.of("CAMUNDA_BASIC_AUTH_PASSWORD", "x")).contains("CAMUNDA_BASIC_AUTH_USERNAME"));
    }

    @Test
    void basicAndOidcTogetherAreAnError() {
        Map<String, String> env = with(with(OIDC, "CAMUNDA_BASIC_AUTH_USERNAME", "demo"),
                "CAMUNDA_BASIC_AUTH_PASSWORD", "hunter2");

        assertTrue(problem(env).contains("CAMUNDA_CLIENT_ID"));
    }

    @Test
    void clientCredentialsGiveOidc() {
        Authentication.Oidc oidc = assertInstanceOf(Authentication.Oidc.class, selfManaged(OIDC).authentication());

        assertEquals("worker", oidc.clientId());
        assertEquals("orchestration", oidc.audience());
        assertEquals("https://idp.example.com/realms/camunda", oidc.issuerUrl());
        assertEquals(null, oidc.scope());
        assertEquals(null, oidc.authorizationServerUrl());
    }

    @Test
    void oidcNamesWhatIsMissing() {
        assertTrue(problem(without(OIDC, "CAMUNDA_CLIENT_SECRET")).contains("CAMUNDA_CLIENT_SECRET"));
        assertTrue(problem(without(OIDC, "CAMUNDA_TOKEN_AUDIENCE")).contains("CAMUNDA_TOKEN_AUDIENCE"));
        assertTrue(problem(without(OIDC, "CAMUNDA_ISSUER_URL")).contains("CAMUNDA_AUTHORIZATION_SERVER_URL"));
        assertTrue(problem(Map.of("CAMUNDA_TOKEN_SCOPE", "x")).contains("CAMUNDA_CLIENT_ID"));
    }

    @Test
    void clusterIdAndRegionGiveSaas() {
        assertEquals(new ConnectionSettings.Saas("my-cluster", "bru-2", "worker", "top-secret"),
                EnvironmentSettings.load(SAAS));
    }

    @Test
    void saasRefusesSettingsItWouldIgnore() {
        assertTrue(problem(without(SAAS, "CAMUNDA_CLUSTER_REGION")).contains("CAMUNDA_CLUSTER_REGION"));
        assertTrue(problem(with(SAAS, "CAMUNDA_REST_ADDRESS", "http://localhost:8080"))
                .contains("CAMUNDA_REST_ADDRESS"));
        assertTrue(problem(with(SAAS, "CAMUNDA_BASIC_AUTH_USERNAME", "demo"))
                .contains("CAMUNDA_BASIC_AUTH_USERNAME"));
        assertTrue(problem(with(SAAS, "CAMUNDA_ISSUER_URL", "https://idp.example.com"))
                .contains("CAMUNDA_ISSUER_URL"));
    }

    @Test
    void printingSettingsNeverShowsASecret() {
        String basic = EnvironmentSettings.load(Map.of(
                "CAMUNDA_BASIC_AUTH_USERNAME", "demo", "CAMUNDA_BASIC_AUTH_PASSWORD", "hunter2")).toString();

        assertTrue(basic.contains("demo"));
        assertFalse(basic.contains("hunter2"));
        assertFalse(EnvironmentSettings.load(OIDC).toString().contains("top-secret"));
        assertFalse(EnvironmentSettings.load(SAAS).toString().contains("top-secret"));
    }
}
