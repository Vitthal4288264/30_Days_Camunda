from pathlib import Path

import pytest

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
    """A handler is wired by an association from a compensation boundary event, so it needs no sequence flow.
    Day 26 made the validator stricter: a handler nobody points at is reported (see tests/test_day26_*)."""
    handler = (
        '<bpmn:boundaryEvent id="comp" attachedToRef="t"><bpmn:compensateEventDefinition/></bpmn:boundaryEvent>'
        '<bpmn:serviceTask id="undo" isForCompensation="true"/>'
        '<bpmn:association id="assoc" associationDirection="One" sourceRef="comp" targetRef="undo"/>'
    )
    source = VALID.replace("</bpmn:process>", handler + "</bpmn:process>")
    assert validate_bpmn(source) == []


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
    # the signal event must reference a named signal (checked since day 5), so the fixture defines one
    source = model(EVENT_GATEWAY.format(second='<bpmn:signalEventDefinition signalRef="go"/>'))
    assert validate_bpmn(source.replace("<bpmn:process", '<bpmn:signal id="go" name="go"/><bpmn:process')) == []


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


# ---- boundary events, timers, error / signal / escalation references (day 5) -------------------------

ZEEBE = 'xmlns:zeebe="http://camunda.org/schema/zeebe/1.0"'


def boundary_model(*boundaries: str, defs: str = "", host: str = '<bpmn:serviceTask id="t"/>') -> str:
    """start -> host -> end, plus one end event 'x<i>' per boundary event 'b<i>' (ids are in the snippets)."""
    ends = "".join(f'<bpmn:endEvent id="x{i}"/><bpmn:sequenceFlow id="fx{i}" sourceRef="b{i}" targetRef="x{i}"/>'
                   for i in range(len(boundaries)))
    return (
        f'<bpmn:definitions {NS} {ZEEBE}>{defs}<bpmn:process id="p" isExecutable="true">'
        f'<bpmn:startEvent id="s"/>{host}<bpmn:endEvent id="e"/>'
        '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="t"/><bpmn:sequenceFlow id="f2" sourceRef="t" targetRef="e"/>'
        + "".join(boundaries) + ends + "</bpmn:process></bpmn:definitions>"
    )


def timer(i: int, body: str, extra: str = "") -> str:
    return (f'<bpmn:boundaryEvent id="b{i}" attachedToRef="t"{extra}>'
            f"<bpmn:timerEventDefinition>{body}</bpmn:timerEventDefinition></bpmn:boundaryEvent>")


def test_interrupting_duration_and_non_interrupting_cycle_pass():
    both = boundary_model(
        timer(0, "<bpmn:timeDuration>PT30M</bpmn:timeDuration>"),
        timer(1, "<bpmn:timeCycle>R2/PT10M</bpmn:timeCycle>", ' cancelActivity="false"'),
    )
    assert validate_bpmn(both) == []


def test_interrupting_boundary_timer_cannot_be_a_cycle():
    problems = validate_bpmn(boundary_model(timer(0, "<bpmn:timeCycle>R2/PT10M</bpmn:timeCycle>")))
    assert any("'b0'" in p and "cannot use a timeCycle" in p for p in problems)


def test_timer_needs_exactly_one_definition_with_a_value():
    none = validate_bpmn(boundary_model(timer(0, "")))
    two = validate_bpmn(boundary_model(timer(0, "<bpmn:timeDuration>PT1M</bpmn:timeDuration><bpmn:timeDate>2030-01-01T00:00:00Z</bpmn:timeDate>")))
    empty = validate_bpmn(boundary_model(timer(0, "<bpmn:timeDuration> </bpmn:timeDuration>")))
    assert any("exactly one of" in p for p in none + two)
    assert any("empty timeDuration" in p for p in empty)


def test_static_durations_must_be_iso_8601_but_expressions_are_left_alone():
    good = ["PT15S", "PT1H30M", "P14D", "P14DT1H30M", "P2W", "P3Y6M4DT12H30M5S"]
    for text in good:
        assert validate_bpmn(boundary_model(timer(0, f"<bpmn:timeDuration>{text}</bpmn:timeDuration>"))) == [], text
    for text in ["30m", "PT", "P", "1H", "PT1H30", "PTM5"]:
        problems = validate_bpmn(boundary_model(timer(0, f"<bpmn:timeDuration>{text}</bpmn:timeDuration>")))
        assert any("not an ISO 8601 duration" in p for p in problems), text
    expression = timer(0, "<bpmn:timeDuration>= remainingTime</bpmn:timeDuration>")
    assert validate_bpmn(boundary_model(expression)) == []


def test_boundary_event_must_attach_to_an_activity():
    to_gateway = boundary_model(timer(0, "<bpmn:timeDuration>PT1M</bpmn:timeDuration>").replace('"t"', '"g"'),
                                host='<bpmn:serviceTask id="t"/><bpmn:exclusiveGateway id="g"/>')
    assert any("not attached to an activity ('g')" in p for p in validate_bpmn(to_gateway))
    unknown = timer(0, "<bpmn:timeDuration>PT1M</bpmn:timeDuration>").replace('"t"', '"nope"')
    assert any("('nope')" in p for p in validate_bpmn(boundary_model(unknown)))


def test_boundary_event_must_share_the_scope_of_its_activity():
    inner = '<bpmn:subProcess id="sub"><bpmn:startEvent id="is"/><bpmn:serviceTask id="deep"/><bpmn:endEvent id="ie"/></bpmn:subProcess>'
    outside = timer(0, "<bpmn:timeDuration>PT1M</bpmn:timeDuration>").replace('"t"', '"deep"')
    problems = validate_bpmn(boundary_model(outside, host=inner.replace('id="sub"', 'id="t"')))
    assert any("different scope than its activity 'deep'" in p for p in problems)


def test_boundary_event_needs_exactly_one_event_definition():
    bare = '<bpmn:boundaryEvent id="b0" attachedToRef="t"/>'
    assert any("exactly one event definition" in p for p in validate_bpmn(boundary_model(bare)))
    double = ('<bpmn:boundaryEvent id="b0" attachedToRef="t"><bpmn:timerEventDefinition><bpmn:timeDuration>PT1M</bpmn:timeDuration>'
              "</bpmn:timerEventDefinition><bpmn:signalEventDefinition/></bpmn:boundaryEvent>")
    assert any("exactly one event definition" in p for p in validate_bpmn(boundary_model(double)))


def err(i: int, ref: str = "", extra: str = "") -> str:
    ref_attr = f' errorRef="{ref}"' if ref else ""
    return (f'<bpmn:boundaryEvent id="b{i}" attachedToRef="t"{extra}>'
            f"<bpmn:errorEventDefinition{ref_attr}/></bpmn:boundaryEvent>")


ERRORS = '<bpmn:error id="e1" errorCode="PAYMENT_REJECTED"/><bpmn:error id="e2" errorCode="OTHER"/><bpmn:error id="e3" errorCode="PAYMENT_REJECTED"/>'


def test_error_boundary_event_with_an_error_code_passes_and_catch_all_is_allowed():
    assert validate_bpmn(boundary_model(err(0, "e1"), defs=ERRORS)) == []
    assert validate_bpmn(boundary_model(err(0, "e1"), err(1), defs=ERRORS)) == []  # a code plus a catch-all


def test_error_boundary_event_must_be_interrupting():
    problems = validate_bpmn(boundary_model(err(0, "e1", ' cancelActivity="false"'), defs=ERRORS))
    assert any("'b0'" in p and "must be interrupting" in p for p in problems)


def test_error_reference_must_exist_and_have_an_error_code():
    assert any("unknown error 'ghost'" in p for p in validate_bpmn(boundary_model(err(0, "ghost"), defs=ERRORS)))
    no_code = '<bpmn:error id="e1" name="Rejected"/>'
    assert any("has no errorCode" in p for p in validate_bpmn(boundary_model(err(0, "e1"), defs=no_code)))


def test_a_scope_cannot_catch_the_same_error_code_twice_or_have_two_catch_alls():
    same_code = validate_bpmn(boundary_model(err(0, "e1"), err(1, "e3"), defs=ERRORS))
    assert any("two error catch events for error code 'PAYMENT_REJECTED'" in p for p in same_code)
    two_catch_alls = validate_bpmn(boundary_model(err(0), err(1), defs=ERRORS))
    assert any("error catch-all" in p for p in two_catch_alls)
    assert validate_bpmn(boundary_model(err(0, "e1"), err(1, "e2"), defs=ERRORS)) == []


def test_error_end_event_must_reference_an_error():
    body = ('<bpmn:startEvent id="s"/><bpmn:endEvent id="e"><bpmn:errorEventDefinition/></bpmn:endEvent>'
            '<bpmn:sequenceFlow id="f" sourceRef="s" targetRef="e"/>')
    assert any("without errorRef" in p for p in validate_bpmn(model(body)))


def sig(i: int, ref: str, extra: str = "") -> str:
    return (f'<bpmn:boundaryEvent id="b{i}" attachedToRef="t"{extra}>'
            f'<bpmn:signalEventDefinition signalRef="{ref}"/></bpmn:boundaryEvent>')


def test_signal_boundary_events_need_named_signals_with_distinct_names_per_activity():
    signals = '<bpmn:signal id="s1" name="stop"/><bpmn:signal id="s2" name="stop"/><bpmn:signal id="s3" name="pause"/><bpmn:signal id="s4"/>'
    assert validate_bpmn(boundary_model(sig(0, "s1"), sig(1, "s3", ' cancelActivity="false"'), defs=signals)) == []
    assert any("two signal boundary events named 'stop'" in p for p in validate_bpmn(boundary_model(sig(0, "s1"), sig(1, "s2"), defs=signals)))
    assert any("has no name" in p for p in validate_bpmn(boundary_model(sig(0, "s4"), defs=signals)))
    assert any("unknown signal" in p for p in validate_bpmn(boundary_model(sig(0, "zzz"), defs=signals)))


def test_message_boundary_events_on_one_activity_need_distinct_names():
    def msg(i, ref):
        return f'<bpmn:boundaryEvent id="b{i}" attachedToRef="t"><bpmn:messageEventDefinition messageRef="{ref}"/></bpmn:boundaryEvent>'
    key = '<bpmn:extensionElements><zeebe:subscription correlationKey="= orderId"/></bpmn:extensionElements>'
    defs = "".join(f'<bpmn:message id="m{n}" name="{name}">{key}</bpmn:message>' for n, name in ((1, "a"), (2, "a"), (3, "b")))
    assert validate_bpmn(boundary_model(msg(0, "m1"), msg(1, "m3"), defs=defs)) == []
    assert any("two message boundary events named 'a'" in p for p in validate_bpmn(boundary_model(msg(0, "m1"), msg(1, "m2"), defs=defs)))


def test_escalation_catch_events_follow_the_same_code_rules():
    def esc(i, ref):
        ref_attr = f' escalationRef="{ref}"' if ref else ""
        return f'<bpmn:boundaryEvent id="b{i}" attachedToRef="t" cancelActivity="false"><bpmn:escalationEventDefinition{ref_attr}/></bpmn:boundaryEvent>'
    defs = '<bpmn:escalation id="a" escalationCode="LATE"/><bpmn:escalation id="b" escalationCode="LATE"/><bpmn:escalation id="c" name="x"/>'
    assert validate_bpmn(boundary_model(esc(0, "a"), esc(1, ""), defs=defs)) == []
    assert any("two escalation catch events for escalation code 'LATE'" in p for p in validate_bpmn(boundary_model(esc(0, "a"), esc(1, "b"), defs=defs)))
    assert any("has no escalationCode" in p for p in validate_bpmn(boundary_model(esc(0, "c"), defs=defs)))


def test_receive_task_needs_a_message_reference():
    host = '<bpmn:receiveTask id="t"{ref}/>'
    key = '<bpmn:extensionElements><zeebe:subscription correlationKey="= orderId"/></bpmn:extensionElements>'
    defs = f'<bpmn:message id="m" name="paid">{key}</bpmn:message>'
    assert validate_bpmn(boundary_model(defs=defs, host=host.format(ref=' messageRef="m"'))) == []
    assert any("receiveTask 't' has no messageRef" in p for p in validate_bpmn(boundary_model(defs=defs, host=host.format(ref=""))))
    assert any("unknown message 'ghost'" in p for p in validate_bpmn(boundary_model(defs=defs, host=host.format(ref=' messageRef="ghost"'))))


# ---- conditions, variable mappings and script tasks (day 6) -------------------------------------

ZEEBE = 'xmlns:zeebe="http://camunda.org/schema/zeebe/1.0"'


def zmodel(body: str) -> str:
    return model(body).replace(NS, f"{NS} {ZEEBE}", 1)


def task_with(extension: str, kind: str = "serviceTask") -> str:
    return zmodel(
        f'<bpmn:startEvent id="s"/><bpmn:{kind} id="t"><bpmn:extensionElements>{extension}</bpmn:extensionElements></bpmn:{kind}>'
        '<bpmn:endEvent id="e"/><bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="t"/>'
        '<bpmn:sequenceFlow id="f2" sourceRef="t" targetRef="e"/>'
    )


def test_a_condition_without_an_equals_sign_is_not_an_expression():
    bad = GATEWAY.format(default='default="f2"').replace("=x<", "x<")
    assert any("'f1'" in p and "does not start with '='" in p for p in validate_bpmn(model(bad)))


def test_mappings_with_legal_targets_pass_and_a_missing_source_is_allowed():
    ok = task_with(
        '<zeebe:taskDefinition type="x"/><zeebe:ioMapping><zeebe:input source="=a.b" target="sender.name"/>'
        '<zeebe:input target="empty"/><zeebe:output source="=r" target="result_1"/></zeebe:ioMapping>'
    )
    assert validate_bpmn(ok) == []


@pytest.mark.parametrize("target, fragment", [
    ("", "has no target"), ("1stChoice", "illegal variable name '1stChoice'"),
    ("order number", "illegal variable name 'order number'"), ("tracking-id", "illegal variable name 'tracking-id'"),
    ("null", "illegal variable name 'null'"), ("if", "illegal variable name 'if'"),
    ("a..b", "empty segment"),
])
def test_illegal_mapping_targets_are_reported(target, fragment):
    bad = task_with(f'<zeebe:ioMapping><zeebe:input source="=a" target="{target}"/></zeebe:ioMapping>')
    assert any(fragment in p and "'t'" in p for p in validate_bpmn(bad)), validate_bpmn(bad)


def test_output_mappings_are_checked_like_input_mappings():
    bad = task_with('<zeebe:ioMapping><zeebe:output source="=a" target="x y"/></zeebe:ioMapping>')
    assert any("output mapping" in p and "'x y'" in p for p in validate_bpmn(bad))


def test_script_task_needs_an_expression_and_a_result_variable_or_a_job_type():
    ok = task_with('<zeebe:script expression="=a + b" resultVariable="sum"/>', "scriptTask")
    assert validate_bpmn(ok) == []
    assert validate_bpmn(task_with('<zeebe:taskDefinition type="script"/>', "scriptTask")) == []
    problems = validate_bpmn(task_with("", "scriptTask"))
    assert any("neither a zeebe:script nor a zeebe:taskDefinition" in p for p in problems)
    problems = validate_bpmn(task_with('<zeebe:script resultVariable="sum"/>', "scriptTask"))
    assert any("without an expression" in p for p in problems)
    problems = validate_bpmn(task_with('<zeebe:script expression="=a + b"/>', "scriptTask"))
    assert any("without a resultVariable" in p for p in problems)


# ---- Day 25: business rule tasks -----------------------------------------------------------------


def rule_task(extension: str) -> str:
    return task_with(extension, "businessRuleTask")


CALLED = '<zeebe:calledDecision decisionId="creditOffer" resultVariable="offer" bindingType="deployment"/>'


def test_a_business_rule_task_with_a_called_decision_passes():
    assert validate_bpmn(rule_task(CALLED)) == []
    assert validate_bpmn(rule_task('<zeebe:calledDecision decisionId="d" resultVariable="r"/>')) == []  # binding is optional
    assert validate_bpmn(rule_task('<zeebe:calledDecision decisionId="d" resultVariable="r" bindingType="versionTag" versionTag="v1"/>')) == []


def test_a_business_rule_task_can_use_a_job_worker_instead():
    assert validate_bpmn(rule_task('<zeebe:taskDefinition type="decide"/>')) == []
    assert any("without a type" in p for p in validate_bpmn(rule_task('<zeebe:taskDefinition type=" "/>')))


@pytest.mark.parametrize("extension, fragment", [
    ("", "neither a zeebe:calledDecision nor a zeebe:taskDefinition"),
    ('<zeebe:calledDecision resultVariable="r"/>', "without a decisionId"),
    ('<zeebe:calledDecision decisionId="d"/>', "without a resultVariable"),
    ('<zeebe:calledDecision decisionId="d" resultVariable="1st"/>', "not a plain variable name"),
    ('<zeebe:calledDecision decisionId="d" resultVariable="a b"/>', "not a plain variable name"),
    ('<zeebe:calledDecision decisionId="d" resultVariable="r" bindingType="newest"/>', "unknown bindingType 'newest'"),
    ('<zeebe:calledDecision decisionId="d" resultVariable="r" bindingType="versionTag"/>', "without a versionTag"),
    ('<zeebe:calledDecision decisionId="d" resultVariable="r"/><zeebe:taskDefinition type="x"/>', "both a zeebe:calledDecision and a zeebe:taskDefinition"),
])
def test_business_rule_task_problems_are_reported(extension, fragment):
    problems = validate_bpmn(rule_task(extension))
    assert any(fragment in p for p in problems), problems
