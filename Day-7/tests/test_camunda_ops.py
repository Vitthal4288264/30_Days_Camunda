"""tools/camunda_ops.py against a fake HTTP server on 127.0.0.1.

These tests check what the script sends and how it treats the answers. They say nothing about how a real Camunda
cluster answers: the paths and bodies expected here are my reading of the 8.10 REST API pages listed in
docs/day07_deploy_and_troubleshoot.md.
"""

import base64
import email
import json
import threading
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import camunda_ops as ops


class FakeCluster:
    """Records every request and answers from a queue; an empty queue answers 200 with {"items": [], "jobs": []}."""

    def __init__(self):
        self.requests: list[dict] = []
        self.answers: list[tuple[int, bytes, dict]] = []
        cluster = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                length = int(self.headers.get("Content-Length") or 0)
                cluster.requests.append({
                    "method": self.command, "path": self.path, "headers": dict(self.headers),
                    "body": self.rfile.read(length),
                })
                if cluster.answers:
                    status, body, headers = cluster.answers.pop(0)
                else:
                    status, body, headers = 200, b'{"items": [], "jobs": []}', {}
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_PATCH = _serve

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v2"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def answer(self, status: int, body: object = None, headers: dict | None = None):
        raw = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode()
        self.answers.append((status, raw, headers or {}))

    def sent(self) -> list[tuple[str, str, object]]:
        return [(r["method"], r["path"], json.loads(r["body"]) if r["body"] else None) for r in self.requests]


@pytest.fixture
def cluster():
    fake = FakeCluster()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def run(cluster, *argv, **env) -> int:
    return ops.main(list(argv), env={"CAMUNDA_REST_URL": cluster.url, **env})


# ---- settings ------------------------------------------------------------------------------------


def test_default_is_the_local_cluster_without_authentication():
    assert ops.settings({}) == ("http://localhost:8080/v2", {})


def test_trailing_slash_is_dropped():
    assert ops.settings({"CAMUNDA_REST_URL": "https://camunda.example/v2/"})[0] == "https://camunda.example/v2"


def test_basic_authentication_from_username_and_password():
    _, headers = ops.settings({"CAMUNDA_USERNAME": "demo", "CAMUNDA_PASSWORD": "s3cret"})
    assert headers == {"Authorization": "Basic " + base64.b64encode(b"demo:s3cret").decode()}


def test_a_token_wins_over_username_and_password():
    env = {"CAMUNDA_ACCESS_TOKEN": "abc", "CAMUNDA_USERNAME": "demo", "CAMUNDA_PASSWORD": "x"}
    assert ops.settings(env)[1] == {"Authorization": "Bearer abc"}


@pytest.mark.parametrize("env", [
    {"CAMUNDA_USERNAME": "demo"}, {"CAMUNDA_PASSWORD": "x"},
    {"CAMUNDA_REST_URL": "localhost:8080/v2"}, {"CAMUNDA_REST_URL": "file:///etc/passwd"},
])
def test_half_set_credentials_and_odd_urls_are_refused(env):
    with pytest.raises(ops.OpsError):
        ops.settings(env)


def test_the_token_is_sent_to_the_cluster(cluster):
    assert run(cluster, "topology", CAMUNDA_ACCESS_TOKEN="abc") == 0
    assert cluster.requests[0]["headers"]["Authorization"] == "Bearer abc"
    assert cluster.sent() == [("GET", "/v2/topology", None)]


def test_no_authorization_header_without_credentials(cluster):
    run(cluster, "topology")
    assert "Authorization" not in cluster.requests[0]["headers"]


# ---- deployment ----------------------------------------------------------------------------------


def test_the_default_model_is_found_next_to_the_script_or_in_bpmn():
    assert ops.default_model().name == "day07_loan_approval_week1.bpmn"
    assert ops.default_model().is_file()


def test_deploy_sends_the_model_as_a_multipart_resources_part(cluster, capsys):
    answer = {"deploymentKey": "1", "deployments": [{"processDefinition": {"processDefinitionVersion": 1}}]}
    cluster.answer(200, answer)
    assert run(cluster, "deploy") == 0
    (request,) = cluster.requests
    assert (request["method"], request["path"]) == ("POST", "/v2/deployments")
    content_type = request["headers"]["Content-Type"]
    assert content_type.startswith("multipart/form-data; boundary=")
    message = email.message_from_bytes(f"Content-Type: {content_type}\r\n\r\n".encode() + request["body"], policy=HTTP)
    (part,) = message.iter_parts()
    assert part.get_param("name", header="content-disposition") == "resources"
    assert part.get_filename() == "day07_loan_approval_week1.bpmn"
    assert part.get_payload(decode=True) == ops.default_model().read_bytes()
    assert json.loads(capsys.readouterr().out) == answer


def test_several_resources_become_several_parts_of_one_deployment(tmp_path):
    first, second = tmp_path / "a.form", tmp_path / "b.form"
    first.write_text("{}"), second.write_text("{}")
    content_type, body = ops.multipart(ops.checked_resources([first, second]), boundary="XYZ")
    assert content_type == "multipart/form-data; boundary=XYZ"
    assert body.count(b'name="resources"') == 2
    assert body.endswith(b"--XYZ--\r\n")


def test_a_model_the_validator_rejects_is_not_sent(cluster, tmp_path, capsys):
    broken = tmp_path / "broken.bpmn"
    broken.write_text("<not-bpmn/>")
    assert run(cluster, "deploy", str(broken)) == 1
    assert cluster.requests == []
    assert "failed validation" in capsys.readouterr().err


def test_a_missing_file_is_reported(cluster, tmp_path, capsys):
    assert run(cluster, "deploy", str(tmp_path / "nope.bpmn")) == 1
    assert "no such file" in capsys.readouterr().err
    assert cluster.requests == []


def test_a_file_name_that_would_break_the_multipart_header_is_refused():
    with pytest.raises(ops.OpsError):
        ops.multipart([('a"b.form', b"{}")])


def test_dry_run_validates_and_sends_nothing(cluster, capsys):
    assert run(cluster, "deploy", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "nothing sent" in out and "day07_loan_approval_week1.bpmn" in out and f"{cluster.url}/deployments" in out
    assert cluster.requests == []


# ---- instances, searches, jobs, tasks, messages ----------------------------------------------------


def test_start_creates_an_instance_of_the_latest_version(cluster):
    assert run(cluster, "start", "--variables", '{"applicationId": "A-7001"}') == 0
    assert cluster.sent() == [("POST", "/v2/process-instances", {
        "processDefinitionId": "loan-approval-week1", "variables": {"applicationId": "A-7001"}})]


@pytest.mark.parametrize("argv, path, criteria", [
    (["instances"], "process-instances", {"processDefinitionId": "loan-approval-week1", "state": "ACTIVE"}),
    (["instances", "--with-incidents"], "process-instances",
     {"processDefinitionId": "loan-approval-week1", "state": "ACTIVE", "hasIncident": True}),
    (["incidents"], "incidents", {"state": "ACTIVE"}),
    (["incidents", "--instance", "42"], "incidents", {"state": "ACTIVE", "processInstanceKey": "42"}),
    (["jobs", "--instance", "42"], "jobs", {"processInstanceKey": "42"}),
    (["jobs", "--type", "disburse-loan"], "jobs", {"type": "disburse-loan"}),
    (["tasks"], "user-tasks", {"state": "CREATED"}),
])
def test_searches_send_only_the_filters_that_were_asked_for(cluster, argv, path, criteria):
    assert run(cluster, *argv) == 0
    assert cluster.sent() == [("POST", f"/v2/{path}/search", {"filter": criteria, "page": {"limit": 50}})]


def test_a_search_prints_the_fields_needed_for_the_next_command(cluster, capsys):
    item = {"incidentKey": "7", "errorType": "JOB_NO_RETRIES", "jobKey": "9", "elementId": "Task_Disburse",
            "processInstanceKey": "42", "errorMessage": "boom", "tenantId": "<default>"}
    cluster.answer(200, {"items": [item]})
    run(cluster, "incidents")
    (shown,) = json.loads(capsys.readouterr().out)
    assert shown["incidentKey"] == "7" and shown["jobKey"] == "9" and "tenantId" not in shown


@pytest.mark.parametrize("argv, method, path, body", [
    (["activate", "disburse-loan", "--max", "2", "--timeout-ms", "1000"], "POST", "/v2/jobs/activation",
     {"type": "disburse-loan", "worker": "camunda-ops", "timeout": 1000, "maxJobsToActivate": 2}),
    (["complete-job", "9", "--variables", '{"payout": {"transactionId": "T-1"}}'], "POST", "/v2/jobs/9/completion",
     {"variables": {"payout": {"transactionId": "T-1"}}}),
    (["fail-job", "9", "--retries", "0", "--message", "bank down"], "POST", "/v2/jobs/9/failure",
     {"retries": 0, "errorMessage": "bank down", "retryBackOff": 0}),
    (["fail-job", "9", "--retries", "2", "--message", "slow", "--backoff-ms", "5000"], "POST", "/v2/jobs/9/failure",
     {"retries": 2, "errorMessage": "slow", "retryBackOff": 5000}),
    (["throw-error", "9", "PAYOUT_REJECTED", "--message", "account closed"], "POST", "/v2/jobs/9/error",
     {"errorCode": "PAYOUT_REJECTED", "errorMessage": "account closed"}),
    (["complete-task", "5", "--variables", '{"approved": true}'], "POST", "/v2/user-tasks/5/completion",
     {"variables": {"approved": True}}),
    (["set-variables", "42", "--variables", '{"approved": false}'], "PUT", "/v2/element-instances/42/variables",
     {"variables": {"approved": False}, "local": False}),
    (["set-variables", "43", "--variables", "{}", "--local"], "PUT", "/v2/element-instances/43/variables",
     {"variables": {}, "local": True}),
    (["publish", "loan-offer-accepted", "A-7001"], "POST", "/v2/messages/publication",
     {"name": "loan-offer-accepted", "correlationKey": "A-7001", "timeToLive": 3600000, "variables": {}}),
    (["cancel", "42"], "POST", "/v2/process-instances/42/cancellation", {}),
])
def test_each_command_sends_one_request(cluster, argv, method, path, body):
    assert run(cluster, *argv) == 0
    assert cluster.sent() == [(method, path, body)]


def test_an_empty_204_answer_prints_ok(cluster, capsys):
    cluster.answer(204)
    assert run(cluster, "cancel", "42") == 0
    assert capsys.readouterr().out == "ok\n"


def test_a_key_cannot_change_the_path(cluster):
    run(cluster, "cancel", "42/../7")
    assert cluster.requests[0]["path"] == "/v2/process-instances/42%2F..%2F7/cancellation"


# ---- incidents -------------------------------------------------------------------------------------


def test_resolving_a_job_incident_gives_the_job_retries_first(cluster):
    cluster.answer(204), cluster.answer(204)
    assert run(cluster, "resolve", "7", "--job", "9", "--retries", "2") == 0
    assert cluster.sent() == [
        ("PATCH", "/v2/jobs/9", {"changeset": {"retries": 2}}),
        ("POST", "/v2/incidents/7/resolution", {}),
    ]


def test_resolving_without_a_job_only_resolves(cluster):
    cluster.answer(204)
    assert run(cluster, "resolve", "7") == 0
    assert cluster.sent() == [("POST", "/v2/incidents/7/resolution", {})]


def test_resolving_with_no_retries_is_refused_before_anything_is_sent(cluster, capsys):
    assert run(cluster, "resolve", "7", "--job", "9", "--retries", "0") == 1
    assert cluster.requests == []
    assert "at least 1" in capsys.readouterr().err


def test_a_failed_job_update_leaves_the_incident_unresolved(cluster):
    cluster.answer(404, {"title": "NOT_FOUND", "detail": "no such job"})
    assert run(cluster, "resolve", "7", "--job", "9") == 1
    assert len(cluster.requests) == 1


# ---- errors and retries ----------------------------------------------------------------------------


def client(cluster, sleeps: list) -> ops.Client:
    return ops.Client(cluster.url, sleep=sleeps.append)


def test_backpressure_is_retried_with_a_growing_pause(cluster):
    for _ in range(2):
        cluster.answer(503, {"title": "RESOURCE_EXHAUSTED", "detail": "busy"})
    cluster.answer(200, {"ok": 1})
    sleeps: list = []
    assert client(cluster, sleeps).call("GET", "/topology") == {"ok": 1}
    assert sleeps == [1.0, 2.0] and len(cluster.requests) == 3


def test_backpressure_gives_up_after_four_attempts(cluster):
    for _ in range(5):
        cluster.answer(503, {"title": "RESOURCE_EXHAUSTED"})
    sleeps: list = []
    with pytest.raises(ops.OpsError, match="503"):
        client(cluster, sleeps).call("POST", "/process-instances", {})
    assert len(cluster.requests) == 4 and sleeps == [1.0, 2.0, 4.0]


@pytest.mark.parametrize("status, title", [(503, "UNAVAILABLE"), (500, "INTERNAL"), (409, "CONFLICT"), (404, "NOT_FOUND")])
def test_nothing_else_is_retried(cluster, status, title):
    cluster.answer(status, {"title": title, "detail": "details here"})
    sleeps: list = []
    with pytest.raises(ops.OpsError, match=f"HTTP {status} {title}: details here"):
        client(cluster, sleeps).call("POST", "/process-instances", {})
    assert len(cluster.requests) == 1 and sleeps == []


def test_a_redirect_is_not_followed(cluster):
    cluster.answer(302, headers={"Location": cluster.url + "/elsewhere"})
    with pytest.raises(ops.OpsError, match="302"):
        client(cluster, []).call("GET", "/topology")
    assert len(cluster.requests) == 1


def test_an_answer_that_is_not_json_is_reported(cluster):
    cluster.answer(200, b"<html>login</html>")
    with pytest.raises(ops.OpsError, match="did not answer with JSON"):
        client(cluster, []).call("GET", "/topology")


def test_an_unreachable_cluster_gives_a_readable_error(capsys):
    fake = FakeCluster()
    fake.server.shutdown()
    fake.server.server_close()
    assert ops.main(["topology"], env={"CAMUNDA_REST_URL": fake.url}) == 1
    assert "Is the cluster running?" in capsys.readouterr().err


# ---- variables on the command line -----------------------------------------------------------------


def test_variables_can_come_from_a_file(tmp_path):
    path = tmp_path / "v.json"
    path.write_text('{"a": 1}')
    assert ops.json_object(f"@{path}") == {"a": 1}


@pytest.mark.parametrize("text", ["[1]", "7", "not json", "@/no/such/file.json"])
def test_variables_must_be_a_readable_json_object(text):
    with pytest.raises(ops.OpsError):
        ops.json_object(text)
