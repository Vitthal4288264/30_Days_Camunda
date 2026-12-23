package io.github.vitthal4288264.camunda30.config;

import java.net.URI;

/** Everything needed to build a client. Create one with {@link EnvironmentSettings#load}. */
public sealed interface ConnectionSettings {

    /** A cluster you run yourself: Camunda 8 Run, Docker Compose or Helm. */
    record SelfManaged(URI restAddress, URI grpcAddress, Authentication authentication)
            implements ConnectionSettings {
    }

    /** Camunda 8 SaaS. The client derives the addresses from the cluster id and region. */
    record Saas(String clusterId, String region, String clientId, String clientSecret)
            implements ConnectionSettings {
        @Override
        public String toString() {
            return "Saas[clusterId=" + clusterId + ", region=" + region + ", clientId=" + clientId
                    + ", clientSecret=***]";
        }
    }
}
