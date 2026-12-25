"""Day 29: the notes, the progress records, the CI file and the Day-29 snapshot hold together."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

DOC = Path("docs/day29_production_deployment.md")
SNAPSHOT = Path("Day-29")
DEPLOY = Path("deploy")
NOT_COPIED = {"__pycache__", ".pytest_cache", ".venv", ".env", ".idea"}
CHART_VERSION, CAMUNDA_VERSION = "15.5.1", "8.10.15"


def _collected(path: str) -> int:
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", path],
                         capture_output=True, text=True).stdout
    return int(re.search(r"(\d+) tests? collected", out).group(1))


def _files(root: Path) -> dict[str, Path]:
    return {str(p.relative_to(root)): p for p in sorted(root.rglob("*"))
            if p.is_file() and not (set(p.relative_to(root).parts) & NOT_COPIED) and p.suffix not in (".pyc",)}


def test_the_notes_say_what_was_read_checked_and_not_verified():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("docs version 8.10", "2026-12-26", "Nothing was applied to a cluster", "Not verified", "Sources",
                   "documented, not executed", "are mine, not measurements", "my assumptions", "Mutation check", "helm template",
                   "no text is copied from the pages", "through Firecrawl", "not measurements", "Retain",
                   "`CompleteJob` and `FailJob` are always accepted", "Follow-up to day 28", "What the orchestration namespace must allow"):
        assert needle in text or needle.lower() in text.lower(), needle
    for page in ("self-managed/deployment/docker", "helm/install/production", "topology/orchestration-release", "upgrade/helm/890-to-8100",
                 "reference-architecture/kubernetes", "architecture/sizing-your-environment", "architecture/sizing-self-managed",
                 "development/writing-good-workers", "concepts/job-workers", "zeebe/operations/cluster-scaling", "technical-concepts/partitions",
                 "zeebe/operations/backpressure", "helm.camunda.io/camunda-platform/version-matrix", "kubernetes.io/docs/concepts/security/pod-security-standards"):
        assert page in text, page


def test_the_notes_name_every_deployed_object_and_setting():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("order-services", "order-app", "order-worker", "default-deny-all", "restricted", "REPLACE_WITH_BUILD_TAG", "Recreate",
                   "StatefulSet", "CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS", "CAMUNDA_CLIENT_DEPLOYMENT_ENABLED", "camunda-zeebe-gateway",
                   "8080", "26500", "26501", "26502", "9600", "pod disruption budget", "orchestration.partitionCount", "SPRING_CONFIG_IMPORT",
                   "tools/validate_deploy.py", "tools/size_deployment.py", "--require-schema", "docker compose config", "kubernetes-validate",
                   "deploy-config", "helm-template", "allowed to fail", "RESOURCE_EXHAUSTED",
                   "maxJobsActive < threads x (job timeout / average handler duration)", CHART_VERSION, CAMUNDA_VERSION):
        assert needle in text, needle
    for name in ("python/order-app.yaml", "java/order-worker.yaml", "orchestration-values.yaml", "deploy/compose/"):
        assert name in text, name
    for path in (DEPLOY / "kubernetes/order-services/python/order-app.yaml", DEPLOY / "kubernetes/order-services/java/order-worker.yaml",
                 DEPLOY / "kubernetes/camunda/orchestration-values.yaml", DEPLOY / "compose/compose.yaml"):
        assert path.exists(), path


def test_the_figures_in_the_notes_are_filled_in():
    text = DOC.read_text(encoding="utf-8")
    assert not re.search(r"@@[A-Z]+@@", text) and not re.search(r"__[A-Z]+__", text) and "{{" not in text


def test_the_numbers_in_the_notes_are_the_real_ones():
    import size_deployment as sd
    import validate_deploy as vd

    text = DOC.read_text(encoding="utf-8")
    problems, counts = vd.validate(DEPLOY, require_schema=vd.kubernetes_validate is not None)
    assert problems == []
    line = "ok: " + ", ".join(f"{n} {what}" for what, n in counts.items())
    if vd.kubernetes_validate is not None:
        assert line in text
    else:
        assert line.rsplit(", ", 1)[0] in text
    report = sd.report(sd.SCENARIO, sd.find_model())
    load, parts, disk, memory = report["load"], report["partitions"], report["disk_per_broker"], report["memory"]
    assert (f"{load['instances_per_second']:.2f} orders/s and {load['tasks_per_second']:.2f} tasks/s" in text
            and f"{load['instances_per_second_buffered']:.2f} orders/s and {load['tasks_per_second_buffered']:.2f} tasks/s" in text)
    assert f"{parts['total_payload_bytes'] / sd.GIB:.2f} GiB" in text and f"{parts['rounded_to_replication_factor']}, which is also the baseline" in text
    assert f"{disk['needed_bytes'] / sd.GIB:.2f} GiB by the page's formula" in text
    assert f"{memory['rocksdb_bytes'] / sd.MIB:.0f} MiB" in text and f"{memory['per_partition_bytes'] / sd.MIB:.0f} MiB each" in text
    assert f"{memory['max_replicas_at_floor']} replicas per broker" in text
    peak = {w["job_type"]: w for w in report["workers_at_peak"]}
    buffered = {w["job_type"]: w for w in report["workers_at_buffered_peak"]}
    assert f"payment holds {peak['process-payment']['in_flight']:.2f} jobs, validation {peak['validate-customer']['in_flight']:.2f}" in text
    assert f"{buffered['process-payment']['in_flight']:.1f} jobs at once" in text
    assert f"({peak['process-payment']['java_threads_needed_all_types']:.2f} busy)" in text
    assert f"about {buffered['process-payment']['java_threads_needed_all_types']:.0f} busy handlers" in text
    deploy_count = _collected("tests/test_day29_deploy.py")
    sizing_count = _collected("tests/test_day29_sizing.py")
    repo_count = _collected("tests/test_day29_repo.py")
    assert f"{deploy_count} tests in `tests/test_day29_deploy.py`" in text
    assert f"{sizing_count} in `tests/test_day29_sizing.py`" in text
    assert f"{repo_count} more in `tests/test_day29_repo.py`" in text
    assert f"The first two groups, {deploy_count + sizing_count} tests, run unchanged from inside the `Day-29` folder" in text
    assert f"{deploy_count + sizing_count} tests" in (SNAPSHOT / "README.md").read_text(encoding="utf-8")


def test_the_page_arithmetic_quoted_in_the_notes_is_what_the_tests_reproduce():
    text = DOC.read_text(encoding="utf-8")
    for needle in ("5.2083 is shown as 5.20", "104.1666 as 104.16", "1.157 is shown as 1.16", "30 threads, 1.8 s and 0.3 s, gives 180"):
        assert needle in text, needle
    assert 5.2083 < 150_000 / (8 * 3600) < 5.2084 and 100_000 / 86_400 == pytest.approx(1.157, abs=1e-3)


def test_readme_marks_day_29_done_and_links_the_notes():
    readme = Path("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| 29 |"))
    assert row.endswith("| done |") and "docs/day29_production_deployment.md" in row
    before_table = readme.split("## Progress")[0]
    assert "docs/day29_production_deployment.md" in before_table and "tools/validate_deploy.py" in before_table
    assert "tools/size_deployment.py" in before_table and "Nothing was run against a cluster" in before_table
    assert "kubernetes-validate" in before_table
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        if not target.startswith("http"):
            assert Path(target).exists(), target


def test_progress_records_day_29_once_and_in_order():
    progress = json.loads(Path("progress.json").read_text(encoding="utf-8"))
    days = [e["day"] for e in progress["completed"]]
    assert days == sorted(days) and days.count(29) == 1
    entry = next(e for e in progress["completed"] if e["day"] == 29)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]) and entry["feature"]
    previous = next(e for e in progress["completed"] if e["day"] == 28)
    assert entry["date"] > previous["date"]  # one day per run


def test_the_snapshot_deploy_folder_is_the_cumulative_one_file_for_file():
    root, copy = _files(DEPLOY), _files(SNAPSHOT / "deploy")
    assert sorted(root) == sorted(copy), set(root) ^ set(copy)
    for name, path in root.items():
        assert copy[name].read_bytes() == path.read_bytes(), name


@pytest.mark.parametrize(("copy", "original"), [
    ("validate_deploy.py", "tools/validate_deploy.py"),
    ("size_deployment.py", "tools/size_deployment.py"),
    ("day14_order_fulfillment.bpmn", "bpmn/day14_order_fulfillment.bpmn"),
    ("tests/test_day29_deploy.py", "tests/test_day29_deploy.py"),
    ("tests/test_day29_sizing.py", "tests/test_day29_sizing.py"),
])
def test_the_snapshot_files_are_the_cumulative_ones(copy, original):
    assert (SNAPSHOT / copy).read_bytes() == Path(original).read_bytes(), copy


def test_the_notes_live_once_in_docs_and_the_snapshot_readme_links_to_them():
    assert not (SNAPSHOT / DOC.name).exists()
    readme = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    assert f"../docs/{DOC.name}" in readme
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        assert (SNAPSHOT / target).exists(), target


def test_the_snapshot_holds_only_what_the_day_made():
    names = {str(p.relative_to(SNAPSHOT)) for p in SNAPSHOT.rglob("*") if p.is_file()}
    assert not [n for n in names if n.startswith(("java/", "python/", "monitoring/"))]
    assert {"README.md", "pytest.ini", "validate_deploy.py", "size_deployment.py", "day14_order_fulfillment.bpmn",
            "tests/test_day29_deploy.py", "tests/test_day29_sizing.py", "deploy/compose/compose.yaml",
            "deploy/kubernetes/camunda/orchestration-values.yaml"} <= names


def test_snapshot_readme_has_the_standard_sections():
    text = (SNAPSHOT / "README.md").read_text(encoding="utf-8")
    for heading in ("## What was built", "## How to open or run it", "## What I learned", "## Not verified yet"):
        assert heading in text, heading
    assert "Nothing here was run against a live Camunda cluster" in text and "**Not run**" in text
    for name in ("validate_deploy.py", "size_deployment.py", "day14_order_fulfillment.bpmn", "deploy/kubernetes/order-services/",
                 "deploy/kubernetes/camunda/orchestration-values.yaml", "deploy/compose/", CHART_VERSION, CAMUNDA_VERSION[:4]):
        assert name in text, name


def test_the_snapshot_runs_its_own_tests_with_the_snapshot_settings():
    config = (SNAPSHOT / "pytest.ini").read_text(encoding="utf-8")
    assert "pythonpath = ." in config and "testpaths = tests" in config


def test_the_root_tests_do_not_collect_the_snapshot_tests():
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    assert 'testpaths = ["tests"]' in pyproject
    assert not [p for p in Path("tests").rglob("*") if "Day-29" in p.parts]


def test_no_secrets_or_caches_in_the_snapshot_or_the_deploy_folder():
    for root in (SNAPSHOT, DEPLOY):
        names = {p.name for p in root.rglob("*")}
        assert not names & {".env", "__pycache__", ".pytest_cache", "target", "camunda_client_secret", "payment_api_token"}, root
    assert {p.name for p in (DEPLOY / "compose/secrets").iterdir()} == {".gitignore", "README.md"}


def test_no_manifest_carries_a_secret_object_or_a_literal_credential():
    for path in DEPLOY.rglob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^kind:\s*Secret\b", text, re.M), path
        assert not re.search(r"(?i)(password|secret|token)\s*[:=]\s*['\"]?[A-Za-z0-9+/_-]{16,}", text.replace("existingSecret", "")), path


def test_the_validator_of_the_models_still_includes_the_snapshot_folder():
    from validate_bpmn import default_files

    assert Path("bpmn/day14_order_fulfillment.bpmn") in default_files()
    assert SNAPSHOT / "day14_order_fulfillment.bpmn" in default_files()


def test_the_ci_file_checks_the_deployment_files_and_the_snapshot():
    ci = yaml.safe_load(Path(".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = ci["jobs"]["bpmn-and-python"]["steps"]
    runs = [s.get("run", "") for s in steps]
    assert any("kubernetes-validate" in r and r.startswith("pip install") for r in runs)
    assert any(r.strip() == "python tools/validate_deploy.py --require-schema" for r in runs)
    assert any(s.get("run", "").strip() == "pytest -q" and s.get("working-directory") == "Day-29" for s in steps)
    assert any(s.get("run", "").strip() == "pytest -q" and s.get("working-directory") == "Day-28" for s in steps)


def test_the_ci_expands_the_compose_file_for_both_profiles_with_placeholder_values():
    job = yaml.safe_load(Path(".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]["deploy-config"]
    runs = {s["run"] for s in job["steps"] if "run" in s}
    assert {"docker compose --profile python config --quiet", "docker compose --profile java config --quiet"} <= runs
    assert all(s.get("working-directory") == "deploy/compose" for s in job["steps"] if "run" in s)
    compose = (DEPLOY / "compose/compose.yaml").read_text(encoding="utf-8")
    required = set(re.findall(r"\$\{([A-Z_]+):\?", compose))
    assert required <= set(job["env"]), required - set(job["env"])
    assert all(":latest" not in str(v) for v in job["env"].values())


def test_the_helm_template_job_is_allowed_to_fail_and_pins_the_chart_the_values_name():
    ci_text = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    job = yaml.safe_load(ci_text)["jobs"]["helm-template"]
    assert job["continue-on-error"] is True
    joined = " ".join(" ".join(s.get("run", "").split()) for s in job["steps"])
    assert f"--version {CHART_VERSION}" in joined and "deploy/kubernetes/camunda/orchestration-values.yaml" in joined
    assert "NOT YET RUN" in ci_text
    assert CHART_VERSION in (DEPLOY / "kubernetes/camunda/orchestration-values.yaml").read_text(encoding="utf-8")


def test_every_python_setting_of_the_manifests_is_one_the_application_reads():
    source = "\n".join(p.read_text(encoding="utf-8") for p in Path("python/src/camunda30").glob("*.py"))
    config = next(d for d in yaml.safe_load_all((DEPLOY / "kubernetes/order-services/python/order-app.yaml").read_text(encoding="utf-8"))
                  if d["kind"] == "ConfigMap")["data"]
    for name in config:
        if name.startswith("ORDER_APP_"):  # built from PREFIX + the rest in app_settings.py
            assert f'PREFIX + "{name[len("ORDER_APP_"):]}"' in source or name in source, name
        elif name.endswith("_FILE"):
            assert name in source or f'"{name[:-5]}"' in source, name
        else:
            assert name in source, name


def test_the_sizing_assumptions_are_the_worker_settings_the_applications_ship():
    import size_deployment as sd

    java = yaml.safe_load(Path("java/src/main/resources/application.yaml").read_text(encoding="utf-8"))["camunda"]["client"]
    assert java["execution-threads"] == sd.JAVA_EXECUTION_THREADS
    for job_type, w in sd.WORKERS.items():
        override = java["worker"]["override"][job_type]
        assert override["max-jobs-active"] == w["java_max_jobs"], job_type
        assert override["timeout"] == f"PT{w['timeout']}S", job_type
    pytest.importorskip("camunda30.app_settings")
    from camunda30.app_settings import DEFAULT_LIMITS

    for job_type, w in sd.WORKERS.items():
        assert DEFAULT_LIMITS[job_type].max_jobs == w["python_max_jobs"], job_type
        assert DEFAULT_LIMITS[job_type].job_timeout_seconds == w["timeout"], job_type


def test_the_manifests_use_the_user_and_volume_the_dockerfiles_set():
    python = Path("python/Dockerfile").read_text(encoding="utf-8")
    java = Path("java/Dockerfile").read_text(encoding="utf-8")
    assert "USER 10001:10001" in python and "install -d -o 10001 -g 10001 /data" in python
    assert "USER 10001:10001" in java and "MaxRAMPercentage=75" in java
    for path in (DEPLOY / "kubernetes/order-services/python/order-app.yaml", DEPLOY / "kubernetes/order-services/java/order-worker.yaml"):
        assert "runAsUser: 10001" in path.read_text(encoding="utf-8")
    assert 'user: "10001:10001"' in (DEPLOY / "compose/compose.yaml").read_text(encoding="utf-8")


def test_the_model_of_the_sizing_has_the_three_job_types_the_manifests_serve():
    import size_deployment as sd

    assert set(sd.service_tasks(Path("bpmn/day14_order_fulfillment.bpmn"))) == {"validate-customer", "reserve-inventory", "process-payment"}
