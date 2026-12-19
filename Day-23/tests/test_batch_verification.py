"""Day 23: multi-instance models for a batch of customer verifications, the new validator rules, the input
generator, and a stand-in walk through the multi-instance body.

The walk is NOT the Camunda engine. It follows the model's own settings (inputCollection, inputElement,
outputCollection, outputElement, isSequential, completionCondition, the task's mappings), evaluates expressions with
the FEEL stand-in from day 6 (grown on day 23) and applies variable scopes the way the 8.10 multi-instance and
variables pages describe them. It checks that my models are consistent with those pages and with the day 9 / day 16
workers. It says nothing about how the engine behaves. Two things are my reading, not sentences from the pages, and are
marked below: the output collection of a body that a completion condition ended early (the page does not say what it
holds for the instances that never finished), and that the output element variable can be read in the completion
condition (the page's own example does it).

This file is copied into Day-23/tests with the MODELS and RULES lines pointing at that folder, so keep it free of other
repo-only paths. The one check against the Java source skips itself there.
"""

import importlib.util
import json
import random
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from feel_subset import Scope, apply_input_mappings, complete_job, evaluate
from generate_verification_batch import DEFECTS, build_batch, encode, main as generate
from validate_bpmn import main, validate_bpmn

MODELS = Path(__file__).resolve().parents[1]
RULES = Path(__file__).resolve().parents[1] / "customer_validation.py"
JAVA_WORKER = Path("java/src/main/java/io/github/vitthal4288264/camunda30/worker/CustomerValidationWorker.java")
PARALLEL = MODELS / "day23_batch_customer_verification.bpmn"
FAIL_FAST = MODELS / "day23_batch_verification_fail_fast.bpmn"
VALIDATION = MODELS / "day09_customer_validation.bpmn"
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "dc": "http://www.omg.org/spec/DD/20100524/DC",
    "di": "http://www.omg.org/spec/DD/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}


def _local(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _root(path: Path) -> ET.Element:
    return ET.parse(path).getroot()


def _process(path: Path) -> ET.Element:
    return _root(path).find("bpmn:process", NS)


def _task(path: Path) -> ET.Element:
    return _process(path).find("bpmn:serviceTask", NS)


def _loop(path: Path) -> ET.Element:
    return _task(path).find("bpmn:multiInstanceLoopCharacteristics", NS)


def _settings(path: Path) -> ET.Element:
    return _loop(path).find("bpmn:extensionElements/zeebe:loopCharacteristics", NS)


def _mappings(el: ET.Element, kind: str) -> list[tuple[str, str]]:
    io = el.find("bpmn:extensionElements/zeebe:ioMapping", NS)
    return [(m.get("source"), m.get("target")) for m in (io.findall(f"zeebe:{kind}", NS) if io is not None else [])]


def _load(path: Path, name: str):
    """Load a file as a module without writing a __pycache__ folder next to it."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


RULE_BOOK = _load(RULES, "day23_customer_rules")

# ---------------------------------------------------------------------------------------------------------------
# the new validator rules, each with a small broken model
# ---------------------------------------------------------------------------------------------------------------

DECLARATIONS = (
    'xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:zeebe="http://camunda.org/schema/zeebe/1.0" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
)
FLOWS = (
    '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="t"/><bpmn:sequenceFlow id="f2" sourceRef="t" targetRef="e"/>'
)
SETTINGS = 'inputCollection="= items" inputElement="item" outputCollection="results" outputElement="= result"'


def multi_instance(settings: str = SETTINGS, attributes: str = "", completion: str = "", owner: str = "serviceTask") -> str:
    """A model whose only activity is multi-instance. The settings are the attributes of zeebe:loopCharacteristics."""
    extension = f"<bpmn:extensionElements><zeebe:loopCharacteristics {settings}/></bpmn:extensionElements>" if settings is not None else ""
    loop = f"<bpmn:multiInstanceLoopCharacteristics {attributes}>{extension}{completion}</bpmn:multiInstanceLoopCharacteristics>"
    return (
        f"<bpmn:definitions {DECLARATIONS}><bpmn:process id=\"p\" isExecutable=\"true\"><bpmn:startEvent id=\"s\"/>"
        f'<bpmn:{owner} id="t">{loop}</bpmn:{owner}><bpmn:endEvent id="e"/>{FLOWS}</bpmn:process></bpmn:definitions>'
    )


def condition(text: str) -> str:
    return f'<bpmn:completionCondition xsi:type="bpmn:tFormalExpression">{text}</bpmn:completionCondition>'


@pytest.mark.parametrize("source", [
    multi_instance(),
    multi_instance(attributes='isSequential="true"'),
    multi_instance(attributes='isSequential="false"'),
    multi_instance(settings='inputCollection="= items"'),
    multi_instance(settings='inputCollection="= items" inputElement="item"'),
    multi_instance(owner="userTask"),
    multi_instance(attributes='isSequential="true"', completion=condition("= result.isSuccessful")),
    multi_instance(completion=condition("= numberOfCompletedInstances / numberOfInstances >= 0.5")),
    multi_instance(attributes='isSequential="true"', completion=condition("= numberOfCompletedInstances >= count(items) / 2")),
])
def test_multi_instance_variants_from_the_docs_pass(source):
    assert validate_bpmn(source) == []


def test_the_xml_example_of_the_multi_instance_page_passes():
    """The sequential service task with a completion condition, as the 8.10 page shows it."""
    source = multi_instance(
        settings='inputCollection="= items" inputElement="item" outputCollection="results" outputElement="= result"',
        attributes='isSequential="true"', completion=condition("= result.isSuccessful"),
    )
    assert validate_bpmn(source) == []


@pytest.mark.parametrize("source, fragment", [
    (multi_instance(settings=None), "without a zeebe:loopCharacteristics"),
    (multi_instance(settings='inputElement="item"'), "has no inputCollection"),
    (multi_instance(settings='inputCollection="items"'), "inputCollection that does not start with '='"),
    (multi_instance(settings='inputCollection="= items" inputElement="my-item"'), "illegal variable name 'my-item' in inputElement"),
    (multi_instance(settings='inputCollection="= items" inputElement="1st"'), "illegal variable name '1st' in inputElement"),
    (multi_instance(settings='inputCollection="= items" outputCollection="a b" outputElement="= x"'), "illegal variable name 'a b' in outputCollection"),
    (multi_instance(settings='inputCollection="= items" inputElement="loopCounter"'), "'loopCounter' as inputElement, a variable the engine manages"),
    (multi_instance(settings='inputCollection="= items" outputCollection="loopCounter" outputElement="= x"'), "'loopCounter' as outputCollection"),
    (multi_instance(settings='inputCollection="= items" outputCollection="results" outputElement="result"'), "outputElement that does not start with '='"),
    (multi_instance(settings='inputCollection="= items" outputCollection="results"'), "only one of outputCollection and outputElement"),
    (multi_instance(settings='inputCollection="= items" outputElement="= result"'), "only one of outputCollection and outputElement"),
    (multi_instance(attributes='isSequential="yes"'), "isSequential='yes', not true or false"),
    (multi_instance(completion=condition("verdict.valid")), "completionCondition of serviceTask 't' does not start with '='"),
    (multi_instance(attributes='isSequential="true"', completion=condition("= numberOfCompletedInstances / numberOfInstances >= 0.5")),
     "divides by numberOfInstances in a sequential loop"),
])
def test_multi_instance_rules(source, fragment):
    problems = validate_bpmn(source)
    assert any(fragment in p for p in problems), problems


def test_the_marker_is_refused_on_an_event():
    source = (
        f'<bpmn:definitions {DECLARATIONS}><bpmn:process id="p" isExecutable="true"><bpmn:startEvent id="s"/>'
        '<bpmn:intermediateThrowEvent id="t"><bpmn:multiInstanceLoopCharacteristics><bpmn:extensionElements>'
        f'<zeebe:loopCharacteristics inputCollection="= items"/></bpmn:extensionElements>'
        f"</bpmn:multiInstanceLoopCharacteristics></bpmn:intermediateThrowEvent><bpmn:endEvent id=\"e\"/>{FLOWS}"
        "</bpmn:process></bpmn:definitions>"
    )
    assert any("only activities support" in p for p in validate_bpmn(source))


def test_the_sequential_ratio_is_only_a_problem_in_a_sequential_loop():
    ratio = condition("= numberOfCompletedInstances / numberOfInstances >= 0.5")
    assert validate_bpmn(multi_instance(attributes='isSequential="true"', completion=ratio)) != []
    assert validate_bpmn(multi_instance(attributes='isSequential="false"', completion=ratio)) == []
    assert validate_bpmn(multi_instance(completion=ratio)) == []


# ---------------------------------------------------------------------------------------------------------------
# the two models
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", [PARALLEL, FAIL_FAST])
def test_models_pass_the_structural_validator(path):
    assert validate_bpmn(path.read_text(encoding="utf-8")) == []


def test_main_checks_the_new_models(capsys):
    assert main([str(PARALLEL), str(FAIL_FAST)]) == 0
    assert capsys.readouterr().out.count("OK") == 2


def test_process_ids_are_the_ones_the_notes_use():
    assert _process(PARALLEL).get("id") == "batch-customer-verification"
    assert _process(FAIL_FAST).get("id") == "batch-verification-fail-fast"
    assert all(_process(p).get("isExecutable") == "true" for p in (PARALLEL, FAIL_FAST))


def test_one_is_parallel_and_has_no_completion_condition_the_other_is_sequential_and_has_one():
    assert _loop(PARALLEL).get("isSequential") in (None, "false")
    assert _loop(PARALLEL).find("bpmn:completionCondition", NS) is None
    assert _loop(FAIL_FAST).get("isSequential") == "true"
    assert _loop(FAIL_FAST).find("bpmn:completionCondition", NS).text.strip() == "= verdict.valid != true"


@pytest.mark.parametrize("path", [PARALLEL, FAIL_FAST])
def test_both_models_loop_over_the_same_collection_and_collect_the_same_output(path):
    settings = _settings(path)
    assert dict(settings.attrib) == {
        "inputCollection": "= requests", "inputElement": "request",
        "outputCollection": "results", "outputElement": "= verdict",
    }


@pytest.mark.parametrize("path", [PARALLEL, FAIL_FAST])
def test_the_task_reads_one_item_into_a_local_variable_and_maps_one_verdict_out(path):
    task = _task(path)
    assert _mappings(task, "input") == [("= request.customer", "customer")]
    outputs = _mappings(task, "output")
    # The only variable that leaves the task is the output element variable, so the two result variables of the worker
    # are not written to the process instance scope where a hundred parallel instances would overwrite each other.
    assert [target for _, target in outputs] == ["verdict"]
    source = outputs[0][0]
    assert "customerValid" in source and "customerValidationErrors" in source
    assert _settings(path).get("outputElement") == "= verdict"


@pytest.mark.parametrize("path", [PARALLEL, FAIL_FAST])
def test_the_verdict_holds_no_personal_data_beyond_the_customer_id(path):
    source = _mappings(_task(path), "output")[0][0]
    assert "email" not in source and "name" not in source.replace("customerId", "")
    assert "customer.customerId" in source


def test_job_type_and_retries_are_the_ones_of_the_day_9_process():
    reference = _task(VALIDATION).find("bpmn:extensionElements/zeebe:taskDefinition", NS).attrib
    for path in (PARALLEL, FAIL_FAST):
        assert _task(path).find("bpmn:extensionElements/zeebe:taskDefinition", NS).attrib == reference
    assert reference["type"] == "validate-customer"


@pytest.mark.skipif(not JAVA_WORKER.exists(), reason="the Java source is not in a snapshot folder")
def test_variable_names_are_the_ones_the_java_worker_reads_and_writes():
    java = JAVA_WORKER.read_text(encoding="utf-8")
    for constant, value in (("CUSTOMER_VARIABLE", "customer"), ("VALID_VARIABLE", "customerValid"),
                            ("ERRORS_VARIABLE", "customerValidationErrors"), ("JOB_TYPE", "validate-customer")):
        assert f'{constant} = "{value}"' in java, constant
    output = _mappings(_task(PARALLEL), "output")[0][0]
    assert "customerValid" in output and "customerValidationErrors" in output


@pytest.mark.parametrize("path", [PARALLEL, FAIL_FAST])
def test_the_gateway_decides_on_the_collected_results_with_a_default_flow(path):
    process = _process(path)
    gateway = process.find("bpmn:exclusiveGateway", NS)
    assert gateway.get("default") == "Flow_NeedsReview"
    flow = next(f for f in process.findall("bpmn:sequenceFlow", NS) if f.get("id") == "Flow_AllVerified")
    assert flow.find("bpmn:conditionExpression", NS).text.strip() == "= count(results[item.valid != true]) = 0"


def test_end_events_have_distinct_names_so_history_shows_how_a_batch_ended():
    for path in (PARALLEL, FAIL_FAST):
        names = [e.get("name") for e in _process(path).findall("bpmn:endEvent", NS)]
        assert len(names) == len(set(names)) == 2 and all(names)
    assert "Batch needs review" in {e.get("name") for e in _process(PARALLEL).findall("bpmn:endEvent", NS)}
    assert "Batch stopped for review" in {e.get("name") for e in _process(FAIL_FAST).findall("bpmn:endEvent", NS)}


@pytest.mark.parametrize("path", [PARALLEL, FAIL_FAST])
def test_every_node_and_flow_has_diagram_information(path):
    root = _root(path)
    shaped = {s.get("bpmnElement") for s in root.iter(f"{{{NS['bpmndi']}}}BPMNShape")}
    edged = {e.get("bpmnElement") for e in root.iter(f"{{{NS['bpmndi']}}}BPMNEdge")}
    process = root.find("bpmn:process", NS)
    nodes = {el.get("id") for el in process if _local(el) not in ("sequenceFlow",)}
    flows = {el.get("id") for el in process if _local(el) == "sequenceFlow"}
    assert nodes == shaped and flows == edged
    for shape in root.iter(f"{{{NS['bpmndi']}}}BPMNShape"):
        bounds = shape.find("dc:Bounds", NS)
        assert float(bounds.get("width")) > 0 and float(bounds.get("height")) > 0
    for edge in root.iter(f"{{{NS['bpmndi']}}}BPMNEdge"):
        assert len(edge.findall("di:waypoint", NS)) >= 2


# ---------------------------------------------------------------------------------------------------------------
# the input generator
# ---------------------------------------------------------------------------------------------------------------


def test_the_default_batch_is_one_hundred_requests_with_fifteen_rejections():
    batch, expected = build_batch()
    assert batch["batchId"] == "BATCH-0023-100" and len(batch["requests"]) == 100
    assert expected["requestCount"] == 100 and expected["rejectedCount"] == 15 and expected["validCount"] == 85
    assert len(expected["rejected"]) == 15


def test_the_same_seed_gives_the_same_bytes_and_another_seed_another_batch():
    assert encode(build_batch(100, 5)[0]) == encode(build_batch(100, 5)[0])
    assert encode(build_batch(100, 5)[0]) != encode(build_batch(100, 6)[0])


def test_requests_have_unique_ids_and_the_fields_the_workers_read():
    requests = build_batch()[0]["requests"]
    assert len({r["requestId"] for r in requests}) == len({r["customer"].get("customerId") for r in requests}) == 100
    for request in requests:
        assert set(request) == {"requestId", "customer"} and request["requestId"].startswith("REQ-")
        assert set(request["customer"]) <= {"customerId", "name", "email", "country"}


def test_only_made_up_addresses_are_used():
    for request in build_batch(200, 1, 0)[0]["requests"]:
        assert request["customer"]["email"].endswith("@example.com")


def test_the_expectation_is_exactly_what_the_day_16_rules_say_for_every_request():
    """The Python rules were compared with the real Java class on day 16, so this ties the generator to both."""
    for count, seed, rejected in [(100, 23, None), (100, 1, 40), (30, 7, 30), (50, 3, 0), (1, 0, 1)]:
        batch, expected = build_batch(count, seed, rejected)
        answers = {r["requestId"]: RULE_BOOK.validate_customer(r["customer"]) for r in batch["requests"]}
        assert {k: v for k, v in answers.items() if v} == expected["rejected"], (count, seed, rejected)


def test_every_kind_of_defect_appears_in_the_default_batch():
    """Fifteen rejections deal out all seven defects. Two of them (a lower case and an unknown country) give the same
    message, so six different answers come back."""
    batch, expected = build_batch()
    assert len(DEFECTS) == 7 and len({tuple(v) for v in expected["rejected"].values()}) == 6
    countries = {r["customer"].get("country") for r in batch["requests"] if r["requestId"] in expected["rejected"]}
    assert "XX" in countries and any(c and c.islower() for c in countries) and "" in countries


def test_an_empty_batch_is_allowed_to_test_the_empty_collection():
    batch, expected = build_batch(0)
    assert batch["requests"] == [] and expected["rejectedCount"] == 0


@pytest.mark.parametrize("count, rejected", [(-1, None), (5, 6), (5, -1)])
def test_impossible_arguments_are_refused(count, rejected, capsys):
    arguments = ["--count", str(count)] + (["--rejected", str(rejected)] if rejected is not None else [])
    assert generate(arguments) == 2
    assert "error:" in capsys.readouterr().err


def test_a_batch_over_the_size_limit_is_refused_and_nothing_is_written(tmp_path, capsys):
    target = tmp_path / "batch.json"
    assert generate(["--output", str(target), "--max-bytes", "1000"]) == 2
    assert not target.exists() and "1 MB" in capsys.readouterr().err


def test_the_hundred_request_batch_is_far_below_the_size_the_docs_suggest():
    size = len(encode(build_batch()[0]).encode("utf-8"))
    assert 10_000 < size < 100_000  # about 20 KB, against the 1 MB target of the 8.10 variables page


def test_main_writes_the_variables_and_the_expectation(tmp_path):
    batch_file, expected_file = tmp_path / "batch.json", tmp_path / "expected.json"
    assert generate(["--output", str(batch_file), "--expected", str(expected_file)]) == 0
    batch, expected = json.loads(batch_file.read_text("utf-8")), json.loads(expected_file.read_text("utf-8"))
    assert set(batch) == {"batchId", "requests"} and expected["batchId"] == batch["batchId"]
    assert batch_file.read_text("utf-8") == encode(build_batch()[0])


# ---------------------------------------------------------------------------------------------------------------
# a stand-in walk through the multi-instance body
# ---------------------------------------------------------------------------------------------------------------


class Incident(Exception):
    pass


class Run:
    def __init__(self, root: Scope, jobs: list[int], counts: dict[str, int], counters: list[int]):
        self.root, self.jobs, self.counts, self.counters = root, jobs, counts, counters

    @property
    def results(self):
        return self.root.variables["results"]


def worker(customer: dict) -> dict:
    """The day 16 worker: what the job completes with. Both workers give the same answers (checked on day 16)."""
    errors = RULE_BOOK.validate_customer(customer)
    return {"customerValid": not errors, "customerValidationErrors": errors}


def walk(path: Path, variables: dict, *, finish_order=None, output_mappings=True, unfinished="null", job=worker) -> Run:
    """Run the multi-instance body of the model's service task the way the 8.10 multi-instance page describes it.

    Parallel: every instance exists at once and finishes in `finish_order`. Sequential: one at a time. After each
    instance finishes the completion condition is evaluated with the four numberOf... properties on top of the
    instance's variables; when it is true the rest are terminated. The output collection is written at the index of the
    input element, and reaches the parent scope when the body completes.

    `unfinished` is my reading of what the collection holds for instances that never finished: "null" (every
    position, null where nothing finished) or "absent" (only the finished ones).
    """
    task, loop, settings = _task(path), _loop(path), _settings(path)
    condition = loop.find("bpmn:completionCondition", NS)
    sequential = loop.get("isSequential") == "true"
    root = Scope(dict(variables))
    items = evaluate(settings.get("inputCollection"), root.visible())
    if not isinstance(items, list):
        raise Incident("the inputCollection did not give a list")
    body = root.child()
    element_variable = settings.get("outputElement").lstrip("= ").strip()  # a plain variable: created locally per instance
    collected: dict[int, object] = {}
    jobs: list[int] = []
    counters: list[int] = []
    counts = {"numberOfInstances": 0 if sequential else len(items), "numberOfActiveInstances": 0 if sequential else len(items),
              "numberOfCompletedInstances": 0, "numberOfTerminatedInstances": 0}

    def finish(position: int) -> bool:
        instance = body.child()
        instance.variables[settings.get("inputElement")] = items[position]
        instance.variables["loopCounter"] = position + 1
        counters.append(instance.variables["loopCounter"])
        instance.variables[element_variable] = None  # null until something updates it
        job_scope = apply_input_mappings(instance, _mappings(task, "input"))
        jobs.append(position)
        result = job(job_scope.visible()["customer"])
        complete_job(job_scope, result, _mappings(task, "output") if output_mappings else None)
        collected[position] = evaluate(settings.get("outputElement"), instance.visible())
        counts["numberOfActiveInstances"] -= 1
        counts["numberOfCompletedInstances"] += 1
        # The numberOf... properties take precedence over process variables with the same name (the page).
        return condition is not None and evaluate(condition.text.strip(), {**instance.visible(), **counts}) is True

    order = list(range(len(items))) if sequential or finish_order is None else list(finish_order)
    for position in order:
        if sequential:
            counts["numberOfInstances"] += 1
            counts["numberOfActiveInstances"] += 1
        if finish(position):
            counts["numberOfTerminatedInstances"] += counts["numberOfActiveInstances"]
            counts["numberOfActiveInstances"] = 0
            break
    if unfinished == "null":
        listing = [collected.get(i) for i in range(len(items))]
    else:
        listing = [collected[i] for i in sorted(collected)]
    body.variables[settings.get("outputCollection")] = listing
    root.variables[settings.get("outputCollection")] = listing  # reaches the parent scope when the body completes
    return Run(root, jobs, counts, counters)


def decide(path: Path, root: Scope) -> str:
    """The name of the end event the gateway leads to."""
    process = _process(path)
    flows = {f.get("id"): f for f in process.findall("bpmn:sequenceFlow", NS)}
    gateway = process.find("bpmn:exclusiveGateway", NS)
    verified = evaluate(flows["Flow_AllVerified"].find("bpmn:conditionExpression", NS).text.strip(), root.visible()) is True
    target = flows["Flow_AllVerified" if verified else gateway.get("default")].get("targetRef")
    return next(e.get("name") for e in process.findall("bpmn:endEvent", NS) if e.get("id") == target)


def batch(count=100, seed=23, rejected=None):
    document, expected = build_batch(count, seed, rejected)
    return document, expected


def test_parallel_hundred_requests_come_back_in_the_order_they_went_in_even_when_they_finish_shuffled():
    document, expected = batch()
    order = list(range(100))
    random.Random(1).shuffle(order)
    run = walk(PARALLEL, document, finish_order=order)
    assert run.jobs == order != sorted(order)
    assert len(run.results) == 100
    for request, verdict in zip(document["requests"], run.results):
        assert verdict["customerId"] == request["customer"]["customerId"]
    rejected = {document["requests"][i]["requestId"]: v["errors"] for i, v in enumerate(run.results) if not v["valid"]}
    assert rejected == expected["rejected"]
    assert sum(1 for v in run.results if v["valid"]) == expected["validCount"] == 85
    assert decide(PARALLEL, run.root) == "Batch needs review"


def test_parallel_counts_all_instances_at_once():
    run = walk(PARALLEL, batch()[0])
    assert run.counts == {"numberOfInstances": 100, "numberOfActiveInstances": 0, "numberOfCompletedInstances": 100,
                          "numberOfTerminatedInstances": 0}


def test_only_the_collection_and_the_inputs_are_left_in_the_process_instance_scope():
    document, _ = batch()
    run = walk(PARALLEL, document, finish_order=list(reversed(range(100))))
    assert set(run.root.variables) == {"batchId", "requests", "results"}


def test_without_the_output_mapping_the_instances_overwrite_each_other_and_the_collection_stays_null():
    """The race condition the multi-instance page warns about, shown by taking the mapping away."""
    document, _ = batch()
    order = list(range(100))
    random.Random(2).shuffle(order)
    run = walk(PARALLEL, document, finish_order=order, output_mappings=False)
    assert run.results == [None] * 100  # "If the outputElement variable is not updated, null is inserted instead."
    last = document["requests"][order[-1]]["customer"]
    assert run.root.variables["customerValid"] == worker(last)["customerValid"]  # only the last writer is left
    assert "customerValidationErrors" in run.root.variables


def test_a_clean_batch_ends_as_fully_verified():
    document, _ = batch(rejected=0)
    run = walk(PARALLEL, document)
    assert all(v["valid"] for v in run.results) and decide(PARALLEL, run.root) == "Batch fully verified"


def test_an_empty_collection_completes_the_body_at_once_with_an_empty_output_collection():
    run = walk(PARALLEL, batch(0)[0])
    assert run.jobs == [] and run.results == []
    # An empty batch counts as verified. That is a business choice the notes point out, not something the engine decides.
    assert decide(PARALLEL, run.root) == "Batch fully verified"


def test_an_input_collection_that_is_not_a_list_is_an_incident():
    with pytest.raises(Incident):
        walk(PARALLEL, {"requests": "REQ-1"})
    with pytest.raises(Incident):
        walk(PARALLEL, {})


def test_the_loop_counter_starts_at_one_and_the_input_element_is_local_to_its_instance():
    seen = []

    def spy(customer):
        seen.append(customer["customerId"])
        return worker(customer)

    document, _ = batch(5, rejected=0)
    run = walk(PARALLEL, document, job=spy)
    assert seen == [r["customer"]["customerId"] for r in document["requests"]]
    assert run.counters == [1, 2, 3, 4, 5]
    assert "request" not in run.root.variables and "loopCounter" not in run.root.variables and "customer" not in run.root.variables


def test_fail_fast_stops_at_the_first_rejected_customer_and_never_starts_the_rest():
    document, expected = batch()
    first = next(i for i, r in enumerate(document["requests"]) if r["requestId"] in expected["rejected"])
    run = walk(FAIL_FAST, document)
    assert run.jobs == list(range(first + 1)) and len(run.jobs) < 100
    assert run.results[first]["valid"] is False and all(v["valid"] for v in run.results[:first])
    assert run.counts["numberOfCompletedInstances"] == first + 1
    assert decide(FAIL_FAST, run.root) == "Batch stopped for review"


@pytest.mark.parametrize("unfinished", ["null", "absent"])
def test_fail_fast_ends_in_review_whatever_the_output_collection_holds_for_the_instances_that_never_ran(unfinished):
    """The page does not say what the collection holds for them, so the gateway has to work both ways (my reading)."""
    run = walk(FAIL_FAST, batch()[0], unfinished=unfinished)
    assert (len(run.results) == 100) == (unfinished == "null")
    assert decide(FAIL_FAST, run.root) == "Batch stopped for review"


def test_fail_fast_with_a_clean_batch_runs_every_instance_in_turn():
    document, _ = batch(rejected=0)
    run = walk(FAIL_FAST, document)
    assert run.jobs == list(range(100)) and decide(FAIL_FAST, run.root) == "Batch fully verified"


def test_fail_fast_with_a_rejected_first_customer_runs_exactly_one_job():
    document, _ = batch(10, rejected=10)
    assert walk(FAIL_FAST, document).jobs == [0]


@pytest.mark.parametrize("results, outcome", [
    ([{"valid": True}] * 3, True),
    ([], True),
    ([{"valid": True}, {"valid": False}], False),
    ([{"valid": True}, None], False),   # an instance that never finished counts as not verified
    ([{"valid": True}, {"valid": None}], False),
])
def test_the_gateway_condition_reads_every_shape_the_collection_can_take(results, outcome):
    assert evaluate("= count(results[item.valid != true]) = 0", {"results": results}) is outcome


def test_the_ratio_the_page_warns_about_is_true_after_the_first_instance_of_a_sequential_loop():
    first = {"numberOfInstances": 1, "numberOfCompletedInstances": 1}
    assert evaluate("= numberOfCompletedInstances / numberOfInstances >= 0.5", first) is True
    safe = "= numberOfCompletedInstances >= count(requests) / 2"
    assert evaluate(safe, {**first, "requests": list(range(100))}) is False
    assert evaluate(safe, {"numberOfCompletedInstances": 50, "requests": list(range(100))}) is True


def test_the_page_example_of_half_the_instances_in_a_parallel_loop():
    expression = "= numberOfCompletedInstances / numberOfInstances >= 0.5"
    assert evaluate(expression, {"numberOfInstances": 100, "numberOfCompletedInstances": 49}) is False
    assert evaluate(expression, {"numberOfInstances": 100, "numberOfCompletedInstances": 50}) is True
