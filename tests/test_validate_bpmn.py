from pathlib import Path

from validate_bpmn import default_files, validate_bpmn

NS = 'xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"'


def model(body: str) -> str:
    return f'<bpmn:definitions {NS}><bpmn:process id="p" isExecutable="true">{body}</bpmn:process></bpmn:definitions>'


VALID = model(
    '<bpmn:startEvent id="s"/><bpmn:serviceTask id="t"/><bpmn:endEvent id="e"/>'
    '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="t"/>'
    '<bpmn:sequenceFlow id="f2" sourceRef="t" targetRef="e"/>'
)


def test_valid_model_passes():
    assert validate_bpmn(VALID) == []


def test_not_well_formed_xml():
    assert "not well-formed" in validate_bpmn("<bpmn:definitions")[0]


def test_wrong_root_element():
    assert validate_bpmn("<definitions/>") == ["root element is not a BPMN 2.0 <definitions>"]


def test_missing_end_event_and_dangling_flow():
    problems = validate_bpmn(model(
        '<bpmn:startEvent id="s"/><bpmn:sequenceFlow id="f" sourceRef="s" targetRef="ghost"/>'
    ))
    assert any("no endEvent" in p for p in problems)
    assert any("unknown node 'ghost'" in p for p in problems)


def test_duplicate_ids():
    assert "duplicate id 'a'" in validate_bpmn(model('<bpmn:startEvent id="a"/><bpmn:endEvent id="a"/>'))


def test_disconnected_task_is_reported():
    problems = validate_bpmn(VALID.replace("</bpmn:process>", '<bpmn:userTask id="lonely"/></bpmn:process>'))
    assert any("'lonely'" in p and "no incoming" in p for p in problems)
    assert any("'lonely'" in p and "no outgoing" in p for p in problems)


GATEWAY = (
    '<bpmn:startEvent id="s"/><bpmn:exclusiveGateway id="g" {default}/><bpmn:endEvent id="a"/><bpmn:endEvent id="b"/>'
    '<bpmn:sequenceFlow id="f0" sourceRef="s" targetRef="g"/>'
    '<bpmn:sequenceFlow id="f1" sourceRef="g" targetRef="a"><bpmn:conditionExpression>=x</bpmn:conditionExpression></bpmn:sequenceFlow>'
    '<bpmn:sequenceFlow id="f2" sourceRef="g" targetRef="b"/>'
)


def test_exclusive_gateway_needs_condition_or_default():
    problems = validate_bpmn(model(GATEWAY.format(default="")))
    assert any("'f2'" in p and "without a condition or default" in p for p in problems)
    assert validate_bpmn(model(GATEWAY.format(default='default="f2"'))) == []


def test_subprocess_is_checked_in_its_own_scope():
    inner = '<bpmn:subProcess id="sub"><bpmn:startEvent id="is"/></bpmn:subProcess>'
    body = (
        '<bpmn:startEvent id="s"/>' + inner + '<bpmn:endEvent id="e"/>'
        '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="sub"/>'
        '<bpmn:sequenceFlow id="f2" sourceRef="sub" targetRef="e"/>'
    )
    problems = validate_bpmn(model(body))
    assert any("sub" in p and "no endEvent" in p for p in problems)


def test_compensation_handler_may_have_no_flows():
    handler = '<bpmn:serviceTask id="undo" isForCompensation="true"/>'
    assert validate_bpmn(VALID.replace("</bpmn:process>", handler + "</bpmn:process>")) == []


def test_every_model_in_the_repo_is_valid():
    models = default_files()
    assert models, "no models found"
    for path in models:
        assert validate_bpmn(path.read_text(encoding="utf-8")) == [], path


def test_default_files_cover_bpmn_and_day_folders(tmp_path):
    for rel in ("bpmn/a.bpmn", "Day-2/m/b.bpmn", "Day-10/c.bpmn", "other/d.bpmn", "docs/e.bpmn"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("<x/>")
    found = {p.relative_to(tmp_path).as_posix() for p in default_files(tmp_path)}
    assert found == {"bpmn/a.bpmn", "Day-2/m/b.bpmn", "Day-10/c.bpmn"}


def test_default_flow_must_be_an_outgoing_flow_of_the_gateway():
    stranger = GATEWAY.format(default='default="f0"')  # f0 enters the gateway, it does not leave it
    problems = validate_bpmn(model(stranger))
    assert any("default 'f0'" in p and "not one of its outgoing flows" in p for p in problems)
    unknown = validate_bpmn(model(GATEWAY.format(default='default="nope"')))
    assert any("default 'nope'" in p for p in unknown)


def test_default_flow_with_a_condition_is_reported():
    both = GATEWAY.format(default='default="f1"')  # f1 carries a condition
    problems = validate_bpmn(model(both))
    assert any("default flow 'f1'" in p and "has a condition" in p for p in problems)


def test_inclusive_gateway_follows_the_same_condition_rules():
    inclusive = GATEWAY.replace("exclusiveGateway", "inclusiveGateway")
    assert any("'f2'" in p for p in validate_bpmn(model(inclusive.format(default=""))))
    assert validate_bpmn(model(inclusive.format(default='default="f2"'))) == []


EVENT_GATEWAY = (
    '<bpmn:startEvent id="s"/><bpmn:eventBasedGateway id="g"/>'
    '<bpmn:intermediateCatchEvent id="a"><bpmn:timerEventDefinition/></bpmn:intermediateCatchEvent>'
    '<bpmn:intermediateCatchEvent id="b">{second}</bpmn:intermediateCatchEvent>'
    '<bpmn:endEvent id="e"/>'
    '<bpmn:sequenceFlow id="f0" sourceRef="s" targetRef="g"/>'
    '<bpmn:sequenceFlow id="f1" sourceRef="g" targetRef="a"/>'
    '<bpmn:sequenceFlow id="f2" sourceRef="g" targetRef="b"/>'
    '<bpmn:sequenceFlow id="f3" sourceRef="a" targetRef="e"/>'
    '<bpmn:sequenceFlow id="f4" sourceRef="b" targetRef="e"/>'
)


def test_event_based_gateway_with_timer_and_signal_passes():
    assert validate_bpmn(model(EVENT_GATEWAY.format(second="<bpmn:signalEventDefinition/>"))) == []


def test_event_based_gateway_needs_event_definitions_on_its_targets():
    problems = validate_bpmn(model(EVENT_GATEWAY.format(second="")))  # a none catch event is not allowed
    assert any("flow 'f2'" in p and "timer, message or signal" in p for p in problems)


def test_event_based_gateway_must_lead_to_catch_events_not_tasks():
    body = (
        '<bpmn:startEvent id="s"/><bpmn:eventBasedGateway id="g"/><bpmn:serviceTask id="t"/>'
        '<bpmn:intermediateCatchEvent id="a"><bpmn:timerEventDefinition/></bpmn:intermediateCatchEvent>'
        '<bpmn:endEvent id="e"/>'
        '<bpmn:sequenceFlow id="f0" sourceRef="s" targetRef="g"/>'
        '<bpmn:sequenceFlow id="f1" sourceRef="g" targetRef="t"/>'
        '<bpmn:sequenceFlow id="f2" sourceRef="g" targetRef="a"/>'
        '<bpmn:sequenceFlow id="f3" sourceRef="t" targetRef="e"/>'
        '<bpmn:sequenceFlow id="f4" sourceRef="a" targetRef="e"/>'
    )
    assert any("flow 'f1'" in p for p in validate_bpmn(model(body)))


def test_event_based_gateway_needs_two_outgoing_flows():
    body = (
        '<bpmn:startEvent id="s"/><bpmn:eventBasedGateway id="g"/>'
        '<bpmn:intermediateCatchEvent id="a"><bpmn:timerEventDefinition/></bpmn:intermediateCatchEvent>'
        '<bpmn:endEvent id="e"/>'
        '<bpmn:sequenceFlow id="f0" sourceRef="s" targetRef="g"/>'
        '<bpmn:sequenceFlow id="f1" sourceRef="g" targetRef="a"/>'
        '<bpmn:sequenceFlow id="f2" sourceRef="a" targetRef="e"/>'
    )
    assert any("at least two outgoing flows" in p for p in validate_bpmn(model(body)))


MESSAGE_NS = 'xmlns:zeebe="http://camunda.org/schema/zeebe/1.0"'


def message_model(message_xml: str, ref: str = "m") -> str:
    return (
        f'<bpmn:definitions {NS} {MESSAGE_NS}>{message_xml}'
        '<bpmn:process id="p" isExecutable="true">'
        '<bpmn:startEvent id="s"/>'
        f'<bpmn:intermediateCatchEvent id="c"><bpmn:messageEventDefinition messageRef="{ref}"/></bpmn:intermediateCatchEvent>'
        '<bpmn:endEvent id="e"/>'
        '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="c"/>'
        '<bpmn:sequenceFlow id="f2" sourceRef="c" targetRef="e"/>'
        '</bpmn:process></bpmn:definitions>'
    )


def test_message_catch_event_needs_a_correlation_key():
    with_key = (
        '<bpmn:message id="m" name="paid"><bpmn:extensionElements>'
        '<zeebe:subscription correlationKey="= orderId"/></bpmn:extensionElements></bpmn:message>'
    )
    assert validate_bpmn(message_model(with_key)) == []
    problems = validate_bpmn(message_model('<bpmn:message id="m" name="paid"/>'))
    assert any("no zeebe:subscription correlationKey" in p for p in problems)


def test_message_catch_event_needs_a_known_named_message():
    assert any("unknown message 'ghost'" in p for p in validate_bpmn(message_model("", ref="ghost")))
    unnamed = (
        '<bpmn:message id="m"><bpmn:extensionElements>'
        '<zeebe:subscription correlationKey="= orderId"/></bpmn:extensionElements></bpmn:message>'
    )
    assert any("has no name" in p for p in validate_bpmn(message_model(unnamed)))
