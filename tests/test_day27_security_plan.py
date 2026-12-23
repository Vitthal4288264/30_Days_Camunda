"""Day 27: the access model of the order services (tools/camunda_security.py) and the secure settings of both tracks.

Nothing here talks to a Camunda cluster. The paths, bodies and permission names the tool sends are my reading of the
8.10 REST API pages and of the authorizations page listed in docs/day27_security.md. What these tests can prove is that
the tool sends exactly what it was written to send, that the ids it names exist in the models of this repository (the
cluster does not check them), and that the Python and Java settings code follow the same rules.

This file is copied into Day-27/tests unchanged. It finds the models and the two projects either in the repository
layout (bpmn/, python/, java/) or in the flat layout of the Day-27 folder.
"""

import json
import re
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import camunda_security as sec
from camunda_ops import Client, OpsError

HERE = Path(__file__).resolve().parents[1]
BPMN = HERE / "bpmn" if (HERE / "bpmn").is_dir() else HERE
PYTHON_SRC = HERE / "python" / "src" / "camunda30"
JAVA_CONFIG = HERE / "java" / "src" / "main" / "java" / "io" / "github" / "vitthal4288264" / "camunda30" / "config"
NS = {"bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL", "zeebe": "http://camunda.org/schema/zeebe/1.0"}

# What the 8.10 authorizations page lists for PROCESS_DEFINITION and RESOURCE (read 2026-12-24).
PROCESS_DEFINITION_PERMISSIONS = {
    "CANCEL_PROCESS_INSTANCE", "CLAIM_USER_TASK", "COMPLETE_USER_TASK", "CREATE_PROCESS_INSTANCE",
    "DELETE_PROCESS_INSTANCE", "MODIFY_PROCESS_INSTANCE", "READ_PROCESS_DEFINITION", "READ_PROCESS_INSTANCE",
    "READ_USER_TASK", "SUSPEND_PROCESS_INSTANCE", "UPDATE_PROCESS_INSTANCE", "UPDATE_USER_TASK",
}
RESOURCE_PERMISSIONS = {"CREATE", "READ", "DELETE_DRD", "DELETE_FORM", "DELETE_PROCESS", "DELETE_RESOURCE"}


def _processes() -> dict[str, set[str]]:
    """Process id -> the job types its service tasks use, from every model next to this repository's models."""
    found: dict[str, set[str]] = {}
    for path in sorted(BPMN.glob("*.bpmn")):
        root = ET.parse(path).getroot()
        for process in root.findall("bpmn:process", NS):
            found.setdefault(process.get("id"), set()).update(
                el.get("type") for el in process.iter("{%s}taskDefinition" % NS["zeebe"]))
    return found


def _constant(path: Path, name: str) -> str:
    return re.search(rf'^{name} = "([^"]+)"', path.read_text(encoding="utf-8"), re.MULTILINE).group(1)


class RecordingClient:
    """Stands in for camunda_ops.Client: records the calls and can fail on one of them."""

    def __init__(self, fail_on: int | None = None):
        self.calls: list[tuple[str, str, object]] = []
        self.fail_on = fail_on

    def call(self, method, path, payload=None, **_):
        self.calls.append((method, path, payload))
        if self.fail_on is not None and len(self.calls) == self.fail_on:
            raise OpsError(f"{method} {path} -> HTTP 403 Forbidden")
        return None


# ---- the roles ---------------------------------------------------------------------------------------------------


def test_every_grant_uses_names_the_docs_list_and_the_right_resource_table():
    for role in sec.ROLES:
        assert role.grants, role.role_id
        for grant in role.grants:
            assert grant.resource_type in sec.RESOURCE_TYPES
            assert set(grant.permissions) <= sec.PERMISSION_TYPES
            if grant.resource_type == "PROCESS_DEFINITION":
                assert set(grant.permissions) <= PROCESS_DEFINITION_PERMISSIONS, (role.role_id, grant)
            if grant.resource_type == "RESOURCE":
                assert set(grant.permissions) <= RESOURCE_PERMISSIONS and grant.resource_id == "*"


def test_the_role_ids_are_unique_and_pass_the_tools_own_rule():
    ids = [role.role_id for role in sec.ROLES]
    assert len(ids) == len(set(ids)) == 4
    assert all(sec.ROLE_ID.fullmatch(i) for i in ids)
    assert set(sec.ROLES_BY_ID) == set(ids)


def test_every_process_a_role_names_is_a_process_of_the_models():
    """The cluster would accept a typo (8.10: it does not validate the resource of an authorization); this does not."""
    known = set(_processes())
    assert sec.unknown_processes(list(sec.ROLES), known) == []
    typo = sec.Role("order-typo", "Typo", "x", (sec.Grant("PROCESS_DEFINITION", "order-fulfilment", ("CREATE_PROCESS_INSTANCE",), "x"),))
    assert sec.unknown_processes([typo], known) == ["order-fulfilment"]


def test_the_tool_finds_the_same_process_ids_as_this_test():
    assert sec.process_ids() >= set(_processes()) and set(_processes())


def test_the_worker_role_covers_the_processes_the_order_workers_serve():
    """Jobs of a process the worker has no UPDATE_PROCESS_INSTANCE on are never handed to it (activation filters)."""
    served = {_constant(PYTHON_SRC / f, "JOB_TYPE") for f in ("customer_validation_worker.py", "order_workers.py", "payment_worker.py")}
    assert served == {"validate-customer", "reserve-inventory", "process-payment"}
    processes = _processes()
    for process in sec.WORKER_PROCESSES:
        assert process in processes
    # every job type the workers serve is used by a process the role covers ...
    covered = set().union(*(processes[p] for p in sec.WORKER_PROCESSES))
    assert served <= covered
    # ... and the role does not name a process whose jobs these workers do not work at all
    for process in sec.WORKER_PROCESSES:
        assert processes[process] & served, process
    role = sec.ROLES_BY_ID["order-worker"]
    assert {g.resource_id for g in role.grants} == set(sec.WORKER_PROCESSES)
    assert all(g.permissions == ("UPDATE_PROCESS_INSTANCE",) for g in role.grants)


def test_other_models_with_the_same_job_types_are_not_covered_and_the_notes_say_so():
    """The authorization belongs to the process, not to the job type: a second process with the same job types is a second grant."""
    served = {"validate-customer", "reserve-inventory", "process-payment"}
    uncovered = {p for p, types in _processes().items() if types & served and p not in sec.WORKER_PROCESSES}
    assert "order-with-cancellation" in uncovered  # day 26 reuses process-payment and reserve-inventory
    notes = (HERE / "docs" / "day27_security.md") if (HERE / "docs").is_dir() else None
    if notes is not None:
        text = notes.read_text(encoding="utf-8")
        for process in sorted(uncovered):
            assert f"`{process}`" in text, process


def test_the_api_role_matches_the_process_the_python_api_starts():
    assert _constant(PYTHON_SRC / "api.py", "PROCESS_ID") in sec.API_PROCESSES
    role = sec.ROLES_BY_ID["order-api"]
    assert [(g.resource_type, g.resource_id, g.permissions) for g in role.grants] == [
        ("PROCESS_DEFINITION", "customer-validation", ("CREATE_PROCESS_INSTANCE",))]


def test_the_operator_role_matches_what_the_cancel_script_does():
    import cancel_order

    start = {cancel_order.ORDER_PROCESS, cancel_order.REFUND_PROCESS}
    assert set(sec.OPERATOR_START) == start
    role = sec.ROLES_BY_ID["order-operator"]
    permissions = {(g.resource_id, p) for g in role.grants for p in g.permissions}
    assert permissions == {("order-with-cancellation", "CREATE_PROCESS_INSTANCE"), ("payment-refund", "CREATE_PROCESS_INSTANCE"),
                           ("order-with-cancellation", "UPDATE_PROCESS_INSTANCE")}
    assert not any("CANCEL_PROCESS_INSTANCE" in g.permissions for g in role.grants)  # terminate stays with an admin


def test_the_deployer_role_is_the_wildcard_create_on_resource_and_nothing_else():
    role = sec.ROLES_BY_ID["order-deployer"]
    assert [(g.resource_type, g.resource_id, g.permissions) for g in role.grants] == [("RESOURCE", "*", ("CREATE",))]
    assert "run new code" in role.description


def test_a_grant_refuses_what_the_docs_do_not_allow():
    with pytest.raises(ValueError):
        sec.Grant("PROCESS_DEFINITIONS", "x", ("CREATE_PROCESS_INSTANCE",), "x")
    with pytest.raises(ValueError):
        sec.Grant("PROCESS_DEFINITION", "x", ("CREATE_INSTANCE",), "x")
    with pytest.raises(ValueError):
        sec.Grant("PROCESS_DEFINITION", "x", (), "x")
    with pytest.raises(ValueError):
        sec.Grant("PROCESS_DEFINITION", " x", ("CREATE_PROCESS_INSTANCE",), "x")
    with pytest.raises(ValueError, match="CREATE on RESOURCE"):
        sec.Grant("RESOURCE", "order-fulfillment", ("CREATE",), "x")
    with pytest.raises(ValueError):
        sec.Role("Bad Id", "x", "x", ())


# ---- the requests ------------------------------------------------------------------------------------------------


def test_apply_builds_tenant_roles_authorizations_and_assignments_in_that_order():
    requests = sec.requests_for([("order-worker", "orders-worker"), ("order-api", "orders-api")], tenant="acme")
    kinds = [(m, re.sub(r"/[^/]+(?=/clients)", "/{id}", p)) for m, p, _ in requests]
    assert kinds == [
        ("POST", "/tenants"), ("POST", "/roles"), ("POST", "/roles"),
        ("POST", "/authorizations"), ("POST", "/authorizations"), ("POST", "/authorizations"),
        ("PUT", "/roles/{id}/clients/orders-worker"), ("PUT", "/roles/{id}/clients/orders-api"),
        ("PUT", "/tenants/{id}/clients/orders-api"), ("PUT", "/tenants/{id}/clients/orders-worker"),
    ]


def test_the_bodies_have_exactly_the_documented_fields():
    requests = sec.requests_for([("order-worker", "orders-worker")], tenant="acme", tenant_name="ACME Corp")
    by_path = {}
    for method, path, body in requests:
        by_path.setdefault(path, []).append(body)
    assert by_path["/tenants"] == [{"tenantId": "acme", "name": "ACME Corp", "description": "created by tools/camunda_security.py"}]
    assert by_path["/roles"][0].keys() == {"roleId", "name", "description"}
    for body in by_path["/authorizations"]:
        assert body.keys() == {"ownerId", "ownerType", "resourceType", "resourceId", "permissionTypes"}
        assert body["ownerType"] == "ROLE" and body["ownerId"] == "order-worker"
        assert isinstance(body["permissionTypes"], list) and body["permissionTypes"] == ["UPDATE_PROCESS_INSTANCE"]
    assert by_path["/roles/order-worker/clients/orders-worker"] == [None]


def test_only_the_roles_that_were_assigned_are_created():
    requests = sec.requests_for([("order-api", "orders-api")])
    assert [b["roleId"] for m, p, b in requests if p == "/roles"] == ["order-api"]
    assert not any(b and b.get("ownerId") == "order-deployer" for _, _, b in requests)
    assert not any(p.startswith("/tenants") for _, p, _ in requests)


def test_a_client_with_two_roles_joins_the_tenant_once():
    requests = sec.requests_for([("order-worker", "svc"), ("order-api", "svc")], tenant="acme")
    assert [p for _, p, _ in requests if p.startswith("/tenants/")] == ["/tenants/acme/clients/svc"]


@pytest.mark.parametrize("text", ["", "order-worker", "order-worker=", "nobody=client", "order-worker=a b", "order-worker=a/b",
                                  "order-worker=" + "x" * 129, "order-worker=a?b=c", "order-worker=%2e%2e"])
def test_a_bad_assignment_is_refused_before_anything_is_built(text):
    with pytest.raises(OpsError):
        sec.parse_assignment(text)


def test_nothing_to_do_and_double_assignments_are_refused():
    with pytest.raises(OpsError, match="at least one"):
        sec.requests_for([])
    with pytest.raises(OpsError, match="twice"):
        sec.requests_for([("order-api", "x"), ("order-api", "x")])


@pytest.mark.parametrize("tenant,ok", [("acme", True), ("a" * 31, True), ("a" * 32, False), ("", False), ("<default>", False),
                                       ("a b", False), ("acme/../x", False), ("a.b-c_d", True), ("ac\nme", False)])
def test_the_tenant_id_follows_the_8_10_rule(tenant, ok):
    if ok:
        assert sec.requests_for([("order-api", "x")], tenant=tenant)[0][2]["tenantId"] == tenant
    else:
        with pytest.raises(OpsError, match="tenant id"):
            sec.requests_for([("order-api", "x")], tenant=tenant)


# ---- the commands ------------------------------------------------------------------------------------------------


def test_plan_prints_every_role_and_sends_nothing(capsys):
    assert sec.main(["plan"], env={}) == 0
    out = capsys.readouterr().out
    for role in sec.ROLES:
        assert role.role_id in out
    assert "UPDATE_PROCESS_INSTANCE" in out and "RESOURCE *: CREATE" in out


def test_plan_as_json_is_valid_and_complete(capsys):
    assert sec.main(["plan", "--json"], env={}) == 0
    data = json.loads(capsys.readouterr().out)
    assert [r["roleId"] for r in data] == [r.role_id for r in sec.ROLES]
    assert all(g["resourceType"] and g["permissionTypes"] for r in data for g in r["grants"])


def test_a_dry_run_shows_the_requests_and_needs_no_cluster_and_no_confirmation(capsys):
    client = RecordingClient()
    code = sec.main(["apply", "--assign", "order-worker=orders-worker", "--dry-run"], env={"CAMUNDA_REST_URL": "http://localhost:8080/v2"}, client=client)
    out = capsys.readouterr().out
    assert code == 0 and client.calls == []
    assert out.startswith("dry run, nothing sent. 4 requests:")
    assert "POST http://localhost:8080/v2/roles" in out


def test_apply_without_yes_sends_nothing_and_says_why(capsys):
    client = RecordingClient()
    code = sec.main(["apply", "--assign", "order-worker=orders-worker"], env={}, client=client)
    assert code == 1 and client.calls == []
    assert "--yes" in capsys.readouterr().err


def test_apply_with_yes_sends_every_request_in_order(capsys):
    client = RecordingClient()
    expected = sec.requests_for([("order-worker", "w")], tenant="acme")
    assert sec.main(["apply", "--assign", "order-worker=w", "--tenant", "acme", "--yes"], env={}, client=client) == 0
    assert client.calls == expected
    assert f"ok, {len(expected)} requests sent" in capsys.readouterr().out


def test_apply_stops_at_the_first_failure_and_says_how_far_it_got(capsys):
    client = RecordingClient(fail_on=3)
    code = sec.main(["apply", "--assign", "order-worker=w", "--yes"], env={}, client=client)
    err = capsys.readouterr().err
    assert code == 1 and len(client.calls) == 3
    assert "stopped at request 3 of 4" in err and "the first 2 went through" in err and "Nothing was undone" in err


def test_a_token_never_reaches_the_output(capsys):
    client = RecordingClient(fail_on=1)
    env = {"CAMUNDA_ACCESS_TOKEN": "SECRET-TOKEN-VALUE", "CAMUNDA_USERNAME": "u", "CAMUNDA_PASSWORD": "SECRET-PASSWORD"}
    sec.main(["apply", "--assign", "order-worker=w", "--yes"], env=env, client=client)
    sec.main(["apply", "--assign", "order-worker=w", "--dry-run"], env=env)
    captured = capsys.readouterr()
    assert "SECRET" not in captured.out + captured.err


def test_the_process_ids_are_checked_unless_the_check_is_skipped(monkeypatch, capsys):
    monkeypatch.setattr(sec, "process_ids", lambda folders=None: {"something-else"})
    assert sec.main(["apply", "--assign", "order-api=a", "--dry-run"], env={}) == 1
    assert "customer-validation" in capsys.readouterr().err
    assert sec.main(["apply", "--assign", "order-api=a", "--dry-run", "--skip-model-check"], env={}) == 0
    monkeypatch.setattr(sec, "process_ids", lambda folders=None: set())
    assert sec.main(["apply", "--assign", "order-api=a", "--dry-run"], env={}) == 1
    assert "no BPMN models" in capsys.readouterr().err


def test_a_bad_rest_url_is_an_error_not_a_crash(capsys):
    assert sec.main(["apply", "--assign", "order-api=a", "--yes"], env={"CAMUNDA_REST_URL": "ftp://x"}) == 1
    assert "http" in capsys.readouterr().err


def test_the_real_client_sends_the_requests_to_a_stand_in_server():
    """End to end over HTTP on the loopback interface: the paths, the bodies and the empty answers of the assignments."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def _serve(self):
            length = int(self.headers.get("Content-Length") or 0)
            seen.append((self.command, self.path, json.loads(self.rfile.read(length) or b"null")))
            status, body = (201, b'{"authorizationKey": "1"}') if self.path == "/v2/authorizations" else (204, b"")
            if self.command == "POST" and self.path != "/v2/authorizations":
                status, body = 201, b"{}"
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_PUT = _serve

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}/v2"
        assert sec.main(["apply", "--assign", "order-api=orders-api", "--tenant", "acme", "--yes"],
                        env={"CAMUNDA_REST_URL": base}) == 0
    finally:
        server.shutdown()
    assert [(m, p) for m, p, _ in seen] == [
        ("POST", "/v2/tenants"), ("POST", "/v2/roles"), ("POST", "/v2/authorizations"),
        ("PUT", "/v2/roles/order-api/clients/orders-api"), ("PUT", "/v2/tenants/acme/clients/orders-api")]


def test_the_client_class_is_the_one_the_other_tools_use():
    assert sec.Client is Client


# ---- the secure settings of both tracks agree --------------------------------------------------------------------


def test_python_and_java_read_the_same_secret_files_and_variables():
    python = (PYTHON_SRC / "secret_files.py").read_text(encoding="utf-8")
    java = (JAVA_CONFIG / "SecretFiles.java").read_text(encoding="utf-8")
    for name in ("CAMUNDA_BASIC_AUTH_PASSWORD", "CAMUNDA_CLIENT_SECRET"):
        assert f'"{name}"' in python
    assert "EnvironmentSettings.PASSWORD" in java and "EnvironmentSettings.CLIENT_SECRET" in java
    assert 'SUFFIX = "_FILE"' in java and 'SUFFIX = "_FILE"' in python
    assert re.search(r"MAX_SECRET_BYTES\s*=\s*8192", java) and re.search(r"MAX_SECRET_BYTES\s*=\s*8192", python)


def test_python_and_java_use_the_same_tenant_rule_and_the_same_flag():
    py_config = (PYTHON_SRC / "config.py").read_text(encoding="utf-8")
    java_tenants = (JAVA_CONFIG / "TenantSettings.java").read_text(encoding="utf-8")
    java_env = (JAVA_CONFIG / "EnvironmentSettings.java").read_text(encoding="utf-8")
    assert "[A-Za-z0-9._-]{1,31}" in py_config and "[A-Za-z0-9._-]{1,31}" in java_tenants
    assert "<default>" in py_config and "<default>" in java_tenants
    assert "CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS" in py_config and "CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS" in java_env
    # the Java client's own variable names, per its Javadoc and the docs (alpha3 Javadoc, see the notes)
    assert "CAMUNDA_DEFAULT_TENANT_ID" in java_tenants and "CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS" in java_tenants
    assert "CAMUNDA_TENANT_IDS" in py_config


def test_the_example_settings_files_name_every_new_variable_and_hold_no_value():
    for path, names in ((HERE / "python" / ".env.example", ("CAMUNDA_TENANT_IDS", "CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS")),
                        (HERE / "java" / ".env.example", ("CAMUNDA_DEFAULT_TENANT_ID", "CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS",
                                                           "CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS", "CAMUNDA_CLIENT_SECRET_FILE",
                                                           "SPRING_CONFIG_IMPORT"))):
        text = path.read_text(encoding="utf-8")
        for name in names:
            assert name in text, (path, name)
        for line in text.splitlines():
            if re.match(r"^(CAMUNDA_TENANT_IDS|CAMUNDA_DEFAULT_TENANT_ID|CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS|CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS)=", line):
                assert line.endswith("="), line  # an empty example value, never a real one
