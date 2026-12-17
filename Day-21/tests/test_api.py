"""The verification API: FastAPI's TestClient in front, the real SDK behind it, the stand-in cluster at the far end."""

import functools
import io
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from camunda30 import api, customer_validation_worker
from camunda30.client_factory import build_async_client
from camunda30.config import BasicAuth, ConnectionSettings, OAuthClientCredentials
from stub_cluster import StubCluster

VALID = {"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}
BROKEN = {"customerId": "C-1002", "name": "  ", "email": "nobody", "country": "XX"}

JAVA = json.loads(Path(__file__).with_name("java_validation_cases.json").read_text(encoding="ascii"))


def fits_the_request_model(customer: dict) -> bool:
    """Would the API accept this body? Exactly the four fields, all text, none too long."""
    limits = {"customerId": 100, "name": 200, "email": 254, "country": 100}
    return set(customer) == set(limits) and all(
        isinstance(customer[name], str) and len(customer[name]) <= limit for name, limit in limits.items()
    )


ACCEPTED_JAVA_CASES = [case for case in JAVA["cases"] if fits_the_request_model(case["customer"])]


def app_for(cluster_url: str, **settings) -> FastAPI:
    return api.create_app(ConnectionSettings(rest_address=f"{cluster_url}/v2", **settings))


# --- verify now ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("customer", [VALID, BROKEN], ids=["valid", "broken"])
def test_verify_answers_with_exactly_what_the_worker_would_write(customer):
    with StubCluster() as cluster, TestClient(app_for(cluster.url)) as client:
        answer = client.post("/customers/verify", json=customer)
    assert answer.status_code == 200
    assert answer.json() == customer_validation_worker.validation_variables({"customer": customer})
    assert cluster.requests == []  # the rules need no cluster


def test_there_are_java_answers_to_compare_with():
    assert len(ACCEPTED_JAVA_CASES) >= 10


@pytest.mark.parametrize("case", ACCEPTED_JAVA_CASES, ids=lambda case: ascii(case["customer"])[:80])
def test_verify_answers_what_the_java_validator_answered(case):
    with TestClient(app_for("http://127.0.0.1:1")) as client:
        answer = client.post("/customers/verify", json=case["customer"])
    assert answer.json() == {"customerValid": not case["errors"], "customerValidationErrors": case["errors"]}


def test_health_says_only_that_the_program_is_up():
    with TestClient(app_for("http://127.0.0.1:1")) as client:  # nothing listens there
        assert client.get("/health").json() == {"status": "up"}


# --- request bodies that are refused -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "where", "kind"),
    [
        ({k: v for k, v in VALID.items() if k != "email"}, ["body", "email"], "missing"),
        ({**VALID, "name": 7_654_321}, ["body", "name"], "string_type"),
        ({**VALID, "email": None}, ["body", "email"], "string_type"),
        ({**VALID, "name": "SECRET" * 40}, ["body", "name"], "string_too_long"),
        ({**VALID, "loyaltyTier": "SECRET"}, ["body", "loyaltyTier"], "extra_forbidden"),
        (["SECRET"], ["body"], "model_attributes_type"),
    ],
    ids=["missing", "number", "null", "too-long", "unknown-field", "array"],
)
@pytest.mark.parametrize("path", ["/customers/verify", "/customers/verifications"])
def test_a_body_of_the_wrong_shape_is_422_and_does_not_repeat_what_was_sent(path, body, where, kind):
    with StubCluster() as cluster, TestClient(app_for(cluster.url)) as client:
        answer = client.post(path, json=body)
    assert answer.status_code == 422
    assert {"loc": where, "type": kind} in [{"loc": e["loc"], "type": e["type"]} for e in answer.json()["detail"]]
    assert all(set(entry) == {"loc", "msg", "type"} for entry in answer.json()["detail"])
    for sent in ("SECRET", "7654321", "Asha", "asha.rao"):
        assert sent not in answer.text
    assert cluster.requests == []


def test_snake_case_names_are_not_accepted_in_json():
    body = {"customer_id": "C-1", "name": "A", "email": "a@example.com", "country": "IN"}
    with TestClient(app_for("http://127.0.0.1:1")) as client:
        answer = client.post("/customers/verify", json=body)
    assert answer.status_code == 422
    assert ["body", "customerId"] in [entry["loc"] for entry in answer.json()["detail"]]


@pytest.mark.parametrize(
    ("content", "content_type"),
    [
        (b"{not json", "application/json"),
        (json.dumps(VALID).encode(), "text/plain"),
        (json.dumps(VALID)[:-1].encode() + b', "\\ud800": 1}', "application/json"),
        (json.dumps({**VALID, "name": "\ud800"}).encode(), "application/json"),
    ],
    ids=["not-json", "wrong-content-type", "half-a-surrogate-as-name", "half-a-surrogate-as-value"],
)
def test_unreadable_bodies_are_422_not_500(content, content_type):
    with StubCluster() as cluster, TestClient(app_for(cluster.url)) as client:
        answer = client.post("/customers/verifications", content=content, headers={"Content-Type": content_type})
    assert answer.status_code == 422
    assert "Asha" not in answer.text
    assert cluster.requests == []


def test_characterization_fastapis_own_422_repeats_what_was_sent():
    """Why the application replaces the handler. If this starts failing, the default has changed."""
    plain = FastAPI()
    plain.include_router(api.router)
    answer = TestClient(plain).post("/customers/verify", json={**VALID, "name": 7_654_321})
    assert answer.status_code == 422 and answer.json()["detail"][0]["input"] == 7_654_321


# --- start a process instance --------------------------------------------------------------------------------------


def test_a_verification_starts_one_process_instance_with_the_customer_variable():
    with StubCluster() as cluster, TestClient(app_for(cluster.url)) as client:
        answer = client.post("/customers/verifications", json=BROKEN)  # the rules are the worker's job here
    assert answer.status_code == 202
    assert answer.json() == {
        "processInstanceKey": "2251799813690001",
        "processDefinitionId": "customer-validation",
        "processDefinitionVersion": 1,
    }
    [sent] = cluster.requests_to("/v2/process-instances")
    assert sent.method == "POST"
    assert sent.json() == {
        "processDefinitionId": "customer-validation",
        "variables": {"customer": BROKEN},
        "tenantId": "<default>",  # added by the SDK when no tenant is configured
    }
    assert "authorization" not in sent.headers


def test_the_tenant_and_the_credentials_of_the_settings_are_used():
    settings = {"auth": BasicAuth("demo", "demo-password"), "tenant_id": "tenant-a"}
    with StubCluster(basic=("demo", "demo-password")) as cluster, TestClient(app_for(cluster.url, **settings)) as client:
        assert client.post("/customers/verifications", json=VALID).status_code == 202
    assert cluster.requests_to("/v2/process-instances")[0].json()["tenantId"] == "tenant-a"


@pytest.mark.parametrize(
    ("cluster_status", "status", "words"),
    [
        (400, 502, "refused the request (HTTP 400)"),
        (401, 502, "refused the request (HTTP 401)"),
        (403, 502, "refused the request (HTTP 403)"),
        (404, 503, "is it deployed?"),
        (409, 502, "refused the request (HTTP 409)"),
        (429, 503, "try again later"),
        (500, 502, "refused the request (HTTP 500)"),
        (503, 503, "try again later"),
        (504, 504, "may have been started"),
    ],
)
def test_a_refusal_of_the_cluster_becomes_a_gateway_status(cluster_status, status, words):
    with StubCluster(start_status=cluster_status) as cluster, TestClient(app_for(cluster.url)) as client:
        answer = client.post("/customers/verifications", json=VALID)
    assert answer.status_code == status
    assert words in answer.json()["detail"]
    assert "stub" not in answer.text  # nothing of the cluster's own response body
    assert len(cluster.requests_to("/v2/process-instances")) == 1  # not repeated behind the caller's back


def test_an_unreachable_cluster_is_503():
    with TestClient(app_for("http://127.0.0.1:1")) as client:
        answer = client.post("/customers/verifications", json=VALID)
    assert answer.status_code == 503 and answer.json() == {"detail": "the cluster cannot be reached"}


def test_a_cluster_that_answers_too_late_is_504_and_the_start_may_have_happened():
    factory = functools.partial(build_async_client, timeout_seconds=0.2)
    with StubCluster(start_delay=1.0) as cluster:
        app = api.create_app(ConnectionSettings(rest_address=f"{cluster.url}/v2"), client_factory=factory)
        with TestClient(app) as client:
            answer = client.post("/customers/verifications", json=VALID)
    assert answer.status_code == 504 and "may have been started" in answer.json()["detail"]
    assert len(cluster.requests_to("/v2/process-instances")) == 1


def test_an_answer_without_a_required_field_is_502():
    with StubCluster(start_answer={"processInstanceKey": "1"}) as cluster, TestClient(app_for(cluster.url)) as client:
        answer = client.post("/customers/verifications", json=VALID)
    assert answer.status_code == 502 and "could not be read" in answer.json()["detail"]


def test_a_refused_token_is_502_and_nothing_reaches_the_cluster(monkeypatch, tmp_path):
    monkeypatch.setenv("CAMUNDA_TOKEN_CACHE_DIR", str(tmp_path))
    with StubCluster(oauth_client=("app", "right-secret")) as cluster:
        auth = OAuthClientCredentials("app", "wrong-secret", f"{cluster.url}/oauth/token")
        with TestClient(app_for(cluster.url, auth=auth)) as client:
            answer = client.post("/customers/verifications", json=VALID)
    assert answer.status_code == 502 and "access token" in answer.json()["detail"]
    assert "secret" not in answer.text
    assert cluster.requests_to("/v2/process-instances") == []


def test_the_log_says_what_happened_without_the_customer(caplog):
    caplog.set_level("INFO", logger="camunda30.api")
    with StubCluster() as cluster, TestClient(app_for(cluster.url)) as client:
        client.post("/customers/verifications", json=VALID)
        cluster.start_status = 500
        client.post("/customers/verifications", json=VALID)
    messages = [record.getMessage() for record in caplog.records if record.name == "camunda30.api"]
    assert messages == [
        "started customer-validation, process instance 2251799813690001",
        "could not start customer-validation: InternalServerErrorError, answering 502",
    ]


# --- the client's lifetime -----------------------------------------------------------------------------------------


class RecordingClient:
    def __init__(self):
        self.events = []

    async def __aenter__(self):
        self.events.append("opened")
        return self

    async def __aexit__(self, *exc):
        self.events.append("closed")


def test_one_client_is_opened_at_start_and_closed_at_shutdown():
    built = []

    def factory(settings):
        built.append(RecordingClient())
        return built[-1]

    app = api.create_app(ConnectionSettings(), client_factory=factory)
    assert built == []  # creating the application opens nothing
    with TestClient(app) as client:
        client.get("/health")
        client.get("/health")
        assert [c.events for c in built] == [["opened"]]
    assert [c.events for c in built] == [["opened", "closed"]]


def test_without_settings_the_application_reads_the_environment_when_it_starts(monkeypatch):
    with StubCluster() as cluster:
        monkeypatch.setenv("CAMUNDA_REST_ADDRESS", cluster.url)
        with TestClient(api.create_app()) as client:
            assert client.post("/customers/verifications", json=VALID).status_code == 202
    assert len(cluster.requests_to("/v2/process-instances")) == 1


# --- the command line ----------------------------------------------------------------------------------------------


def run_main(argv, env):
    out, err, calls = io.StringIO(), io.StringIO(), []
    code = api.main(argv, env=env, stdout=out, stderr=err, run=lambda app, **options: calls.append(options))
    return code, out.getvalue(), err.getvalue(), calls


def test_wrong_settings_end_with_code_2_before_the_server_starts():
    code, out, err, calls = run_main([], {"CAMUNDA_BASIC_AUTH_USERNAME": "demo"})
    assert code == 2 and calls == [] and out == ""
    assert "settings: CAMUNDA_BASIC_AUTH_PASSWORD is required" in err


def test_the_server_listens_on_the_loopback_interface_by_default():
    code, out, err, calls = run_main([], {})
    assert code == 0 and err == ""
    assert calls == [{"host": "127.0.0.1", "port": 8000}]
    assert "http://localhost:8080/v2" in out


def test_listening_elsewhere_is_allowed_but_warned_about():
    code, _, err, calls = run_main(["--host", "0.0.0.0", "--port", "9000"], {})
    assert code == 0 and calls == [{"host": "0.0.0.0", "port": 9000}]
    assert "no authentication" in err


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_the_program_serves_over_http_and_stops_on_sigterm():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    sources = str(Path(api.__file__).resolve().parents[1])
    with StubCluster() as cluster:
        env = {**os.environ, "PYTHONPATH": sources, "CAMUNDA_REST_ADDRESS": cluster.url}
        process = subprocess.Popen(
            [sys.executable, "-m", "camunda30.api", "--port", str(port)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False) as client:
                deadline = time.monotonic() + 30
                while True:
                    try:
                        client.get("/health")
                        break
                    except httpx.ConnectError:
                        assert process.poll() is None and time.monotonic() < deadline, "the server did not come up"
                        time.sleep(0.05)
                verified = client.post("/customers/verify", json=VALID)
                started = client.post("/customers/verifications", json=VALID)
                contract = client.get("/openapi.json").json()
            process.send_signal(signal.SIGTERM)
            out, err = process.communicate(timeout=20)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    assert verified.json() == {"customerValid": True, "customerValidationErrors": []}
    assert started.status_code == 202
    assert set(contract["paths"]) == {"/health", "/customers/verify", "/customers/verifications"}
    assert set(contract["components"]["schemas"]["Customer"]["required"]) == set(VALID)
    # uvicorn shuts down, then hands the signal on to the default handler.
    assert process.returncode == -signal.SIGTERM, err
    assert "Application shutdown complete" in err
    assert "camunda30.api: started customer-validation" in err  # our logger, not "__main__"
    assert "Asha" not in out + err and "asha.rao" not in out + err
