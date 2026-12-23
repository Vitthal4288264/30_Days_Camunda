"""Day 27: the notes, the progress records and the Day-27 snapshot hold together."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

DOC = Path("docs/day27_security.md")
SNAPSHOT = Path("Day-27")
MODELS = ["day09_customer_validation.bpmn", "day14_order_fulfillment.bpmn", "day26_order_cancellation.bpmn",
          "day26_payment_refund.bpmn"]
TOOLS = ["camunda_ops.py", "camunda_security.py", "cancel_order.py", "feel_subset.py", "publish_payment_message.py",
         "validate_bpmn.py"]
PROJECTS = ["python", "java"]
NOT_COPIED = {"__pycache__", ".pytest_cache", "target", ".venv", ".env", ".idea"}


def _collected(path: str) -> int:
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", path],
                         capture_output=True, text=True).stdout
    return int(re.search(r"(\d+) tests? collected", out).group(1))


def _files(root: Path) -> dict[str, Path]:
    """Every file of a project that belongs in git: no caches, no build output, no local settings, no egg-info."""
    return {str(p.relative_to(root)): p for p in sorted(root.rglob("*"))
            if p.is_file() and not (set(p.relative_to(root).parts) & NOT_COPIED)
            and not any(part.endswith(".egg-info") for part in p.parts) and p.suffix not in (".pyc", ".db")}


def test_the_notes_say_what_was_read_checked_and_not_verified():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("docs version 8.10", "2026-12-24", "Nothing was run against a Camunda cluster", "Not verified",
                   "Sources", "my reading", "Mutation check", "documented, not executed", "was not run",
                   "not JUnit and not Maven", "8.10.0-alpha3", "10.4.6"):
        assert needle in text or needle.lower() in text.lower(), needle
    for page in ("orchestration-cluster-api-rest-authentication", "access-control/authorizations", "specifications/create-authorization",
                 "specifications/create-role", "specifications/assign-role-to-client", "specifications/create-tenant",
                 "specifications/assign-client-to-tenant", "concepts/multi-tenancy", "secret-resolution-and-job-activation",
                 "python-sdk/configuration-reference", "java-client/getting-started", "external-config.html"):
        assert "https://" in text and page in text, page


def test_the_notes_name_every_role_process_permission_and_variable():
    import camunda_security as sec

    text = DOC.read_text(encoding="utf-8")
    for role in sec.ROLES:
        assert f"`{role.role_id}`" in text, role.role_id
        for grant in role.grants:
            assert f"`{grant.resource_id}`" in text, grant.resource_id
            for permission in grant.permissions:
                assert f"`{permission}`" in text, permission
    for needle in ("CAMUNDA_TENANT_IDS", "CAMUNDA_DEFAULT_TENANT_ID", "CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS",
                   "CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS", "CAMUNDA_TOKEN_DISK_CACHE_DISABLE", "NAME_FILE",
                   "`<default>`", "401", "403", "deny by default", "REVEAL", "tenantIds",
                   "tools/camunda_security.py", "--dry-run", "--yes", "optional:configtree", "`SECRET`",
                   "does not validate", "run new code", "order-with-cancellation", "CANCEL_PROCESS_INSTANCE"):
        assert needle in text, needle


def test_the_notes_document_every_command_of_the_tool():
    import camunda_security as sec

    text = DOC.read_text(encoding="utf-8")
    parser = sec.build_parser()
    commands = sorted(next(a for a in parser._actions if a.dest == "command").choices)
    assert commands == ["apply", "plan"]
    for command in commands:
        assert f"camunda_security.py {command}" in text, command


def test_the_notes_say_where_java_could_not_be_checked():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("`mvn test` was not run", "plain `javac`", "35 tests", "CamundaClientFactory", "ConnectionCheck", "WorkerApp",
                   "not compiled at all", "java` job of the CI"):
        assert needle in text, needle


def test_the_figures_in_the_notes_are_filled_in():
    text = DOC.read_text(encoding="utf-8")
    assert not re.search(r"@@[A-Z]+@@", text) and not re.search(r"__[A-Z]+__", text) and "{{" not in text


def test_the_test_counts_in_the_notes_are_the_real_ones():
    """The notes quote the number of tests of the day; a count that went stale is a small lie."""
    text = DOC.read_text(encoding="utf-8")
    plan = _collected("tests/test_day27_security_plan.py")
    assert f"{plan} tests in `tests/test_day27_security_plan.py`" in text
    assert f"The same {plan} run from inside the `Day-27` folder" in text
    repo = _collected("tests/test_day27_repo.py")
    assert f"{repo} more in `tests/test_day27_repo.py`" in text
    python = _collected("python/tests/test_security_settings.py")
    assert f"{python} tests in `python/tests/test_security_settings.py`" in text


def test_the_java_test_files_the_notes_count_exist():
    base = Path("java/src/test/java/io/github/vitthal4288264/camunda30/config")
    count = sum(len(re.findall(r"^\s*@Test\b", (base / name).read_text(encoding="utf-8"), re.MULTILINE))
                for name in ("SecretFilesTest.java", "TenantSettingsTest.java", "EnvironmentSettingsTest.java"))
    assert count == 35  # the number of tests the stand-in run executed, as the notes say


def test_readme_marks_day_27_done_and_links_the_notes():
    readme = Path("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| 27 |"))
    assert row.endswith("| done |") and "docs/day27_security.md" in row
    before_table = readme.split("## Progress")[0]
    assert "docs/day27_security.md" in before_table
    assert "tools/camunda_security.py" in before_table and "Nothing was run against a cluster" in before_table


def test_progress_records_day_27_once_and_in_order():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    days = [e["day"] for e in progress["completed"]]
    assert days == sorted(days) and days.count(27) == 1
    entry = next(e for e in progress["completed"] if e["day"] == 27)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and entry["feature"]
    previous = next(e for e in progress["completed"] if e["day"] == 26)
    assert entry["date"] > previous["date"]  # one day per run


@pytest.mark.parametrize("name", MODELS)
def test_snapshot_models_are_the_cumulative_models(name):
    assert (SNAPSHOT / name).read_bytes() == Path("bpmn", name).read_bytes()


@pytest.mark.parametrize("name", TOOLS)
def test_snapshot_tools_are_the_cumulative_ones(name):
    assert (SNAPSHOT / name).read_bytes() == Path("tools", name).read_bytes(), name


@pytest.mark.parametrize("project", PROJECTS)
def test_snapshot_projects_are_the_cumulative_projects_file_for_file(project):
    root, copy = _files(Path(project)), _files(SNAPSHOT / project)
    assert sorted(root) == sorted(copy), set(root) ^ set(copy)
    for name, path in root.items():
        assert copy[name].read_bytes() == path.read_bytes(), name


def test_the_notes_live_once_in_docs_and_the_snapshot_readme_links_to_them():
    assert not (SNAPSHOT / DOC.name).exists()
    readme = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    assert f"../docs/{DOC.name}" in readme
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        assert (SNAPSHOT / target).exists(), target


def test_snapshot_tests_are_the_day_27_tests_unchanged():
    root = Path("tests/test_day27_security_plan.py").read_bytes()
    assert (SNAPSHOT / "tests/test_day27_security_plan.py").read_bytes() == root


def test_snapshot_readme_has_the_standard_sections():
    text = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    for heading in ("## What was built", "## How to open or run it", "## What I learned", "## Not verified yet"):
        assert heading in text, heading
    assert "Documented, not executed" in text or "documented, not executed" in text
    assert "was not run" in text  # the Java build
    for name in MODELS + TOOLS:
        assert name in text, name


def test_the_root_tests_do_not_collect_the_snapshot_tests():
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    assert 'testpaths = ["tests"]' in pyproject
    assert not list(Path("tests").rglob("test_security_settings.py"))


def test_no_secrets_or_caches_in_the_snapshot():
    names = {p.name for p in SNAPSHOT.rglob("*")}
    assert not names & {".env", "__pycache__", ".pytest_cache", "target"}
    assert not [p for p in SNAPSHOT.rglob("*") if p.name.endswith(".egg-info")]


def test_no_example_settings_file_holds_a_value_for_a_secret():
    secret = re.compile(r"^(?:#\s*)?[A-Z0-9_]*(?:PASSWORD|SECRET|TOKEN)(?:_FILE)?=(.+)$")
    for path in list(Path(".").glob("**/.env.example")):
        if "node_modules" in path.parts:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            found = secret.match(line.strip())
            assert not found or not found.group(1).strip(), (path, line)


def test_the_default_paths_of_the_validator_include_the_snapshot_folder():
    from validate_bpmn import default_files

    for name in MODELS:
        assert Path("bpmn") / name in default_files()
        assert SNAPSHOT / name in default_files()


def test_the_snapshot_runs_its_own_tests_with_the_snapshot_settings():
    config = (SNAPSHOT / "pytest.ini").read_text(encoding="utf-8")
    assert "pythonpath = ." in config and "testpaths = tests" in config


def test_every_model_in_the_repo_still_passes_the_validator():
    from validate_bpmn import default_files, validate_bpmn

    files = default_files()
    assert len(files) >= 20
    for path in files:
        assert validate_bpmn(path.read_text(encoding="utf-8")) == [], path


def test_the_ci_workflow_runs_the_day_27_python_snapshot():
    ci = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "working-directory: Day-27/python" in ci
