"""Day 27: the secure settings of the Python track: tenants, credentials over plain http, secrets from files, the token.

Everything runs without a cluster. The tests that build a client use the real SDK (pinned in pyproject.toml) and send
nothing; the one that needs a server uses the loopback stand-in, which is not Camunda.
"""

import asyncio
import io
import time

import pytest

from camunda30 import customer_validation_worker as worker
from camunda30.client_factory import build_async_client, build_client
from camunda30.config import (
    ALLOW_PLAINTEXT,
    DEFAULT_TENANT,
    ConfigurationError,
    ConnectionSettings,
    OAuthClientCredentials,
    is_valid_tenant_id,
)
from camunda30.connection_check import EXIT_BAD_SETTINGS, EXIT_OK, main as check_main
from stub_cluster import StubCluster, activated_job

SECRET = "s3cr3t-do-not-print"
BASIC = {"CAMUNDA_BASIC_AUTH_USERNAME": "demo", "CAMUNDA_BASIC_AUTH_PASSWORD": SECRET}
OAUTH = {
    "CAMUNDA_CLIENT_ID": "order-worker",
    "CAMUNDA_CLIENT_SECRET": SECRET,
    "CAMUNDA_OAUTH_URL": "https://idp.example/realms/camunda/protocol/openid-connect/token",
}
REMOTE = "http://camunda.internal:8080"


def settings(env: dict, **more) -> ConnectionSettings:
    return ConnectionSettings.from_environment({**env, **more})


def problems(env: dict, **more) -> list[str]:
    with pytest.raises(ConfigurationError) as caught:
        ConnectionSettings.from_environment({**env, **more})
    return list(caught.value.problems)


# --- tenants -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tenant", ["acme", "tenant-a", "a.b_c-1", "T1", "x" * 31, DEFAULT_TENANT])
def test_a_tenant_id_of_the_documented_shape_is_accepted(tenant):
    assert is_valid_tenant_id(tenant)
    assert settings({}, CAMUNDA_TENANT_ID=tenant).tenant_id == tenant


@pytest.mark.parametrize("tenant", ["x" * 32, "has space", "a/b", "a,b", "tenant:1", "<other>", "über", "a\nb"])
def test_a_tenant_id_that_breaks_the_documented_rules_is_refused(tenant):
    assert not is_valid_tenant_id(tenant)
    found = problems({}, CAMUNDA_TENANT_ID=tenant)
    assert len(found) == 1 and found[0].startswith("CAMUNDA_TENANT_ID is not a tenant id")
    assert tenant not in found[0]  # the value is never echoed


def test_a_list_of_tenants_is_split_trimmed_and_kept_in_order():
    result = settings({}, CAMUNDA_TENANT_IDS=" acme, globex ,,<default> ")
    assert result.tenant_ids == ("acme", "globex", DEFAULT_TENANT)
    assert result.tenant_id is None


def test_a_bad_entry_or_a_repeated_tenant_in_the_list_is_refused():
    assert problems({}, CAMUNDA_TENANT_IDS="acme,not valid")[0].startswith("CAMUNDA_TENANT_IDS is not a tenant id")
    assert problems({}, CAMUNDA_TENANT_IDS="acme,globex,acme") == ["CAMUNDA_TENANT_IDS lists a tenant more than once"]


def test_both_tenant_problems_are_reported_together():
    found = problems({}, CAMUNDA_TENANT_ID="bad id", CAMUNDA_TENANT_IDS="also bad")
    assert [p.split(" is not")[0] for p in found] == ["CAMUNDA_TENANT_ID", "CAMUNDA_TENANT_IDS"]


def test_the_tenants_reach_the_sdk_configuration_and_the_log_line():
    result = settings({}, CAMUNDA_TENANT_ID="acme", CAMUNDA_TENANT_IDS="acme,globex")
    assert result.to_sdk_configuration()["CAMUNDA_TENANT_IDS"] == ["acme", "globex"]
    assert result.to_sdk_configuration()["CAMUNDA_TENANT_ID"] == "acme"
    assert "tenant acme" in result.describe() and "job tenants acme, globex" in result.describe()
    assert "CAMUNDA_TENANT_IDS" not in settings({}).to_sdk_configuration()


def test_the_sdk_ends_up_with_exactly_the_checked_tenants(monkeypatch):
    monkeypatch.setenv("CAMUNDA_TENANT_IDS", "stray-1,stray-2")  # appears after the settings were checked
    result = settings({}, CAMUNDA_TENANT_ID="acme", CAMUNDA_TENANT_IDS="acme,globex")
    with build_client(result) as client:
        assert client.configuration.CAMUNDA_TENANT_ID == "acme"
        assert client.configuration.CAMUNDA_TENANT_IDS == ["acme", "globex"]


def test_a_worker_asks_for_the_jobs_of_every_configured_tenant():
    with StubCluster(jobs=[activated_job(1, {"customer": {"customerId": "C-1"}})]) as cluster:
        configured = ConnectionSettings.from_environment(
            {"CAMUNDA_REST_ADDRESS": cluster.url, "CAMUNDA_TENANT_IDS": "acme,globex"}
        )

        async def scenario():
            task = asyncio.create_task(worker.serve(configured))
            deadline = time.monotonic() + 10
            while not cluster.requests_to("/v2/jobs/activation"):
                assert time.monotonic() < deadline, "no activation request arrived"
                await asyncio.sleep(0.02)
            task.cancel()
            await asyncio.wait_for(task, 10)

        asyncio.run(scenario())
    assert cluster.requests_to("/v2/jobs/activation")[0].json()["tenantIds"] == ["acme", "globex"]


# --- credentials over plain http ---------------------------------------------------------------------------------


@pytest.mark.parametrize("credentials", [BASIC, OAUTH], ids=["basic", "oauth"])
def test_credentials_are_not_sent_over_plain_http_to_another_machine(credentials):
    found = problems(credentials, CAMUNDA_REST_ADDRESS=REMOTE)
    assert len(found) == 1
    assert found[0].startswith("CAMUNDA_REST_ADDRESS uses plain http") and ALLOW_PLAINTEXT in found[0]
    assert SECRET not in found[0] and "camunda.internal" not in found[0]


@pytest.mark.parametrize("credentials", [BASIC, OAUTH], ids=["basic", "oauth"])
@pytest.mark.parametrize("address", ["http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080", "https://camunda.example"])
def test_loopback_and_https_addresses_are_fine(credentials, address):
    assert settings(credentials, CAMUNDA_REST_ADDRESS=address).auth.strategy in ("BASIC", "OAUTH")


def test_without_credentials_there_is_nothing_to_protect():
    assert settings({}, CAMUNDA_REST_ADDRESS=REMOTE).rest_address == REMOTE + "/v2"


@pytest.mark.parametrize("value", ["true", "TRUE", " True "])
def test_the_operator_can_accept_plain_http_on_a_trusted_network(value):
    result = settings(BASIC, CAMUNDA_REST_ADDRESS=REMOTE, **{ALLOW_PLAINTEXT: value})
    assert result.rest_address == REMOTE + "/v2"
    assert "WARNING: credentials travel over plain http" in result.describe()


def test_the_flag_also_covers_a_token_url_on_the_same_trusted_network():
    plain_token = {**OAUTH, "CAMUNDA_OAUTH_URL": "http://keycloak:8080/realms/camunda/protocol/openid-connect/token"}
    assert "CAMUNDA_OAUTH_URL must use https" in " ".join(problems(plain_token, CAMUNDA_REST_ADDRESS="https://c.example"))
    allowed = settings(plain_token, CAMUNDA_REST_ADDRESS=REMOTE, **{ALLOW_PLAINTEXT: "true"})
    assert isinstance(allowed.auth, OAuthClientCredentials) and allowed.auth.token_url.startswith("http://keycloak")


@pytest.mark.parametrize("value", ["yes", "1", "enabled"])
def test_the_flag_is_true_or_false_and_nothing_else(value):
    assert problems(BASIC, CAMUNDA_REST_ADDRESS=REMOTE, **{ALLOW_PLAINTEXT: value})[0] == f"{ALLOW_PLAINTEXT} must be true or false"


def test_false_or_blank_keeps_the_guard_on():
    for value in ("false", " "):
        assert "plain http" in problems(BASIC, CAMUNDA_REST_ADDRESS=REMOTE, **{ALLOW_PLAINTEXT: value})[0]


# --- secrets from files ------------------------------------------------------------------------------------------


def secret_file(tmp_path, content, name="secret"):
    path = tmp_path / name
    path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
    return str(path)


def test_the_basic_password_can_come_from_a_file(tmp_path):
    env = {"CAMUNDA_BASIC_AUTH_USERNAME": "demo", "CAMUNDA_BASIC_AUTH_PASSWORD_FILE": secret_file(tmp_path, SECRET + "\n")}
    result = ConnectionSettings.from_environment(env, secret_files=True)
    assert result.auth.password == SECRET and result.auth.username == "demo"


def test_the_oauth_client_secret_can_come_from_a_file(tmp_path):
    env = {**OAUTH, "CAMUNDA_CLIENT_SECRET": "", "CAMUNDA_CLIENT_SECRET_FILE": secret_file(tmp_path, "from-the-file")}
    assert ConnectionSettings.from_environment(env, secret_files=True).auth.client_secret == "from-the-file"


def test_a_file_is_not_read_unless_the_caller_asks_for_it(tmp_path):
    env = {"CAMUNDA_BASIC_AUTH_USERNAME": "demo", "CAMUNDA_BASIC_AUTH_PASSWORD_FILE": secret_file(tmp_path, SECRET)}
    assert problems(env) == ["CAMUNDA_BASIC_AUTH_PASSWORD is required for BASIC authentication"]


def test_the_variable_and_its_file_together_are_refused(tmp_path):
    env = {**BASIC, "CAMUNDA_BASIC_AUTH_PASSWORD_FILE": secret_file(tmp_path, "other")}
    with pytest.raises(ConfigurationError) as caught:
        ConnectionSettings.from_environment(env, secret_files=True)
    assert caught.value.problems == (
        "CAMUNDA_BASIC_AUTH_PASSWORD and CAMUNDA_BASIC_AUTH_PASSWORD_FILE are both set; set only one",
    )


def test_a_bad_file_is_reported_with_the_other_problems_and_never_gives_a_path_or_a_value_away(tmp_path):
    two_lines = secret_file(tmp_path, f"{SECRET}\nsecond", name="two-lines")
    env = {
        "CAMUNDA_BASIC_AUTH_USERNAME": "demo",
        "CAMUNDA_BASIC_AUTH_PASSWORD_FILE": two_lines,
        "CAMUNDA_CLIENT_SECRET_FILE": str(tmp_path / "missing"),
        "CAMUNDA_TENANT_ID": "bad id",
    }
    with pytest.raises(ConfigurationError) as caught:
        ConnectionSettings.from_environment(env, secret_files=True)
    text = " | ".join(caught.value.problems)
    assert "CAMUNDA_BASIC_AUTH_PASSWORD_FILE: the file must hold one line" in text
    assert "CAMUNDA_CLIENT_SECRET_FILE: the file cannot be read (FileNotFoundError)" in text
    assert "CAMUNDA_TENANT_ID is not a tenant id" in text
    assert SECRET not in text and str(tmp_path) not in text


def test_the_payment_token_file_is_not_the_business_of_the_connection_settings(tmp_path):
    env = {"PAYMENT_API_TOKEN_FILE": str(tmp_path / "missing")}
    assert ConnectionSettings.from_environment(env, secret_files=True).auth.strategy == "NONE"


def test_the_connection_check_reads_the_secret_from_its_file(tmp_path):
    env = {
        "CAMUNDA_REST_ADDRESS": "https://cluster.example",
        "CAMUNDA_BASIC_AUTH_USERNAME": "demo",
        "CAMUNDA_BASIC_AUTH_PASSWORD_FILE": secret_file(tmp_path, SECRET),
    }
    seen = []

    class Topology:
        gateway_version, brokers, partitions_count, replication_factor = "8.10.x", [1], 1, 1

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def get_topology(self):
            return Topology()

    def factory(configured, **kwargs):
        seen.append(configured)
        return FakeClient()

    out, err = io.StringIO(), io.StringIO()
    assert check_main([], env=env, stdout=out, stderr=err, client_factory=factory) == EXIT_OK
    assert seen[0].auth.password == SECRET
    assert SECRET not in out.getvalue() + err.getvalue()


def test_the_connection_check_stops_before_a_request_when_the_file_is_bad(tmp_path):
    env = {"CAMUNDA_CLIENT_SECRET_FILE": str(tmp_path / "missing"), **{k: v for k, v in OAUTH.items() if k != "CAMUNDA_CLIENT_SECRET"}}
    out, err = io.StringIO(), io.StringIO()

    def factory(*args, **kwargs):
        raise AssertionError("no client may be built")

    assert check_main([], env=env, stdout=out, stderr=err, client_factory=factory) == EXIT_BAD_SETTINGS
    assert "settings: CAMUNDA_CLIENT_SECRET_FILE: the file cannot be read" in err.getvalue()
    assert str(tmp_path) not in err.getvalue()


# --- the token stays in memory -----------------------------------------------------------------------------------


@pytest.mark.parametrize("build", [build_client, build_async_client], ids=["sync", "async"])
def test_a_stray_token_cache_directory_does_not_put_the_token_on_disk(monkeypatch, tmp_path, build):
    cache = tmp_path / "token-cache"
    monkeypatch.setenv("CAMUNDA_TOKEN_CACHE_DIR", str(cache))  # what an operator may set for the SDK by itself
    result = settings(OAUTH)
    client = build(result)
    try:
        assert client.configuration.CAMUNDA_TOKEN_DISK_CACHE_DISABLE is True
        # The SDK's own rule, read from its code: a file cache needs a directory and no disable flag.
        assert client.auth_provider._use_file_cache is False
    finally:
        if hasattr(client, "close"):
            client.close()
    assert not cache.exists()


def test_without_the_setting_the_same_stray_variable_would_have_enabled_the_cache(monkeypatch, tmp_path):
    """The check above only means something if the variable does switch the cache on when nothing says otherwise."""
    from camunda_orchestration_sdk import CamundaClient

    monkeypatch.setenv("CAMUNDA_TOKEN_CACHE_DIR", str(tmp_path / "token-cache"))
    plain = {k: v for k, v in settings(OAUTH).to_sdk_configuration().items() if k != "CAMUNDA_TOKEN_DISK_CACHE_DISABLE"}
    with CamundaClient(configuration=plain) as client:
        assert client.auth_provider._use_file_cache is True
