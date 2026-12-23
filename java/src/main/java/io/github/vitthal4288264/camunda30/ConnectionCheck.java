package io.github.vitthal4288264.camunda30;

import io.camunda.client.CamundaClient;
import io.camunda.client.api.response.Topology;
import io.github.vitthal4288264.camunda30.config.CamundaClientFactory;
import io.github.vitthal4288264.camunda30.config.ConfigurationException;
import io.github.vitthal4288264.camunda30.config.ConnectionSettings;
import io.github.vitthal4288264.camunda30.config.EnvironmentSettings;
import io.github.vitthal4288264.camunda30.config.SecretFiles;
import io.github.vitthal4288264.camunda30.config.TenantSettings;

import java.io.PrintStream;
import java.util.Map;

/**
 * Connects with the settings from the environment and asks the cluster for its topology.
 *
 * <p>Exit codes: 0 connected, 1 the request failed, 2 the settings are wrong.
 */
public final class ConnectionCheck {

    static final int CONNECTED = 0;
    static final int CONNECTION_FAILED = 1;
    static final int BAD_CONFIGURATION = 2;

    private ConnectionCheck() {
    }

    public static void main(String[] args) {
        int code = run(System.getenv(), System.out, System.err);
        if (code != CONNECTED) {
            System.exit(code);
        }
    }

    static int run(Map<String, String> env, PrintStream out, PrintStream err) {
        ConnectionSettings settings;
        TenantSettings tenants;
        try {
            Map<String, String> resolved = SecretFiles.resolve(env);
            settings = EnvironmentSettings.load(resolved);
            tenants = TenantSettings.load(resolved);
        } catch (ConfigurationException e) {
            err.println("configuration error: " + e.getMessage());
            return BAD_CONFIGURATION;
        }
        out.println("connecting with " + settings);
        try (CamundaClient client = CamundaClientFactory.create(settings, tenants)) {
            Topology topology = client.newTopologyRequest().execute();
            out.printf("connected: gateway %s, %d broker(s), %d partition(s), replication factor %d%n",
                    topology.getGatewayVersion(), topology.getBrokers().size(), topology.getPartitionsCount(),
                    topology.getReplicationFactor());
            return CONNECTED;
        } catch (RuntimeException e) {
            err.println("connection failed: " + e.getMessage());
            return CONNECTION_FAILED;
        }
    }
}
