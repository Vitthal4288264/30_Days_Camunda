package io.github.vitthal4288264.camunda30.config;

import io.camunda.client.CamundaClient;
import io.camunda.client.CamundaClientConfiguration;
import io.camunda.client.impl.NoopCredentialsProvider;
import io.camunda.client.impl.basicauth.BasicAuthCredentialsProvider;
import io.camunda.client.impl.oauth.OAuthCredentialsProvider;
import org.junit.jupiter.api.Test;

import java.net.URI;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** Builds real clients and looks at their configuration. No request is sent, so no cluster is needed. */
class CamundaClientFactoryTest {

    private static final URI REST = URI.create("http://127.0.0.1:18080");
    private static final URI GRPC = URI.create("http://127.0.0.1:36500");

    private static CamundaClient selfManaged(Authentication authentication) {
        return CamundaClientFactory.create(new ConnectionSettings.SelfManaged(REST, GRPC, authentication));
    }

    @Test
    void addressesReachTheClientAndRestIsPreferred() {
        try (CamundaClient client = selfManaged(new Authentication.None())) {
            CamundaClientConfiguration configuration = client.getConfiguration();

            assertEquals(REST, configuration.getRestAddress());
            assertEquals(GRPC, configuration.getGrpcAddress());
            assertTrue(configuration.preferRestOverGrpc());
            assertInstanceOf(NoopCredentialsProvider.class, configuration.getCredentialsProvider());
        }
    }

    @Test
    void basicAuthenticationUsesTheBasicProvider() {
        try (CamundaClient client = selfManaged(new Authentication.Basic("demo", "hunter2"))) {
            assertInstanceOf(BasicAuthCredentialsProvider.class, client.getConfiguration().getCredentialsProvider());
        }
    }

    @Test
    void oidcUsesTheOAuthProvider() {
        Authentication oidc = new Authentication.Oidc("worker", "top-secret", "orchestration", null,
                "http://127.0.0.1:18081/token", null, null);

        try (CamundaClient client = selfManaged(oidc)) {
            assertInstanceOf(OAuthCredentialsProvider.class, client.getConfiguration().getCredentialsProvider());
        }
    }

    @Test
    void withoutTenantSettingsTheClientKeepsItsOwnDefault() {
        try (CamundaClient client = selfManaged(new Authentication.None())) {
            assertEquals("<default>", client.getConfiguration().getDefaultTenantId());
            assertEquals(List.of("<default>"), client.getConfiguration().getDefaultJobWorkerTenantIds());
        }
    }

    @Test
    void theTenantsOfTheSettingsReachTheClient() {
        TenantSettings tenants = TenantSettings.load(Map.of(
                "CAMUNDA_DEFAULT_TENANT_ID", "acme", "CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS", "acme,globex"));
        ConnectionSettings settings = new ConnectionSettings.SelfManaged(REST, GRPC, new Authentication.None());

        try (CamundaClient client = CamundaClientFactory.create(settings, tenants)) {
            assertEquals("acme", client.getConfiguration().getDefaultTenantId());
            assertEquals(List.of("acme", "globex"), client.getConfiguration().getDefaultJobWorkerTenantIds());
        }
    }

    @Test
    void saasAddressesAreDerivedFromClusterIdAndRegion() {
        ConnectionSettings settings = EnvironmentSettings.load(Map.of(
                "CAMUNDA_CLUSTER_ID", "my-cluster", "CAMUNDA_CLUSTER_REGION", "bru-2",
                "CAMUNDA_CLIENT_ID", "worker", "CAMUNDA_CLIENT_SECRET", "top-secret"));

        try (CamundaClient client = CamundaClientFactory.create(settings)) {
            CamundaClientConfiguration configuration = client.getConfiguration();
            String addresses = configuration.getRestAddress() + " " + configuration.getGrpcAddress();

            assertTrue(addresses.contains("my-cluster"), addresses);
            assertTrue(addresses.contains("bru-2"), addresses);
        }
    }
}
