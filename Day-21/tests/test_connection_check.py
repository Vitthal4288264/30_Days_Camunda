"""The connection check, end to end: the real SDK talks to a stand-in cluster on the loopback interface (stub_cluster.py).

What these tests can show is what the SDK sends and how the check reacts. They cannot show that a real Camunda 8.10
cluster accepts it; nothing here ran against one.
"""

import copy
import io
import socket
import time

import pytest
from camunda_orchestration_sdk import TopologyResponse

from camunda30.connection_check import EXIT_BAD_SETTINGS, EXIT_OK, EXIT_REQUEST_FAILED, main, summarize
import stub_cluster
from stub_cluster import TOPOLOGY, StubCluster

SECRET = "s3cr3t-do-not-print"


def run(env: dict, *argv: str, client_factory=None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    kwargs = {} if client_factory is None else {"client_factory": client_factory}
    code = main(list(argv), env=env, stdout=out, stderr=err, **kwargs)
    return code, out.getvalue(), err.getvalue()


# --- the real SDK against the stand-in -------------------------------------------------------------------------------

def test_without_authentication_it_asks_for_the_topology_and_sends_no_credentials():
    with StubCluster() as cluster:
        code, out, err = run({"CAMUNDA_REST_ADDRESS": cluster.url})
    assert (code, err) == (EXIT_OK, "")
    assert out.splitlines() == [
        f"connecting with {cluster.url}/v2, authentication NONE",
        "connected: gateway 8.10.0-stub, 1 broker(s), 1 partition(s), replication factor 1",
    ]
    [request] = cluster.requests
    assert (request.method, request.path) == ("GET", "/v2/topology")
    assert "authorization" not in request.headers
    assert request.headers["user-agent"]  # the SDK identifies itself


def test_basic_authentication_sends_the_expected_header_with_the_request():
    with StubCluster(basic=("demo", SECRET)) as cluster:
        code, out, err = run({"CAMUNDA_REST_ADDRESS": cluster.url, "CAMUNDA_BASIC_AUTH_USERNAME": "demo",
                              "CAMUNDA_BASIC_AUTH_PASSWORD": SECRET})
    assert (code, err) == (EXIT_OK, "")
    assert cluster.requests_to("/v2/topology")[0].headers["authorization"].startswith("Basic ")
    assert SECRET not in out


def test_a_wrong_password_gives_a_401_the_exit_code_1_and_no_secret_in_the_output():
    with StubCluster(basic=("demo", "the-right-one")) as cluster:
        code, out, err = run({"CAMUNDA_REST_ADDRESS": cluster.url, "CAMUNDA_BASIC_AUTH_USERNAME": "demo",
                              "CAMUNDA_BASIC_AUTH_PASSWORD": SECRET})
    assert code == EXIT_REQUEST_FAILED
    assert "HTTP 401" in err and "credentials" in err
    assert SECRET not in out + err


def test_oauth_fetches_a_token_first_and_then_sends_it_as_a_bearer_token():
    with StubCluster(oauth_client=("my-client", SECRET), bearer="stub-access-token") as cluster:
        code, out, err = run({
            "CAMUNDA_REST_ADDRESS": cluster.url,
            "CAMUNDA_CLIENT_ID": "my-client",
            "CAMUNDA_CLIENT_SECRET": SECRET,
            "CAMUNDA_OAUTH_URL": f"{cluster.url}/oauth/token",
        })
    assert (code, err) == (EXIT_OK, "")
    assert [r.path for r in cluster.requests] == ["/oauth/token", "/v2/topology"]
    token_request, topology_request = cluster.requests
    form = token_request.form()
    assert form["grant_type"] == "client_credentials"
    assert form["client_id"] == "my-client"
    assert form["audience"] == "zeebe.camunda.io"  # the default, since none was set
    assert topology_request.headers["authorization"] == "Bearer stub-access-token"
    assert SECRET not in topology_request.body.decode() and SECRET not in str(topology_request.headers)
    assert SECRET not in out + err


def test_oauth_uses_the_audience_it_was_given():
    with StubCluster() as cluster:
        run({"CAMUNDA_REST_ADDRESS": cluster.url, "CAMUNDA_CLIENT_ID": "id", "CAMUNDA_CLIENT_SECRET": SECRET,
             "CAMUNDA_OAUTH_URL": f"{cluster.url}/oauth/token", "CAMUNDA_TOKEN_AUDIENCE": "orchestration-api"})
    assert cluster.requests_to("/oauth/token")[0].form()["audience"] == "orchestration-api"


def test_a_refused_client_secret_is_reported_as_a_token_endpoint_problem_without_the_secret():
    with StubCluster(oauth_client=("my-client", "the-right-one")) as cluster:
        code, out, err = run({"CAMUNDA_REST_ADDRESS": cluster.url, "CAMUNDA_CLIENT_ID": "my-client",
                              "CAMUNDA_CLIENT_SECRET": SECRET, "CAMUNDA_OAUTH_URL": f"{cluster.url}/oauth/token"})
    assert code == EXIT_REQUEST_FAILED
    assert "token endpoint answered HTTP 401" in err
    assert SECRET not in out + err
    assert cluster.requests_to("/v2/topology") == []  # no token, no request


def test_a_cluster_that_is_not_listening_is_a_request_failure_not_a_crash():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    code, out, err = run({"CAMUNDA_REST_ADDRESS": f"http://127.0.0.1:{port}"}, "--timeout", "2")
    assert code == EXIT_REQUEST_FAILED
    assert "request failed" in err and "Is the cluster running" in err


def test_the_timeout_option_is_applied():
    with StubCluster(topology_delay=1.5) as cluster:
        started = time.monotonic()
        code, out, err = run({"CAMUNDA_REST_ADDRESS": cluster.url}, "--timeout", "0.2")
        elapsed = time.monotonic() - started
    assert code == EXIT_REQUEST_FAILED
    assert "timed out" in err
    assert elapsed < 1.2


def test_a_wrong_path_is_explained_as_an_address_problem():
    with StubCluster() as cluster:
        code, out, err = run({"CAMUNDA_REST_ADDRESS": cluster.url + "/not-camunda"})
    assert code == EXIT_REQUEST_FAILED
    assert "HTTP 404" in err and "CAMUNDA_REST_ADDRESS" in err


# --- settings errors never reach the network -------------------------------------------------------------------------

def test_bad_settings_exit_with_2_name_the_variable_and_send_nothing():
    with StubCluster() as cluster:
        code, out, err = run({"CAMUNDA_REST_ADDRESS": cluster.url, "CAMUNDA_BASIC_AUTH_USERNAME": "demo"})
    assert code == EXIT_BAD_SETTINGS
    assert out == ""
    assert "settings: CAMUNDA_BASIC_AUTH_PASSWORD is required" in err
    assert cluster.requests == []


def test_a_configuration_the_sdk_rejects_exits_with_2_and_does_not_print_the_password(monkeypatch):
    # An mTLS certificate without a key passes this project's settings (they leave TLS to the SDK) and fails in the SDK.
    monkeypatch.setenv("CAMUNDA_MTLS_CERT_PATH", "/nowhere/client.crt")
    code, out, err = run({"CAMUNDA_BASIC_AUTH_USERNAME": "demo", "CAMUNDA_BASIC_AUTH_PASSWORD": SECRET})
    assert code == EXIT_BAD_SETTINGS
    assert "the SDK rejected the configuration" in err
    assert "CAMUNDA_MTLS" in err
    assert SECRET not in out + err


# --- the check itself, with the client replaced by a fake ------------------------------------------------------------

class FakeClient:
    def __init__(self, topology=None, error=None):
        self.topology, self.error, self.closed, self.calls = topology, error, False, 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def get_topology(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.topology


def test_summarize_reads_a_topology_response_built_by_the_sdk_itself():
    assert summarize(TopologyResponse.from_dict(TOPOLOGY)) == (
        "connected: gateway 8.10.0-stub, 1 broker(s), 1 partition(s), replication factor 1"
    )


def test_the_client_is_asked_once_and_always_closed():
    fake = FakeClient(topology=TopologyResponse.from_dict(TOPOLOGY))
    seen = {}

    def factory(settings, *, timeout_seconds):
        seen["timeout"] = timeout_seconds
        seen["address"] = settings.rest_address
        return fake

    code, out, err = run({}, "--timeout", "7", client_factory=factory)
    assert code == EXIT_OK and fake.calls == 1 and fake.closed
    assert seen == {"timeout": 7.0, "address": "http://localhost:8080/v2"}


def test_a_failing_client_is_still_closed():
    fake = FakeClient(error=ValueError("OAuth token response missing access_token or expires_in"))
    code, out, err = run({}, client_factory=lambda settings, *, timeout_seconds: fake)
    assert code == EXIT_REQUEST_FAILED and fake.closed
    assert "missing access_token" in err


def test_a_factory_that_raises_value_error_is_a_settings_problem():
    def factory(settings, *, timeout_seconds):
        raise ValueError("Incomplete mTLS configuration")

    code, out, err = run({}, client_factory=factory)
    assert code == EXIT_BAD_SETTINGS
    assert "Incomplete mTLS configuration" in err


def test_help_text_mentions_the_timeout_and_exits_cleanly(capsys):
    with pytest.raises(SystemExit) as caught:
        main(["--help"])
    assert caught.value.code == 0
    assert "--timeout" in capsys.readouterr().out


def test_characterization_a_cluster_older_than_8_10_answers_without_broker_id_and_state_and_is_reported_not_crashed(monkeypatch):
    """SDK 10.x models the 8.10 topology. The docs mark brokerId and state as added in 8.10; an answer without them is
    what a mismatched cluster would send. The check reports it instead of ending in a traceback."""
    older = copy.deepcopy(TOPOLOGY)
    del older["brokers"][0]["brokerId"]
    for partition in older["brokers"][0]["partitions"]:
        del partition["state"]
    monkeypatch.setattr(stub_cluster, "TOPOLOGY", older)  # the stand-in reads the module attribute on each request
    with StubCluster() as cluster:
        code, out, err = run({"CAMUNDA_REST_ADDRESS": cluster.url})
    assert code == EXIT_REQUEST_FAILED
    assert "does not match this SDK version" in err and "brokerId" in err
