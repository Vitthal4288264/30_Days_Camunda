package io.github.vitthal4288264.camunda30;

import io.camunda.client.CamundaClient;
import io.camunda.client.api.worker.JobWorker;
import io.github.vitthal4288264.camunda30.config.CamundaClientFactory;
import io.github.vitthal4288264.camunda30.config.ConfigurationException;
import io.github.vitthal4288264.camunda30.config.ConnectionSettings;
import io.github.vitthal4288264.camunda30.config.EnvironmentSettings;
import io.github.vitthal4288264.camunda30.config.SecretFiles;
import io.github.vitthal4288264.camunda30.config.TenantSettings;
import io.github.vitthal4288264.camunda30.validation.CustomerValidator;
import io.github.vitthal4288264.camunda30.worker.CustomerValidationWorker;

import java.io.PrintStream;
import java.util.Map;
import java.util.concurrent.CountDownLatch;

/**
 * Runs the customer validation worker until the process is stopped, for example with Ctrl+C.
 *
 * <p>Exit code 2 means the settings are wrong.
 */
public final class WorkerApp {

    static final int STOPPED = 0;
    static final int BAD_CONFIGURATION = 2;

    private WorkerApp() {
    }

    public static void main(String[] args) throws InterruptedException {
        int code = run(System.getenv(), System.out, System.err);
        if (code != STOPPED) {
            System.exit(code);
        }
    }

    static int run(Map<String, String> env, PrintStream out, PrintStream err) throws InterruptedException {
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
        CamundaClient client = CamundaClientFactory.create(settings, tenants);
        JobWorker worker = new CustomerValidationWorker(new CustomerValidator()).open(client);
        CountDownLatch stopped = new CountDownLatch(1);
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            worker.close();
            client.close();
            stopped.countDown();
        }));
        out.println("worker open for job type " + CustomerValidationWorker.JOB_TYPE + " with " + settings
                + ", stop with Ctrl+C");
        stopped.await();
        return STOPPED;
    }
}
