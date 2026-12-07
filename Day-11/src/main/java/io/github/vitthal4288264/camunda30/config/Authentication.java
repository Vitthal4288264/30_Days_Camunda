package io.github.vitthal4288264.camunda30.config;

/**
 * How the application proves who it is to a self-managed Orchestration Cluster.
 *
 * <p>A record's generated {@code toString} prints every component, so the two records that hold a secret
 * override it.
 */
public sealed interface Authentication {

    /** No credentials: the default of a local Camunda 8 Run. */
    record None() implements Authentication {
    }

    /** Username and password, sent with every request. */
    record Basic(String username, String password) implements Authentication {
        @Override
        public String toString() {
            return "Basic[username=" + username + ", password=***]";
        }
    }

    /**
     * OIDC client credentials. The client fetches the token itself. At least one of the three URLs is set;
     * {@code scope} and the other URLs may be null.
     */
    record Oidc(String clientId, String clientSecret, String audience, String scope,
                String authorizationServerUrl, String wellKnownConfigurationUrl, String issuerUrl)
            implements Authentication {
        @Override
        public String toString() {
            return "Oidc[clientId=" + clientId + ", clientSecret=***, audience=" + audience + ", scope=" + scope
                    + ", authorizationServerUrl=" + authorizationServerUrl
                    + ", wellKnownConfigurationUrl=" + wellKnownConfigurationUrl + ", issuerUrl=" + issuerUrl + "]";
        }
    }
}
