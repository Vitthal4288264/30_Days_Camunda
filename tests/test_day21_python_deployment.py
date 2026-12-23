"""Day 21: the files that deploy the Python order application hold together, and the doc and the Day-21 snapshot are in
place.

Nothing here runs Docker or imports the Camunda SDK. Whether the image works, and whether the application works on an
engine, is for the "python-docker" and "python-integration" jobs of GitHub Actions to say.
"""

import json
import re
from pathlib import Path

import pytest

from validate_bpmn import default_files

PROJECT = Path("python")
DOC = Path("docs/day21_python_testing_and_deployment.md")
SNAPSHOT = Path("Day-21")
CI = Path(".github/workflows/ci.yml")
DOCKERFILE = PROJECT / "Dockerfile"
COMPOSE = PROJECT / "compose.yaml"


def _instructions(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def _job(name: str) -> str:
    text = CI.read_text(encoding="utf-8")
    block = text[text.index(f"\n  {name}:\n") + 1:]
    following = re.search(r"\n  (#|[a-z-]+:\n)", block)
    return block[: following.start()] if following else block


def test_the_image_runs_the_application_as_a_numeric_user_as_process_one():
    lines = _instructions(DOCKERFILE)
    assert 'ENTRYPOINT ["camunda30-order-app"]' in lines
    assert "USER 10001:10001" in lines
    assert len([line for line in lines if line.startswith("FROM python:3.13-slim")]) == 2
    assert not any(line.startswith(("ENV CAMUNDA", "ENV PAYMENT", "ARG ")) for line in lines), "no settings in the image"


def test_secrets_and_local_data_stay_out_of_the_build_context():
    ignored = (PROJECT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for pattern in (".env", ".env.*", "*.db", "secrets/", "tests/", ".venv/"):
        assert pattern in ignored, pattern


def test_the_container_gets_longer_to_stop_than_the_application_drains():
    drain = int(re.search(r"DEFAULT_DRAIN_SECONDS = (\d+)", (PROJECT / "src/camunda30/app_settings.py").read_text(encoding="utf-8")).group(1))
    grace = int(re.search(r"stop_grace_period: (\d+)s", COMPOSE.read_text(encoding="utf-8")).group(1))
    assert grace >= drain + 5
    assert f"--time {grace}" in _job("python-docker") and f"--time {grace}" in DOCKERFILE.read_text(encoding="utf-8")


def test_the_compose_file_joins_the_network_of_the_quickstart_and_mounts_the_stub():
    yaml = pytest.importorskip("yaml")
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    assert compose["networks"]["default"] == {"name": "camunda", "external": True}
    app = compose["services"]["order-app"]
    assert app["environment"]["CAMUNDA_REST_ADDRESS"] == "http://orchestration:8080"
    assert app["user"] == "10001:10001" and app["read_only"] is True
    assert app["environment"]["INVENTORY_DB"].startswith("/data/") and app["volumes"] == ["stock:/data"]
    source = compose["services"]["payment-stub"]["volumes"][0].split(":")[0]
    assert (PROJECT / source).read_bytes() == Path("tools/payment_stub.py").read_bytes()


def test_ci_builds_the_image_and_runs_the_engine_tests_without_skips():
    image = _job("python-docker")
    assert "docker build --tag order-app:ci python" in image and "10001" in image
    engine = _job("python-integration")
    assert "docker-compose-8.10.zip" in engine and "CAMUNDA_VERSION=8.10.13" in engine
    assert "--file python/compose.yaml" in engine and "pytest -m integration" in engine
    assert "if grep -q SKIPPED" in engine
    assert "working-directory: Day-21" in _job("python-client")


def test_the_engine_tests_are_opt_in_and_the_marker_is_registered():
    test = (PROJECT / "tests/test_deployed_app.py").read_text(encoding="utf-8")
    assert "pytest.mark.skipif(not ADDRESS" in test
    assert '"integration: ' in (PROJECT / "pyproject.toml").read_text(encoding="utf-8")
    assert "INTEGRATION_CAMUNDA_ADDRESS=" in (PROJECT / ".env.example").read_text(encoding="utf-8").splitlines()


def test_the_doc_keeps_its_honest_sections():
    text = DOC.read_text(encoding="utf-8")
    assert "**Verification, plainly:**" in text
    assert "**documented, not executed**" in text
    for heading in ("## What I built", "## How to run it", "## What I learned", "## Questions answered",
                    "## Not covered or not verified", "## Sources"):
        assert heading in text, heading


def test_the_snapshot_is_a_self_contained_project():
    # The files of today are the files of python/, byte for byte.
    today = ("Dockerfile", ".dockerignore", "compose.yaml", "pyproject.toml", ".env.example",
             "tests/test_order_app_mocks.py", "tests/test_deployed_app.py")
    for name in today:
        if name == ".env.example":
            # Day 27 added variables and reworded two comments, so python/ is no longer compared byte for byte:
            # every variable the day 21 file lists must still be listed.
            def listed(path):
                return {line.split("=", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()
                        if re.match(r"^(?:# ?)?[A-Z][A-Z0-9_]*=", line)}
            assert listed(SNAPSHOT / name) <= listed(PROJECT / name), name
            continue
        assert (SNAPSHOT / name).read_bytes() == (PROJECT / name).read_bytes(), name
    carried = ("README.md", "tests/conftest.py", "tests/payment_stub.py", "tests/stub_cluster.py",
               "src/camunda30/order_app.py", "src/camunda30/app_settings.py", "tests/test_order_app.py")
    for name in carried:
        assert (SNAPSHOT / name).is_file(), name
    for model in ("day09_customer_validation.bpmn", "day12_payment_failures.bpmn", "day14_order_fulfillment.bpmn"):
        assert (SNAPSHOT / model).read_bytes() == (Path("bpmn") / model).read_bytes()
    assert SNAPSHOT / "day14_order_fulfillment.bpmn" in default_files()


def test_progress_and_readme_record_day_21():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    entry = next(e for e in progress["completed"] if e["day"] == 21)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and "Dockerfile" in entry["feature"]
    row = next(line for line in Path("README.md").read_text(encoding="utf-8").splitlines() if line.startswith("| 21 |"))
    assert "docs/day21_python_testing_and_deployment.md" in row and row.rstrip().endswith("done |")
