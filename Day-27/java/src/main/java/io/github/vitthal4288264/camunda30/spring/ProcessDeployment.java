package io.github.vitthal4288264.camunda30.spring;

import io.camunda.client.annotation.Deployment;
import org.springframework.context.annotation.Configuration;

/**
 * Deploys the order model when the application starts, so the packaged application brings its process with it.
 *
 * <p>The class only exists to carry the annotation, as the Camunda docs show it: the starter looks for
 * {@code @Deployment} on beans, and this class is a bean because it is a {@code @Configuration} in the scanned
 * package. The model is a classpath resource packaged in the jar (see {@code src/main/resources/bpmn}); only the
 * combined {@code order-fulfillment} model is deployed. The single-worker models of days 9 to 13 are demos, and the
 * notes of those days deploy them by hand.
 *
 * <p>Deploying the same bytes again does not create a new version, as far as I know. I did not check that in the
 * docs, so a restart might add a version in Operate.
 *
 * <p>Setting {@code camunda.client.deployment.enabled=false} (environment variable
 * {@code CAMUNDA_CLIENT_DEPLOYMENT_ENABLED}) switches the deployment off, for example when a pipeline deploys
 * models on its own, and the workers should only work jobs.
 */
@Configuration(proxyBeanMethods = false)
@Deployment(resources = ProcessDeployment.MODEL)
public class ProcessDeployment {

    /** The classpath location of the model, also read by the tests. */
    public static final String MODEL = "classpath:bpmn/day14_order_fulfillment.bpmn";

    /** The id of the process in that model, which is what a client starts instances by. */
    public static final String PROCESS_ID = "order-fulfillment";
}
