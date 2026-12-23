package io.github.vitthal4288264.camunda30.config;

import io.camunda.client.CamundaClient;
import io.camunda.client.CamundaClientBuilder;
import io.camunda.client.CredentialsProvider;
import io.camunda.client.impl.NoopCredentialsProvider;
import io.camunda.client.impl.basicauth.BasicAuthCredentialsProviderBuilder;
import io.camunda.client.impl.oauth.OAuthCredentialsProviderBuilder;

/**
 * Turns validated settings into a {@link CamundaClient}. Building a client sends nothing; the first request does.
 *
 * <p>By default the client lets environment variables override values set in code. That is switched off here, so
 * the client uses exactly what {@link EnvironmentSettings} and {@link TenantSettings} read and checked.
 */
public final class CamundaClientFactory {

    private CamundaClientFactory() {
    }

    /** The caller owns the client and must close it. Every tenant call uses the {@code <default>} tenant. */
    public static CamundaClient create(ConnectionSettings settings) {
        return create(settings, TenantSettings.NONE);
    }

    /**
     * The caller owns the client and must close it.
     *
     * @param tenants the default tenant of commands and the tenants whose jobs workers fetch; settings that are not
     *                set leave the client's own default, the {@code <default>} tenant
     */
    public static CamundaClient create(ConnectionSettings settings, TenantSettings tenants) {
        CamundaClientBuilder builder = switch (settings) {
            case ConnectionSettings.SelfManaged cluster -> CamundaClient.newClientBuilder()
                    .restAddress(cluster.restAddress())
                    .grpcAddress(cluster.grpcAddress())
                    .credentialsProvider(credentials(cluster.authentication()))
                    .applyEnvironmentVariableOverrides(false);
            case ConnectionSettings.Saas saas -> CamundaClient.newCloudClientBuilder()
                    .withClusterId(saas.clusterId())
                    .withClientId(saas.clientId())
                    .withClientSecret(saas.clientSecret())
                    .withRegion(saas.region())
                    .applyEnvironmentVariableOverrides(false);
        };
        if (tenants.defaultTenantId() != null) {
            builder.defaultTenantId(tenants.defaultTenantId());
        }
        if (!tenants.workerTenantIds().isEmpty()) {
            builder.defaultJobWorkerTenantIds(tenants.workerTenantIds());
        }
        return builder.build();
    }

    private static CredentialsProvider credentials(Authentication authentication) {
        return switch (authentication) {
            case Authentication.None none -> new NoopCredentialsProvider();
            case Authentication.Basic basic -> new BasicAuthCredentialsProviderBuilder()
                    .applyEnvironmentOverrides(false)
                    .username(basic.username())
                    .password(basic.password())
                    .build();
            case Authentication.Oidc oidc -> oidcCredentials(oidc);
        };
    }

    private static CredentialsProvider oidcCredentials(Authentication.Oidc oidc) {
        OAuthCredentialsProviderBuilder builder = new OAuthCredentialsProviderBuilder()
                .applyEnvironmentOverrides(false)
                .clientId(oidc.clientId())
                .clientSecret(oidc.clientSecret())
                .audience(oidc.audience());
        if (oidc.scope() != null) {
            builder.scope(oidc.scope());
        }
        if (oidc.authorizationServerUrl() != null) {
            builder.authorizationServerUrl(oidc.authorizationServerUrl());
        }
        if (oidc.wellKnownConfigurationUrl() != null) {
            builder.wellKnownConfigurationUrl(oidc.wellKnownConfigurationUrl());
        }
        if (oidc.issuerUrl() != null) {
            builder.issuerUrl(oidc.issuerUrl());
        }
        return builder.build();
    }
}
