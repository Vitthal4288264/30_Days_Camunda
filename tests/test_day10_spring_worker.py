"""Day 10: the Spring Boot worker's settings, its fit with the model and the day 9 worker, the doc and the Day-10 snapshot.

The Java, YAML and pom files are only read as text here, to check that the pieces agree with each other.
"""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from validate_bpmn import default_files, validate_bpmn

JAVA = Path("java")
PACKAGE = Path("src/main/java/io/github/vitthal4288264/camunda30")
JOBS = JAVA / PACKAGE / "spring/CustomerValidationJobs.java"
DAY9_WORKER = JAVA / PACKAGE / "worker/CustomerValidationWorker.java"
YAML = JAVA / "src/main/resources/application.yaml"
POM = JAVA / "pom.xml"
ENV_EXAMPLE = JAVA / ".env.example"
BPMN = Path("bpmn/day09_customer_validation.bpmn")
DOC = Path("docs/day10_spring_boot_worker.md")
SNAPSHOT = Path("Day-10")
NS = {"m": "http://maven.apache.org/POM/4.0.0", "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
      "zeebe": "http://camunda.org/schema/zeebe/1.0"}


def _constant(path: Path, name: str) -> str:
    match = re.search(rf'public static final String {name} = "([^"]+)";', path.read_text(encoding="utf-8"))
    assert match, f"no constant {name} in {path}"
    return match.group(1)


def _int_constant(path: Path, name: str) -> int:
    match = re.search(rf"static final int {name} = (\d+);", path.read_text(encoding="utf-8"))
    assert match, f"no constant {name} in {path}"
    return int(match.group(1))


def _parse_yaml(text: str) -> dict:
    """Just enough YAML for application.yaml: nested mappings by indentation and plain scalars."""
    root: dict = {}
    stack = [(-1, root)]
    for raw in text.splitlines():
        line = raw.split(" #")[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        key, _, value = line.strip().partition(":")
        while stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        if value.strip():
            parent[key] = value.strip()
        else:
            parent[key] = {}
            stack.append((indent, parent[key]))
    return root


def _yaml() -> dict:
    return _parse_yaml(YAML.read_text(encoding="utf-8"))


def _pom(path: Path = POM) -> ET.Element:
    return ET.parse(path).getroot()


def test_the_yaml_parser_used_here_reads_nested_keys_and_skips_comments():
    parsed = _parse_yaml("# c\na:\n  b: 1  # note\n  c:\n    d: x\ne: y\n")
    assert parsed == {"a": {"b": "1", "c": {"d": "x"}}, "e": "y"}


def test_job_type_is_the_one_in_the_model_and_in_the_day9_worker():
    process = ET.parse(BPMN).getroot().find("bpmn:process", NS)
    definition = process.find("bpmn:serviceTask/bpmn:extensionElements/zeebe:taskDefinition", NS)
    job_type = _constant(DAY9_WORKER, "JOB_TYPE")
    assert definition.get("type") == job_type == "validate-customer"

    source = JOBS.read_text(encoding="utf-8")
    assert "@JobWorker(type = JOB_TYPE, name = WORKER_NAME)" in source
    for name in ("JOB_TYPE", "CUSTOMER_VARIABLE", "VALID_VARIABLE", "ERRORS_VARIABLE"):
        assert f"String {name} = CustomerValidationWorker.{name};" in source, name


def test_the_two_workers_have_different_names_so_they_can_be_told_apart():
    assert _constant(JOBS, "WORKER_NAME") == "customer-validation-spring"
    assert _constant(DAY9_WORKER, "WORKER_NAME") == "customer-validation-java"


def test_application_yaml_selects_self_managed_mode_and_keeps_secrets_out():
    client = _yaml()["camunda"]["client"]
    assert client["mode"] == "self-managed"
    # No auth block: the starter detects the method from the properties that are set, so the environment can decide.
    assert "auth" not in client
    text = YAML.read_text(encoding="utf-8").lower()
    for secret in ("password:", "client-secret:", "username:", "token"):
        assert not re.search(rf"^\s*{re.escape(secret)}", text, re.M), secret


def test_worker_override_repeats_the_day9_timeout_and_job_limit():
    override = _yaml()["camunda"]["client"]["worker"]["override"]
    assert list(override) == [_constant(DAY9_WORKER, "JOB_TYPE")]
    settings = override["validate-customer"]
    seconds = re.search(r"JOB_TIMEOUT = Duration\.ofSeconds\((\d+)\)", DAY9_WORKER.read_text(encoding="utf-8"))
    assert settings["timeout"] == f"PT{seconds.group(1)}S"
    assert int(settings["max-jobs-active"]) == _int_constant(DAY9_WORKER, "MAX_JOBS_ACTIVE")


def test_pom_uses_the_starter_and_leaves_logback_as_the_only_slf4j_provider():
    root = _pom()
    props = {el.tag.split("}")[1]: el.text for el in root.find("m:properties", NS)}
    assert props["camunda.version"] == "8.10.13"
    assert props["spring-boot.version"] == "4.1.3"
    deps = {d.findtext("m:artifactId", namespaces=NS): d for d in root.findall("m:dependencies/m:dependency", NS)}
    assert deps["camunda-spring-boot-starter"].findtext("m:version", namespaces=NS) == "${camunda.version}"
    assert deps["camunda-client-java"].findtext("m:version", namespaces=NS) == "${camunda.version}"
    assert deps["spring-boot-starter"].findtext("m:version", namespaces=NS) == "${spring-boot.version}"
    assert "slf4j-simple" not in deps


def test_env_example_keeps_the_spring_variables_commented_out():
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    spring_names = re.compile(r"^#? ?CAMUNDA_CLIENT_(RESTADDRESS|GRPCADDRESS|MODE|AUTH_|CLOUD_)")
    spring_lines = [line for line in lines if spring_names.match(line)]
    assert spring_lines, "the Spring variables are not documented"
    assert all(line.startswith("#") for line in spring_lines), "an unused Spring variable is not commented out"
    # The day 8 variables stay as they were.
    assert "CAMUNDA_REST_ADDRESS=" in lines


def test_the_model_is_still_valid_and_the_snapshot_carries_a_copy():
    assert validate_bpmn(BPMN.read_text(encoding="utf-8")) == []
    assert {BPMN, SNAPSHOT / BPMN.name} <= set(default_files())
    assert (SNAPSHOT / BPMN.name).read_bytes() == BPMN.read_bytes()


def test_doc_covers_the_required_parts():
    text = DOC.read_text(encoding="utf-8")
    for needed in ("## What I built", "## What I learned", "## Sources", "## Not covered or not verified",
                   "Verification, plainly", _constant(DAY9_WORKER, "JOB_TYPE"), "camunda-spring-boot-starter",
                   "8.10.13", "4.1.3", "SpringWorkerApplication"):
        assert needed in text, needed


def test_snapshot_is_a_copy_of_the_cumulative_project_plus_readme_and_notes():
    assert (SNAPSHOT / "README.md").read_text(encoding="utf-8").startswith("# Day 10")
    assert (SNAPSHOT / DOC.name).read_bytes() == DOC.read_bytes()
    original = {p.relative_to(JAVA) for p in JAVA.rglob("*") if p.is_file()}
    copied = {p.relative_to(SNAPSHOT) for p in SNAPSHOT.rglob("*") if p.is_file()}
    assert copied - original == {Path("README.md"), Path(DOC.name), Path(BPMN.name)}
    assert original <= copied
    for relative in original:
        assert (JAVA / relative).read_bytes() == (SNAPSHOT / relative).read_bytes(), relative
