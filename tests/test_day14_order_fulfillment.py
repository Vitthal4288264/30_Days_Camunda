"""Day 14: testing and deploying the order worker. The model, the workers and the tests agree on names, the packaging
files (pom, Dockerfile, compose file, CI) hold together, and the doc and the Day-14 snapshot are in place.

Nothing here runs Maven, Docker or Java. The Java, YAML, Dockerfile and pom files are read as text or XML only: whether
they work is for the "java", "docker" and "process-tests" jobs of GitHub Actions to say.
"""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from payment_stub import PaymentStub
from validate_bpmn import default_files, validate_bpmn

JAVA = Path("java")
PACKAGE = Path("src/main/java/io/github/vitthal4288264/camunda30")
SPRING = JAVA / PACKAGE / "spring"
BPMN = Path("bpmn/day14_order_fulfillment.bpmn")
PACKED_BPMN = JAVA / "src/main/resources/bpmn/day14_order_fulfillment.bpmn"
EARLIER_BPMN = [Path("bpmn/day09_customer_validation.bpmn"), Path("bpmn/day12_payment_failures.bpmn"),
                Path("bpmn/day13_order_processing.bpmn")]
DOC = Path("docs/day14_testing_and_deployment.md")
DOCKERFILE = JAVA / "Dockerfile"
DOCKERIGNORE = JAVA / ".dockerignore"
COMPOSE = Path("docker-compose.worker.yaml")
POM = JAVA / "pom.xml"
ENV_EXAMPLE = JAVA / ".env.example"
CI = Path(".github/workflows/ci.yml")
STUB = Path("tools/payment_stub.py")
SNAPSHOT = Path("Day-14")
NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "zeebe": "http://camunda.org/schema/zeebe/1.0",
}
MVN = {"m": "http://maven.apache.org/POM/4.0.0"}


def _constant(file: str, name: str) -> str:
    """A string constant of a worker class. The customer validation constants live in the day 9 worker, the Spring
    class only repeats them."""
    folder = JAVA / PACKAGE / "worker" if file == "CustomerValidationWorker.java" else SPRING
    text = (folder / file).read_text(encoding="utf-8")
    match = re.search(rf'public static final String {name} = "([^"]+)";', text)
    assert match, f"no constant {name} in {file}"
    return match.group(1)


def _root() -> ET.Element:
    return ET.parse(BPMN).getroot()


def _process() -> ET.Element:
    return _root().find("bpmn:process", NS)


def _flows() -> dict:
    return {f.get("id"): f for f in _process().findall("bpmn:sequenceFlow", NS)}


def _condition(flow_id: str) -> str | None:
    node = _flows()[flow_id].find("bpmn:conditionExpression", NS)
    return None if node is None else node.text


def _pom() -> ET.Element:
    return ET.parse(POM).getroot()


def _code(path: Path) -> list[str]:
    """The lines of a YAML or Dockerfile without comments and blank lines. The repository's tests use the standard
    library and pytest only, so these files are read as text; test_the_yaml_files_parse needs PyYAML and skips without."""
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#")]


def _blocks(lines: list[str], header: str) -> dict[str, list[str]]:
    """The children of a top-level key (``services:``, ``jobs:``): name -> the lines indented below that name."""
    start = lines.index(header)
    result: dict[str, list[str]] = {}
    name = None
    for line in lines[start + 1:]:
        if not line.startswith(" "):
            break
        match = re.fullmatch(r"  ([A-Za-z0-9_-]+):", line)
        if match:
            name = match.group(1)
            result[name] = []
        elif name:
            result[name].append(line)
    return result


# ---- the model ---------------------------------------------------------------------------------------------------


def test_model_passes_the_validator_and_is_checked_by_default():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []
    assert {BPMN, SNAPSHOT / BPMN.name, SNAPSHOT / "src/main/resources/bpmn" / BPMN.name} <= set(default_files())


def test_the_service_tasks_use_the_job_types_of_the_three_workers():
    types = {t.get("id"): t.find("bpmn:extensionElements/zeebe:taskDefinition", NS).get("type")
             for t in _process().findall("bpmn:serviceTask", NS)}
    assert types == {
        "Task_ValidateCustomer": _constant("CustomerValidationWorker.java", "JOB_TYPE"),
        "Task_ReserveInventory": _constant("OrderJobs.java", "JOB_TYPE"),
        "Task_ChargePayment": _constant("PaymentJobs.java", "JOB_TYPE"),
    }
    assert set(types.values()) == {"validate-customer", "reserve-inventory", "process-payment"}


def test_the_gateways_route_on_the_variables_and_values_the_workers_set():
    assert _condition("Flow_CustomerAccepted") == f"= {_constant('CustomerValidationWorker.java', 'VALID_VARIABLE')} = true"
    assert _condition("Flow_Reserved") == f'= {_constant("OrderJobs.java", "STATUS_VARIABLE")} = "RESERVED"'
    assert _condition("Flow_PaymentApproved") == f'= {_constant("PaymentJobs.java", "STATUS_VARIABLE")} = "APPROVED"'


def test_every_gateway_has_a_default_flow_so_an_unexpected_value_cannot_leave_the_process_stuck():
    gateways = _process().findall("bpmn:exclusiveGateway", NS)
    assert len(gateways) == 3
    flows = _flows()
    for gateway in gateways:
        default = gateway.get("default")
        assert default in flows, gateway.get("id")
        assert flows[default].get("sourceRef") == gateway.get("id")
        assert flows[default].find("bpmn:conditionExpression", NS) is None


def test_the_payment_task_has_one_error_boundary_event_with_the_code_the_worker_throws():
    errors = _root().findall("bpmn:error", NS)
    assert [e.get("errorCode") for e in errors] == [_constant("PaymentJobs.java", "PAYMENT_REJECTED_ERROR")]
    boundaries = _process().findall("bpmn:boundaryEvent", NS)
    assert len(boundaries) == 1
    boundary = boundaries[0]
    assert boundary.get("attachedToRef") == "Task_ChargePayment"
    assert boundary.find("bpmn:errorEventDefinition", NS).get("errorRef") == errors[0].get("id")


def test_the_process_ends_in_one_success_and_four_failures():
    ends = {e.get("id") for e in _process().findall("bpmn:endEvent", NS)}
    assert ends == {"EndEvent_OrderFulfilled", "EndEvent_CustomerRejected", "EndEvent_OutOfStock",
                    "EndEvent_PaymentDeclined", "EndEvent_NeedsReview"}


def test_every_element_has_diagram_information():
    root = _root()
    drawn = {el.get("bpmnElement") for tag in ("BPMNShape", "BPMNEdge") for el in root.iter(f"{{{NS['bpmndi']}}}{tag}")}
    assert {el.get("id") for el in _process() if el.get("id")} == drawn


def test_the_process_id_is_new_so_it_does_not_replace_an_earlier_model():
    ids = {ET.parse(path).getroot().find("bpmn:process", NS).get("id") for path in EARLIER_BPMN}
    assert _process().get("id") == "order-fulfillment"
    assert "order-fulfillment" not in ids


def test_the_deployment_class_names_the_model_and_the_process_id():
    text = (SPRING / "ProcessDeployment.java").read_text(encoding="utf-8")
    assert '"classpath:bpmn/day14_order_fulfillment.bpmn"' in text
    assert f'PROCESS_ID = "{_process().get("id")}"' in text
    assert "@Deployment(resources = ProcessDeployment.MODEL)" in text


def test_the_model_in_the_jar_is_the_model_of_the_repository_and_of_the_snapshot():
    assert PACKED_BPMN.read_bytes() == BPMN.read_bytes()
    assert (SNAPSHOT / BPMN.name).read_bytes() == BPMN.read_bytes()
    assert (SNAPSHOT / "src/main/resources/bpmn" / BPMN.name).read_bytes() == BPMN.read_bytes()


# ---- the tests on the Java side ----------------------------------------------------------------------------------


def test_the_java_test_classes_exist_and_the_walker_refuses_what_it_does_not_understand():
    base = JAVA / "src/test/java/io/github/vitthal4288264/camunda30/model"
    for name in ("ModelWalker", "ModelWalkerTest", "OrderFulfillmentFlowTest", "ModelContractTest"):
        assert (base / f"{name}.java").is_file(), name
    assert "UnsupportedOperationException" in (base / "ModelWalker.java").read_text(encoding="utf-8")


def test_the_process_test_classes_stay_out_of_the_normal_test_source_folder():
    integration = JAVA / "src/integration-test/java/io/github/vitthal4288264/camunda30/integration"
    names = {p.name for p in integration.glob("*.java")}
    assert names == {"ProcessTestApplication.java", "OrderFulfillmentModelProcessTest.java",
                     "OrderFulfillmentWorkersProcessTest.java"}
    assert not list((JAVA / "src/test").rglob("*ProcessTest*.java")), "they need Docker, so they live elsewhere"


def test_the_process_tests_use_a_test_application_in_another_package_than_the_real_one():
    text = (JAVA / "src/integration-test/java/io/github/vitthal4288264/camunda30/integration/ProcessTestApplication.java"
            ).read_text(encoding="utf-8")
    assert "package io.github.vitthal4288264.camunda30.integration;" in text
    assert "@Import" in text and "ProcessDeployment.class" in text


# ---- pom -------------------------------------------------------------------------------------------------------


def test_pom_names_the_jar_and_repackages_it_with_an_explicit_main_class():
    build = _pom().find("m:build", MVN)
    assert build.find("m:finalName", MVN).text == "order-worker"
    plugins = {p.find("m:artifactId", MVN).text: p for p in build.findall("m:plugins/m:plugin", MVN)}
    boot = plugins["spring-boot-maven-plugin"]
    assert boot.find("m:configuration/m:mainClass", MVN).text == \
        "io.github.vitthal4288264.camunda30.spring.SpringWorkerApplication"
    assert [g.text for g in boot.findall("m:executions/m:execution/m:goals/m:goal", MVN)] == ["repackage"]


def test_pom_keeps_the_process_test_dependency_and_source_folder_in_the_integration_profile_only():
    pom = _pom()
    default_artifacts = {d.find("m:artifactId", MVN).text for d in pom.findall("m:dependencies/m:dependency", MVN)}
    assert "camunda-process-test-spring" not in default_artifacts
    profile = {p.find("m:id", MVN).text: p for p in pom.findall("m:profiles/m:profile", MVN)}["integration"]
    artifacts = {d.find("m:artifactId", MVN).text: d for d in profile.findall("m:dependencies/m:dependency", MVN)}
    assert artifacts["camunda-process-test-spring"].find("m:version", MVN).text == "${camunda.version}"
    assert artifacts["camunda-process-test-spring"].find("m:scope", MVN).text == "test"
    sources = [s.text for s in profile.findall(".//m:sources/m:source", MVN)]
    assert sources == ["src/integration-test/java"]
    assert pom.find("m:properties/m:camunda.version", MVN).text == "8.10.13"
    assert pom.find("m:properties/m:maven.compiler.parameters", MVN).text == "true"


# ---- the container --------------------------------------------------------------------------------------------


def test_dockerfile_builds_in_one_stage_and_runs_in_another_as_a_non_root_user():
    text = DOCKERFILE.read_text(encoding="utf-8")
    instructions = [line.split()[0] for line in text.splitlines() if line.strip() and not line.startswith("#")]
    assert text.startswith("# syntax=docker/dockerfile:1")
    assert [line for line in text.splitlines() if line.startswith("FROM ")] == [
        "FROM maven:3.9-eclipse-temurin-21 AS build",
        "FROM eclipse-temurin:21-jre",
    ]
    user = re.search(r"^USER (\d+):(\d+)$", text, re.MULTILINE)
    assert user and user.group(1) != "0" and user.group(2) != "0"
    assert instructions.index("USER") < instructions.index("ENTRYPOINT")
    assert "ADD " not in text, "COPY is enough, ADD can fetch URLs and unpack archives"


def test_dockerfile_copies_the_jar_that_the_pom_names_and_hands_the_signal_to_the_jvm():
    text = DOCKERFILE.read_text(encoding="utf-8")
    final_name = _pom().find("m:build/m:finalName", MVN).text
    assert f"/build/target/{final_name}.jar" in text
    assert f"/app/{final_name}.jar" in text
    assert 'ENTRYPOINT ["sh", "-c", "exec java $JAVA_OPTS -jar /app/order-worker.jar"]' in text
    assert "mvn -B -ntp -Dmaven.test.skip=true package" in text, "-DskipTests would still compile the tests"


def test_dockerfile_holds_no_secret_and_no_address_of_a_cluster():
    code = "\n".join(_code(DOCKERFILE))
    for forbidden in ("PASSWORD", "SECRET", "TOKEN", "CLIENT_ID", "CLIENTID", "localhost", "http://", "https://"):
        assert forbidden.lower() not in code.lower(), forbidden


def test_dockerignore_keeps_credentials_and_build_output_out_of_the_build_context():
    lines = {line.strip() for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines() if line.strip()}
    assert {".env", ".env.*", "!.env.example", "target/", ".git/"} <= lines


def test_compose_file_has_the_worker_and_the_stub_without_published_ports_or_credentials():
    lines = _code(COMPOSE)
    services = _blocks(lines, "services:")
    assert set(services) == {"payment-stub", "order-worker"}
    stub = "\n".join(services["payment-stub"])
    assert "ports:" not in stub, "the stub has no authentication; keep it inside the compose network"
    assert '["python", "/app/payment_stub.py", "--host", "0.0.0.0", "--port", "8089"]' in stub
    worker = "\n".join(services["order-worker"])
    assert "    build: ./java" in services["order-worker"]
    assert [l.strip() for l in services["order-worker"] if l.startswith("      - ")][:2] == ["- orchestration", "- payment-stub"]
    for setting in ("CAMUNDA_CLIENT_RESTADDRESS: http://orchestration:8080", "CAMUNDA_CLIENT_GRPCADDRESS: http://orchestration:26500",
                    "PAYMENT_API_BASEURL: http://payment-stub:8089"):
        assert f"      {setting}" in services["order-worker"], setting
    assert not re.search(r"SECRET|PASSWORD|TOKEN|CLIENTID|USERNAME", worker), "credentials stay out of git"
    assert lines.count('    user: "10001:10001"') == 2


def test_compose_environment_names_are_settings_the_application_reads():
    worker = _blocks(_code(COMPOSE), "services:")["order-worker"]
    names = [m.group(1) for line in worker if (m := re.fullmatch(r"      ([A-Z][A-Z_]+): .*", line))]
    assert names == ["CAMUNDA_CLIENT_RESTADDRESS", "CAMUNDA_CLIENT_GRPCADDRESS", "PAYMENT_API_BASEURL", "INVENTORY_SEED"]
    documented = ENV_EXAMPLE.read_text(encoding="utf-8")
    for name in names:
        assert re.search(rf"^#? ?{name}=", documented, re.MULTILINE), f"{name} is not in .env.example"


def test_the_snapshot_compose_file_differs_only_in_the_paths_of_the_snapshot_folder():
    expected = [l.replace("build: ./java", "build: .").replace("./tools/payment_stub.py", "./payment_stub.py")
                for l in _code(COMPOSE)]
    assert _code(SNAPSHOT / COMPOSE.name) == expected


def test_env_example_documents_the_container_settings_commented_out_and_without_secrets():
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    for needed in ("# CAMUNDA_CLIENT_RESTADDRESS=http://orchestration:8080",
                   "# CAMUNDA_CLIENT_DEPLOYMENT_ENABLED=false", "# PAYMENT_API_BASEURL=http://payment-stub:8089"):
        assert needed in lines, needed
    assert not [line for line in lines if re.match(r"(CAMUNDA_CLIENT_DEPLOYMENT_ENABLED|PAYMENT_API_BASEURL|JAVA_OPTS)=", line)]


# ---- the payment stub in a container ---------------------------------------------------------------------------


def test_the_stub_listens_on_localhost_unless_told_otherwise():
    with PaymentStub(0) as server:
        assert server.server_address[0] == "127.0.0.1"


def test_the_stub_can_listen_on_all_addresses_for_a_container():
    with PaymentStub(0, host="0.0.0.0") as server:
        assert server.server_address[0] == "0.0.0.0"


def test_the_stub_command_line_has_a_host_option_with_a_safe_default():
    text = STUB.read_text(encoding="utf-8")
    assert 'parser.add_argument("--host", default="127.0.0.1"' in text


# ---- CI --------------------------------------------------------------------------------------------------------


def test_ci_keeps_the_two_old_jobs_and_adds_the_docker_and_process_test_jobs():
    jobs = _blocks(_code(CI), "jobs:")
    # Later days add jobs after these four (day 15: python-client), so the order of the first four is what is pinned.
    assert list(jobs)[:4] == ["bpmn-and-python", "java", "docker", "process-tests"]
    java = "\n".join(jobs["java"])
    assert "mvn -B -ntp test" in java and "-Pintegration" not in java, "mvn test must not need Docker"
    process = "\n".join(jobs["process-tests"])
    assert "-Pintegration test -Dtest='*ProcessTest'" in process
    docker = "\n".join(jobs["docker"])
    assert "docker build" in docker and "10001" in docker and "137" in docker
    for name in ("docker", "process-tests"):
        assert any("timeout-minutes:" in line for line in jobs[name]), name


def test_the_yaml_files_parse():
    yaml = pytest.importorskip("yaml")
    for path in (COMPOSE, SNAPSHOT / COMPOSE.name, CI, JAVA / "src/main/resources/application.yaml"):
        assert isinstance(yaml.safe_load(path.read_text(encoding="utf-8")), dict), path


# ---- doc and snapshot ------------------------------------------------------------------------------------------


def test_doc_covers_the_required_parts():
    text = DOC.read_text(encoding="utf-8")
    for needed in ("## What I built", "## The test ladder", "## Design decisions", "## How to run it", "## What I learned",
                   "## Questions answered", "## Not covered or not verified", "## Sources", "Verification, plainly",
                   "8.10.13", "order-fulfillment", "Camunda Process Test", "-Pintegration", "docker compose",
                   "Not run anywhere", "210 tests", "11 tests"):
        assert needed.lower() in text.lower(), needed


def test_the_doc_does_not_claim_a_run_that_did_not_happen():
    text = DOC.read_text(encoding="utf-8")
    assert "did not run there" in text, "the local limits must stay in the doc"
    assert "Documented, not executed" in text
    assert "docker-compose.worker.yaml` (never started)" in text


def test_the_example_order_of_the_doc_is_valid_for_the_workers():
    text = DOC.read_text(encoding="utf-8")
    skus = set(re.findall(r'"sku": "([A-Za-z0-9._-]+)"', text))
    seed = re.search(r"^  seed: (.+)$", (JAVA / "src/main/resources/application.yaml").read_text(encoding="utf-8"), re.MULTILINE)
    assert skus and skus <= {entry.split("=")[0] for entry in seed.group(1).split(",")}
    assert '"country": "IN"' in text and '"currency": "INR"' in text


def test_snapshot_is_the_java_project_plus_the_notes_models_stub_and_compose_file():
    assert (SNAPSHOT / "README.md").read_text(encoding="utf-8").startswith("# Day 14")
    assert (SNAPSHOT / DOC.name).read_bytes() == DOC.read_bytes()
    assert (SNAPSHOT / STUB.name).read_bytes() == STUB.read_bytes()
    for model in [BPMN, *EARLIER_BPMN]:
        assert (SNAPSHOT / model.name).read_bytes() == model.read_bytes(), model.name
    java_files = sorted(p.relative_to(JAVA) for p in JAVA.rglob("*") if p.is_file() and "target" not in p.parts)
    assert java_files, "the java project is empty?"
    # Day 27 added four files to java/ and changed seven. The added ones are not in this snapshot, the changed ones are
    # no longer compared byte for byte (the Day-27 snapshot holds their new form); what is compared is every other file.
    added = {Path(f"src/{part}/java/io/github/vitthal4288264/camunda30/config/{name}") for part, name in (
        ("main", "SecretFiles.java"), ("main", "TenantSettings.java"), ("test", "SecretFilesTest.java"), ("test", "TenantSettingsTest.java"))}
    grew = {Path(".env.example")} | {Path(f"src/{part}/java/io/github/vitthal4288264/camunda30/{name}") for part, name in (
        ("main", "ConnectionCheck.java"), ("main", "WorkerApp.java"), ("main", "config/CamundaClientFactory.java"),
        ("main", "config/EnvironmentSettings.java"), ("test", "config/CamundaClientFactoryTest.java"),
        ("test", "config/EnvironmentSettingsTest.java"))}
    for relative in java_files:
        if relative in added:
            assert not (SNAPSHOT / relative).exists(), str(relative)
        elif relative in grew:
            assert (SNAPSHOT / relative).is_file(), str(relative)
        else:
            assert (SNAPSHOT / relative).read_bytes() == (JAVA / relative).read_bytes(), str(relative)
    old, new = ((SNAPSHOT / ".env.example"), (JAVA / ".env.example"))
    assert set(old.read_text(encoding="utf-8").splitlines()) <= set(new.read_text(encoding="utf-8").splitlines())  # only grew


@pytest.mark.parametrize("path", ["Dockerfile", ".dockerignore", "pom.xml", ".env.example"])
def test_snapshot_holds_the_files_needed_to_build_the_image_on_its_own(path):
    assert (SNAPSHOT / path).is_file()
