"""Day 15: the Python project's packaging and documentation agree with each other, and the day 15 snapshot is in place.

Nothing here imports the Camunda SDK or runs the project's own tests: those need the SDK and run in their own folder
(`cd python && pytest -q`, the "python-client" job of GitHub Actions). This only reads files, so it also runs where
the SDK is not installed. The project's tests are not collected here (testpaths is "tests" only).
"""

import json
import re
import tomllib
from pathlib import Path

PROJECT = Path("python")
PYPROJECT = PROJECT / "pyproject.toml"
CONFIG = PROJECT / "src/camunda30/config.py"
ENV_EXAMPLE = PROJECT / ".env.example"
DOC = Path("docs/day15_python_client.md")
SNAPSHOT = Path("Day-15")
CI = Path(".github/workflows/ci.yml")
README = Path("README.md")
PROGRESS = Path("progress.json")


def _pyproject() -> dict:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))


def _variables_read_by_config() -> set[str]:
    """The variables config.py reads: its module-level name constants, not the SDK keys it only passes on."""
    return set(re.findall(r'^[A-Z_]+ = "((?:CAMUNDA|ZEEBE)_[A-Z_]+)"$', CONFIG.read_text(encoding="utf-8"), re.MULTILINE))


def test_the_sdk_is_pinned_exactly_and_to_the_major_that_tracks_8_10():
    project = _pyproject()["project"]
    pins = [d for d in project["dependencies"] if d.startswith("camunda-orchestration-sdk")]
    assert len(pins) == 1
    assert re.fullmatch(r"camunda-orchestration-sdk==10\.\d+\.\d+", pins[0]), pins[0]
    assert project["requires-python"] == ">=3.10"
    assert any(d.startswith("pytest") for d in project["optional-dependencies"]["dev"])
    assert project["scripts"]["camunda30-check"] == "camunda30.connection_check:main"


def test_pytest_in_the_project_finds_the_sources_and_the_stand_in_without_an_install():
    options = _pyproject()["tool"]["pytest"]["ini_options"]
    assert options["testpaths"] == ["tests"]
    assert "src" in options["pythonpath"] and "tests" in options["pythonpath"]


def test_the_doc_names_the_pinned_version():
    pinned = re.search(r"==(10\.\d+\.\d+)", PYPROJECT.read_text(encoding="utf-8")).group(1)
    assert f"camunda-orchestration-sdk=={pinned}" in DOC.read_text(encoding="utf-8")


def test_env_example_lists_every_variable_the_settings_read_and_holds_no_secret():
    read = _variables_read_by_config()
    assert {"CAMUNDA_REST_ADDRESS", "CAMUNDA_AUTH_STRATEGY", "CAMUNDA_CLIENT_SECRET", "CAMUNDA_BASIC_AUTH_PASSWORD"} <= read
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    assignments = {line.split("=", 1)[0]: line.split("=", 1)[1] for line in lines if re.match(r"^[A-Z_]+=", line)}
    # LOAD_ENVFILE is refused by the settings, so the example does not offer it; the other names are all listed.
    expected = read - {"CAMUNDA_LOAD_ENVFILE", "ZEEBE_REST_ADDRESS", "CAMUNDA_CLIENT_AUTH_CLIENTID", "CAMUNDA_CLIENT_AUTH_CLIENTSECRET"}
    # Day 27: the code always sets the disk cache flag for the SDK, so it is not a variable to configure.
    expected -= {"CAMUNDA_TOKEN_DISK_CACHE_DISABLE"}
    assert expected <= set(assignments), expected - set(assignments)
    for name in ("CAMUNDA_BASIC_AUTH_USERNAME", "CAMUNDA_BASIC_AUTH_PASSWORD", "CAMUNDA_CLIENT_ID", "CAMUNDA_CLIENT_SECRET"):
        assert assignments[name] == "", f"{name} must be empty in the example"


def test_the_doc_covers_every_variable_the_settings_read():
    text = DOC.read_text(encoding="utf-8")
    later = Path("docs/day27_security.md").read_text(encoding="utf-8")  # names that came with day 27 are described there
    for name in sorted(_variables_read_by_config()):
        if name in ("CAMUNDA_TENANT_IDS", "CAMUNDA_TOKEN_DISK_CACHE_DISABLE"):
            assert f"`{name}`" in later, f"{name} is read by config.py but not described in the day 27 doc"
            continue
        assert f"`{name}`" in text, f"{name} is read by config.py but not described in the day 15 doc"


def test_the_doc_keeps_its_honest_sections():
    text = DOC.read_text(encoding="utf-8")
    assert "**Verification, plainly:**" in text
    assert "Nothing was run against a Camunda cluster" in text
    for heading in ("## What I built", "## What I learned", "## Questions answered", "## Not covered or not verified", "## Sources"):
        assert heading in text, heading
    assert "https://docs.camunda.io/docs/apis-tools/python-sdk/" in text


def test_the_snapshot_is_a_self_contained_project():
    for name in ("README.md", "pyproject.toml", ".env.example", "day15_python_client.md",
                 "src/camunda30/config.py", "src/camunda30/client_factory.py", "src/camunda30/connection_check.py",
                 "tests/conftest.py", "tests/stub_cluster.py", "tests/test_config.py",
                 "tests/test_client_factory.py", "tests/test_connection_check.py"):
        assert (SNAPSHOT / name).is_file(), name
    assert (SNAPSHOT / "day15_python_client.md").read_text(encoding="utf-8") == DOC.read_text(encoding="utf-8")


def test_no_private_key_and_no_env_file_is_committed_in_the_project():
    for path in list(PROJECT.rglob("*")) + list(SNAPSHOT.rglob("*")):
        if path.is_file() and (path.suffix in {".py", ".toml", ".md", ".example"} or path.name == ".env.example"):
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", text), path
    assert not (PROJECT / ".env").exists() and not (SNAPSHOT / ".env").exists()


def test_ci_runs_the_project_tests_on_the_minimum_and_a_current_python():
    ci = CI.read_text(encoding="utf-8")
    assert "python-client:" in ci
    job = ci.split("python-client:", 1)[1]
    assert '"3.10"' in job and "pip install -e" in job and "working-directory: python" in job


def test_progress_and_readme_record_day_15():
    progress = json.loads(PROGRESS.read_text(encoding="utf-8"))
    entry = next(e for e in progress["completed"] if e["day"] == 15)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and "Python" in entry["feature"]
    row = next(line for line in README.read_text(encoding="utf-8").splitlines() if line.startswith("| 15 |"))
    assert "docs/day15_python_client.md" in row and row.rstrip().endswith("done |")
