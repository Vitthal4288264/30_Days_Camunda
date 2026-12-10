package io.github.vitthal4288264.camunda30.model;

import io.camunda.client.exception.BpmnError;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;
import org.xml.sax.InputSource;

import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilder;
import javax.xml.parsers.DocumentBuilderFactory;
import java.io.IOException;
import java.io.InputStream;
import java.io.StringReader;
import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * A very small stand-in for the process engine, for tests that run without Docker or a cluster.
 *
 * <p>It reads a BPMN file and walks it from the start event to an end event. At a service task it calls the
 * registered worker for the task's job type, merges the returned variables, and carries on. At an exclusive gateway it
 * takes the first flow whose condition holds, or the default flow. A {@link BpmnError} thrown by a worker is caught by a
 * boundary error event of the task, as in the engine. Any other exception stops the walk: in the engine that is a
 * failed job, with a retry left or an incident.
 *
 * <p>What it is for: the model and the worker code are checked against each other (job types, variable names and
 * values, error codes), and every path through the model can be driven with real worker classes.
 *
 * <p>What it is not: it is not the engine, and it has not been compared with one. It understands only start events,
 * service tasks with a boundary error event, exclusive gateways with conditions of the form {@code = name = literal},
 * and end events. Anything else makes it throw instead of guessing. Timing, retries, job timeouts, several jobs at once
 * and message correlation are not simulated. The real engine is exercised by the process tests in
 * {@code src/integration-test}, which need Docker.
 */
final class ModelWalker {

    static final String BPMN = "http://www.omg.org/spec/BPMN/20100524/MODEL";
    static final String ZEEBE = "http://camunda.org/schema/zeebe/1.0";

    private static final int MAX_STEPS = 200;
    private static final Pattern CONDITION =
            Pattern.compile("=\\s*([A-Za-z_][A-Za-z0-9_]*)\\s*=\\s*(true|false|\"[^\"]*\"|-?\\d+(?:\\.\\d+)?)");

    /** Does the work of one job type. It may throw what the starter's worker methods throw. */
    @FunctionalInterface
    interface Worker {
        Map<String, Object> handle(Map<String, Object> variables);
    }

    /** How a walk ended. */
    sealed interface Outcome permits Ended, Failed {
        Map<String, Object> variables();

        /** Ids of the elements entered, in order. */
        List<String> path();
    }

    /** The instance reached an end event. */
    record Ended(String endEventId, Map<String, Object> variables, List<String> path) implements Outcome {
    }

    /** A job failed or an expression could not be evaluated. The instance would wait at {@code elementId}. */
    record Failed(String elementId, RuntimeException error, Map<String, Object> variables, List<String> path)
            implements Outcome {
    }

    private final Map<String, Element> nodes = new LinkedHashMap<>();
    private final Map<String, List<Element>> outgoing = new HashMap<>();
    private final Map<String, List<Element>> boundaryEvents = new HashMap<>();
    private final Map<String, String> errorCodes = new HashMap<>();
    private final Map<String, Worker> workers = new HashMap<>();
    private final String processId;
    private String startEventId;

    private ModelWalker(Document model) {
        Element process = children(model.getDocumentElement(), "process").stream().findFirst()
                .orElseThrow(() -> new IllegalArgumentException("the model has no process"));
        processId = process.getAttribute("id");
        for (Element error : children(model.getDocumentElement(), "error")) {
            errorCodes.put(error.getAttribute("id"), error.getAttribute("errorCode"));
        }
        for (Element element : childElements(process)) {
            switch (element.getLocalName()) {
                case "sequenceFlow" ->
                        outgoing.computeIfAbsent(element.getAttribute("sourceRef"), key -> new ArrayList<>()).add(element);
                case "startEvent", "endEvent", "serviceTask", "exclusiveGateway" ->
                        nodes.put(element.getAttribute("id"), element);
                case "boundaryEvent" -> {
                    nodes.put(element.getAttribute("id"), element);
                    boundaryEvents.computeIfAbsent(element.getAttribute("attachedToRef"), key -> new ArrayList<>())
                            .add(element);
                }
                case "extensionElements", "documentation" -> {
                    // Nothing to walk.
                }
                default -> throw new UnsupportedOperationException(
                        "the walker does not know <" + element.getLocalName() + "> (" + element.getAttribute("id") + ")");
            }
        }
        List<String> starts = nodes.values().stream()
                .filter(node -> node.getLocalName().equals("startEvent")).map(node -> node.getAttribute("id")).toList();
        if (starts.size() != 1) {
            throw new IllegalArgumentException("the walker needs exactly one start event, found " + starts.size());
        }
        startEventId = starts.get(0);
    }

    static ModelWalker fromClasspath(String resource) {
        try (InputStream in = ModelWalker.class.getClassLoader().getResourceAsStream(resource)) {
            if (in == null) {
                throw new IllegalArgumentException("no classpath resource " + resource);
            }
            return new ModelWalker(parse(new InputSource(in)));
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }

    static ModelWalker fromXml(String xml) {
        return new ModelWalker(parse(new InputSource(new StringReader(xml))));
    }

    /** Registers the worker for a job type, replacing an earlier one. */
    ModelWalker worker(String jobType, Worker worker) {
        workers.put(jobType, worker);
        return this;
    }

    String processId() {
        return processId;
    }

    /** The job types of all service tasks, in the order of the file. */
    List<String> jobTypes() {
        return nodes.values().stream().filter(node -> node.getLocalName().equals("serviceTask"))
                .map(ModelWalker::jobType).toList();
    }

    /** The error codes the boundary events catch. */
    List<String> caughtErrorCodes() {
        return boundaryEvents.values().stream().flatMap(List::stream).map(this::errorCodeOf).toList();
    }

    List<String> endEventIds() {
        return nodes.values().stream().filter(node -> node.getLocalName().equals("endEvent"))
                .map(node -> node.getAttribute("id")).toList();
    }

    /** Runs one process instance with the given start variables. */
    Outcome run(Map<String, Object> startVariables) {
        Map<String, Object> variables = new LinkedHashMap<>(startVariables);
        List<String> path = new ArrayList<>();
        String current = startEventId;
        for (int step = 0; step < MAX_STEPS; step++) {
            Element node = nodes.get(current);
            path.add(current);
            switch (node.getLocalName()) {
                case "endEvent" -> {
                    return new Ended(current, variables, path);
                }
                case "startEvent" -> current = onlyFlowOf(current);
                case "exclusiveGateway" -> {
                    try {
                        current = chooseFlow(node, variables);
                    } catch (Incident incident) {
                        return new Failed(current, incident, variables, path);
                    }
                }
                case "serviceTask" -> {
                    Worker worker = workers.get(jobType(node));
                    if (worker == null) {
                        throw new IllegalStateException(
                                "no worker registered for job type '" + jobType(node) + "' (task " + current + ")");
                    }
                    Map<String, Object> result;
                    try {
                        result = worker.handle(Collections.unmodifiableMap(new LinkedHashMap<>(variables)));
                    } catch (BpmnError error) {
                        try {
                            current = catchBpmnError(node, error, variables, path);
                        } catch (Incident incident) {
                            return new Failed(current, incident, variables, path);
                        }
                        continue;
                    } catch (RuntimeException failure) {
                        // In the engine: a failed job, with a retry left or an incident. The walker stops here.
                        return new Failed(current, failure, variables, path);
                    }
                    if (result != null) {
                        variables.putAll(result);
                    }
                    current = onlyFlowOf(current);
                }
                default -> throw new IllegalStateException("cannot enter " + node.getLocalName());
            }
        }
        throw new IllegalStateException("more than " + MAX_STEPS + " steps, is the model looping?");
    }

    private String catchBpmnError(Element task, BpmnError error, Map<String, Object> variables, List<String> path) {
        String taskId = task.getAttribute("id");
        for (Element boundary : boundaryEvents.getOrDefault(taskId, List.of())) {
            String code = errorCodeOf(boundary);
            if (code == null || code.equals(error.getErrorCode())) {
                // getVariables() is typed Object in the client; the workers of this project always send a map.
                Object thrown = error.getVariables();
                if (thrown instanceof Map<?, ?> map) {
                    map.forEach((key, value) -> variables.put(String.valueOf(key), value));
                } else if (thrown != null) {
                    throw new UnsupportedOperationException(
                            "a BPMN error whose variables are not a map: " + thrown.getClass().getName());
                }
                applyOutputMappings(boundary, variables);
                path.add(boundary.getAttribute("id"));
                return onlyFlowOf(boundary.getAttribute("id"));
            }
        }
        // The engine raises an incident when no boundary event catches the error.
        throw new Incident("BPMN error " + error.getErrorCode() + " thrown at " + taskId
                + " is caught by no boundary event", error);
    }

    /** What the engine would raise an incident for, found by the walker itself and not by a worker. */
    static final class Incident extends RuntimeException {
        private static final long serialVersionUID = 1L;

        Incident(String message) {
            super(message);
        }

        Incident(String message, Throwable cause) {
            super(message, cause);
        }
    }

    private String chooseFlow(Element gateway, Map<String, Object> variables) {
        String defaultFlow = gateway.getAttribute("default");
        for (Element flow : outgoing.getOrDefault(gateway.getAttribute("id"), List.of())) {
            if (flow.getAttribute("id").equals(defaultFlow)) {
                continue;
            }
            List<Element> conditions = children(flow, "conditionExpression");
            if (conditions.isEmpty()) {
                throw new IllegalStateException("flow " + flow.getAttribute("id") + " has neither a condition nor is the default");
            }
            if (holds(conditions.get(0).getTextContent(), variables)) {
                return flow.getAttribute("targetRef");
            }
        }
        if (defaultFlow.isEmpty()) {
            // The engine raises an incident here.
            throw new Incident("no condition of gateway " + gateway.getAttribute("id")
                    + " holds and it has no default flow");
        }
        return outgoing.get(gateway.getAttribute("id")).stream()
                .filter(flow -> flow.getAttribute("id").equals(defaultFlow)).findFirst()
                .orElseThrow(() -> new IllegalStateException("default flow " + defaultFlow + " does not leave the gateway"))
                .getAttribute("targetRef");
    }

    private static boolean holds(String expression, Map<String, Object> variables) {
        Matcher matcher = CONDITION.matcher(expression.strip());
        if (!matcher.matches()) {
            throw new UnsupportedOperationException("the walker reads only '= name = literal', not: " + expression.strip());
        }
        String name = matcher.group(1);
        String literal = matcher.group(2);
        if (!variables.containsKey(name)) {
            // The engine cannot evaluate the expression and raises an incident, it does not take the default flow.
            throw new Incident("variable '" + name + "' is not set");
        }
        Object actual = variables.get(name);
        if (literal.startsWith("\"")) {
            return literal.substring(1, literal.length() - 1).equals(actual);
        }
        if (literal.equals("true") || literal.equals("false")) {
            return Boolean.valueOf(literal).equals(actual);
        }
        return actual instanceof Number number && new BigDecimal(number.toString()).compareTo(new BigDecimal(literal)) == 0;
    }

    private static void applyOutputMappings(Element boundary, Map<String, Object> variables) {
        for (Element extension : children(boundary, "extensionElements")) {
            for (Element mapping : childrenIn(extension, ZEEBE, "ioMapping")) {
                for (Element output : childrenIn(mapping, ZEEBE, "output")) {
                    String source = output.getAttribute("source").strip();
                    if (!source.matches("=\\s*[A-Za-z_][A-Za-z0-9_]*")) {
                        throw new UnsupportedOperationException("the walker reads only '= name' mappings, not: " + source);
                    }
                    variables.put(output.getAttribute("target"), variables.get(source.substring(1).strip()));
                }
            }
        }
    }

    private String onlyFlowOf(String nodeId) {
        List<Element> flows = outgoing.getOrDefault(nodeId, List.of());
        if (flows.size() != 1) {
            throw new IllegalStateException(nodeId + " has " + flows.size() + " outgoing flows, the walker needs exactly one");
        }
        return flows.get(0).getAttribute("targetRef");
    }

    private static String jobType(Element serviceTask) {
        for (Element extension : children(serviceTask, "extensionElements")) {
            for (Element definition : childrenIn(extension, ZEEBE, "taskDefinition")) {
                return definition.getAttribute("type");
            }
        }
        throw new IllegalStateException("service task " + serviceTask.getAttribute("id") + " has no zeebe:taskDefinition");
    }

    /** The error code a boundary event catches, or null when it catches every error. */
    private String errorCodeOf(Element boundary) {
        for (Element definition : children(boundary, "errorEventDefinition")) {
            String ref = definition.getAttribute("errorRef");
            return ref.isEmpty() ? null : errorCodes.get(ref);
        }
        throw new UnsupportedOperationException("the walker handles only error boundary events (" + boundary.getAttribute("id") + ")");
    }

    private static Document parse(InputSource source) {
        try {
            DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
            factory.setNamespaceAware(true);
            factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
            factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
            DocumentBuilder builder = factory.newDocumentBuilder();
            return builder.parse(source);
        } catch (Exception e) {
            throw new IllegalArgumentException("cannot read the model: " + e.getMessage(), e);
        }
    }

    private static List<Element> children(Element parent, String localName) {
        return childrenIn(parent, BPMN, localName);
    }

    private static List<Element> childrenIn(Element parent, String namespace, String localName) {
        List<Element> found = new ArrayList<>();
        for (Element child : childElements(parent)) {
            if (namespace.equals(child.getNamespaceURI()) && localName.equals(child.getLocalName())) {
                found.add(child);
            }
        }
        return found;
    }

    private static List<Element> childElements(Element parent) {
        List<Element> elements = new ArrayList<>();
        NodeList all = parent.getChildNodes();
        for (int i = 0; i < all.getLength(); i++) {
            if (all.item(i).getNodeType() == Node.ELEMENT_NODE) {
                elements.add((Element) all.item(i));
            }
        }
        return elements;
    }
}
