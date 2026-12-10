package io.github.vitthal4288264.camunda30.model;

import io.camunda.client.exception.CamundaError;
import io.github.vitthal4288264.camunda30.model.ModelWalker.Ended;
import io.github.vitthal4288264.camunda30.model.ModelWalker.Failed;
import org.junit.jupiter.api.Test;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The walker itself, on a tiny model written inline. The order model is walked in OrderFulfillmentFlowTest. */
class ModelWalkerTest {

    /** start, one service task with an error boundary event, a gateway on {@code = ok = true}, three end events. */
    private static final String MODEL = """
            <?xml version="1.0" encoding="UTF-8"?>
            <bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
                              xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
                              xmlns:zeebe="http://camunda.org/schema/zeebe/1.0">
              <bpmn:error id="Error_Broken" errorCode="BROKEN" />
              <bpmn:process id="tiny" isExecutable="true">
                <bpmn:startEvent id="Start"><bpmn:outgoing>F1</bpmn:outgoing></bpmn:startEvent>
                <bpmn:serviceTask id="Task">
                  <bpmn:extensionElements><zeebe:taskDefinition type="check" retries="3" /></bpmn:extensionElements>
                </bpmn:serviceTask>
                <bpmn:boundaryEvent id="Boundary" attachedToRef="Task">
                  <bpmn:extensionElements>
                    <zeebe:ioMapping><zeebe:output source="= why" target="brokenBecause" /></zeebe:ioMapping>
                  </bpmn:extensionElements>
                  <bpmn:errorEventDefinition errorRef="Error_Broken" />
                </bpmn:boundaryEvent>
                <bpmn:exclusiveGateway id="Gateway" default="F3"></bpmn:exclusiveGateway>
                <bpmn:endEvent id="EndYes" />
                <bpmn:endEvent id="EndNo" />
                <bpmn:endEvent id="EndBroken" />
                <bpmn:sequenceFlow id="F1" sourceRef="Start" targetRef="Task" />
                <bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="Gateway" />
                <bpmn:sequenceFlow id="F3" sourceRef="Gateway" targetRef="EndNo" />
                <bpmn:sequenceFlow id="F4" sourceRef="Gateway" targetRef="EndYes">
                  <bpmn:conditionExpression xsi:type="bpmn:tFormalExpression">= ok = true</bpmn:conditionExpression>
                </bpmn:sequenceFlow>
                <bpmn:sequenceFlow id="F5" sourceRef="Boundary" targetRef="EndBroken" />
              </bpmn:process>
            </bpmn:definitions>
            """;

    private static ModelWalker walker(ModelWalker.Worker check) {
        return ModelWalker.fromXml(MODEL).worker("check", check);
    }

    @Test
    void takesTheFlowWhoseConditionHoldsAndMergesTheWorkersVariables() {
        ModelWalker walker = walker(variables -> Map.of("ok", true, "seen", variables.get("input")));

        Ended ended = assertInstanceOf(Ended.class, walker.run(Map.of("input", 7)));

        assertEquals("EndYes", ended.endEventId());
        assertEquals(List.of("Start", "Task", "Gateway", "EndYes"), ended.path());
        assertEquals(Map.of("input", 7, "ok", true, "seen", 7), ended.variables());
    }

    @Test
    void takesTheDefaultFlowWhenNoConditionHolds() {
        Ended ended = assertInstanceOf(Ended.class, walker(variables -> Map.of("ok", false)).run(Map.of()));

        assertEquals("EndNo", ended.endEventId());
    }

    @Test
    void aWorkerMayReturnNothing() {
        ModelWalker walker = walker(variables -> null);

        Failed failed = assertInstanceOf(Failed.class, walker.run(Map.of()));

        assertEquals("Gateway", failed.elementId(), "ok was never set, so the condition cannot be evaluated");
    }

    @Test
    void aConditionOnAVariableThatIsNotSetFailsInsteadOfTakingTheDefaultFlow() {
        Failed failed = assertInstanceOf(Failed.class, walker(variables -> Map.of()).run(Map.of()));

        assertEquals("Gateway", failed.elementId());
        assertTrue(failed.error().getMessage().contains("'ok' is not set"), failed.error().getMessage());
        assertEquals(List.of("Start", "Task", "Gateway"), failed.path());
    }

    @Test
    void aBpmnErrorGoesToTheBoundaryEventAndItsOutputMappingRuns() {
        ModelWalker walker = walker(variables -> {
            throw CamundaError.bpmnError("BROKEN", "it broke", Map.of("why", "no reason"), null);
        });

        Ended ended = assertInstanceOf(Ended.class, walker.run(Map.of()));

        assertEquals("EndBroken", ended.endEventId());
        assertEquals(List.of("Start", "Task", "Boundary", "EndBroken"), ended.path());
        assertEquals("no reason", ended.variables().get("brokenBecause"));
    }

    @Test
    void aBpmnErrorWithoutVariablesStillReachesTheBoundaryEvent() {
        ModelWalker walker = walker(variables -> {
            throw CamundaError.bpmnError("BROKEN", "it broke", null, null);
        });

        Ended ended = assertInstanceOf(Ended.class, walker.run(Map.of()));

        assertEquals("EndBroken", ended.endEventId());
        assertNull(ended.variables().get("brokenBecause"));
    }

    @Test
    void aBpmnErrorWithAnotherCodeIsAnIncidentAtTheTask() {
        ModelWalker walker = walker(variables -> {
            throw CamundaError.bpmnError("SOMETHING_ELSE", "no boundary event for this one", null, null);
        });

        Failed failed = assertInstanceOf(Failed.class, walker.run(Map.of()));

        assertEquals("Task", failed.elementId());
        assertTrue(failed.error().getMessage().contains("SOMETHING_ELSE"));
    }

    @Test
    void anExceptionFromTheWorkerStopsTheWalkAtTheTaskAndKeepsTheException() {
        IllegalArgumentException thrown = new IllegalArgumentException("bad input");

        Failed failed = assertInstanceOf(Failed.class, walker(variables -> {
            throw thrown;
        }).run(Map.of("keep", "me")));

        assertEquals("Task", failed.elementId());
        assertSame(thrown, failed.error());
        assertEquals(Map.of("keep", "me"), failed.variables());
    }

    @Test
    void theWorkerGetsACopyThatItCannotChange() {
        Map<String, Object> start = new HashMap<>(Map.of("a", 1));
        Failed failed = assertInstanceOf(Failed.class, walker(variables -> {
            variables.put("b", 2);
            return Map.of();
        }).run(start));

        assertInstanceOf(UnsupportedOperationException.class, failed.error());
        assertEquals(Map.of("a", 1), start);
    }

    @Test
    void aTaskWithoutAWorkerIsAMistakeOfTheTestNotAFailedInstance() {
        ModelWalker walker = ModelWalker.fromXml(MODEL);

        IllegalStateException error = assertThrows(IllegalStateException.class, () -> walker.run(Map.of()));

        assertTrue(error.getMessage().contains("'check'"), error.getMessage());
    }

    @Test
    void refusesToGuessAtWhatItDoesNotUnderstand() {
        String richerCondition = MODEL.replace("= ok = true", "= amount > 5");
        ModelWalker guessing = ModelWalker.fromXml(richerCondition).worker("check", variables -> Map.of("amount", 9));
        assertThrows(UnsupportedOperationException.class, () -> guessing.run(Map.of()));

        String parallel = MODEL.replace("<bpmn:endEvent id=\"EndYes\" />", "<bpmn:parallelGateway id=\"EndYes\" />");
        assertThrows(UnsupportedOperationException.class, () -> ModelWalker.fromXml(parallel));
    }

    @Test
    void describesTheModelItWalks() {
        ModelWalker walker = walker(variables -> Map.of());

        assertEquals("tiny", walker.processId());
        assertEquals(List.of("check"), walker.jobTypes());
        assertEquals(List.of("BROKEN"), walker.caughtErrorCodes());
        assertEquals(List.of("EndYes", "EndNo", "EndBroken"), walker.endEventIds());
    }
}
