"""The settings layer: defaults, each authentication strategy, and every way of getting it wrong.

No SDK and no network here; config.py does not import the SDK.
"""

import pytest

from camunda30.config import (
    BasicAuth,
    ConfigurationError,
    ConnectionSettings,
    NoAuth,
    OAuthClientCredentials,
    normalize_rest_address,
)

SECRET = "s3cr3t-do-not-print"


def settings(**env: str) -> ConnectionSettings:
    return ConnectionSettings.from_environment(env)


def problems(**env: str) -> str:
    with pytest.raises(ConfigurationError) as caught:
        ConnectionSettings.from_environment(env)
    return str(caught.value)


OAUTH = {
    "CAMUNDA_CLIENT_ID": "my-client",
    "CAMUNDA_CLIENT_SECRET": SECRET,
    "CAMUNDA_OAUTH_URL": "https://idp.example/realms/camunda/protocol/openid-connect/token",
}
BASIC = {"CAMUNDA_BASIC_AUTH_USERNAME": "demo", "CAMUNDA_BASIC_AUTH_PASSWORD": SECRET}


# --- address ---------------------------------------------------------------------------------------------------------

def test_nothing_set_means_a_local_cluster_without_authentication():
    result = settings()
    assert result.rest_address == "http://localhost:8080/v2"
    assert result.auth == NoAuth()
    assert result.tenant_id is None


@pytest.mark.parametrize(
    "given, expected",
    [
        ("http://localhost:8080", "http://localhost:8080/v2"),
        ("http://localhost:8080/", "http://localhost:8080/v2"),
        ("http://localhost:8080/v2", "http://localhost:8080/v2"),
        ("http://localhost:8080/v2/", "http://localhost:8080/v2"),
        ("https://cluster.example/abc-123", "https://cluster.example/abc-123/v2"),
        ("https://cluster.example/abc-123/v2", "https://cluster.example/abc-123/v2"),
        ("  https://cluster.example:8443  ", "https://cluster.example:8443/v2"),
    ],
)
def test_rest_address_ends_in_v2_exactly_once(given, expected):
    assert settings(CAMUNDA_REST_ADDRESS=given).rest_address == expected
    assert normalize_rest_address(given.strip()) == expected


@pytest.mark.parametrize(
    "given, fragment",
    [
        ("localhost:8080", "http:// or https://"),
        ("ftp://localhost", "http:// or https://"),
        ("http://", "no host"),
        ("http://user:hunter2@localhost:8080", "user name or password"),
        ("http://localhost:8080/?x=1", "query"),
        ("http://localhost:8080/#top", "query or a fragment"),
        ("http://[::1", "not a valid URL"),
        ("http://localhost:notaport", "not a valid URL"),
    ],
)
def test_bad_rest_addresses_are_refused_without_echoing_the_value(given, fragment):
    message = problems(CAMUNDA_REST_ADDRESS=given)
    assert "CAMUNDA_REST_ADDRESS" in message
    assert fragment in message
    assert "hunter2" not in message


def test_zeebe_rest_address_is_an_alias_and_may_not_disagree():
    assert settings(ZEEBE_REST_ADDRESS="http://zeebe:8080").rest_address == "http://zeebe:8080/v2"
    assert settings(ZEEBE_REST_ADDRESS="http://a:1", CAMUNDA_REST_ADDRESS="http://a:1").rest_address == "http://a:1/v2"
    message = problems(ZEEBE_REST_ADDRESS="http://a:1", CAMUNDA_REST_ADDRESS="http://b:2")
    assert "ZEEBE_REST_ADDRESS" in message and "differ" in message


def test_blank_values_count_as_unset():
    result = settings(CAMUNDA_REST_ADDRESS="  ", CAMUNDA_AUTH_STRATEGY="", CAMUNDA_BASIC_AUTH_USERNAME="",
                      CAMUNDA_BASIC_AUTH_PASSWORD=" ", CAMUNDA_CLIENT_ID="", CAMUNDA_TENANT_ID="")
    assert result == ConnectionSettings()


def test_the_sdks_own_dotenv_switch_is_refused_because_it_would_bypass_the_checks():
    assert "CAMUNDA_LOAD_ENVFILE" in problems(CAMUNDA_LOAD_ENVFILE="true")


# --- authentication --------------------------------------------------------------------------------------------------

def test_basic_is_inferred_from_the_username_and_password():
    assert settings(**BASIC).auth == BasicAuth(username="demo", password=SECRET)


def test_oauth_is_inferred_and_the_audience_defaults():
    auth = settings(**OAUTH).auth
    assert auth == OAuthClientCredentials(
        client_id="my-client", client_secret=SECRET, token_url=OAUTH["CAMUNDA_OAUTH_URL"], audience="zeebe.camunda.io"
    )


def test_oauth_audience_can_be_set_and_the_client_variable_aliases_work():
    auth = settings(CAMUNDA_CLIENT_AUTH_CLIENTID="alias-id", CAMUNDA_CLIENT_AUTH_CLIENTSECRET=SECRET,
                    CAMUNDA_OAUTH_URL="https://idp.example/token", CAMUNDA_TOKEN_AUDIENCE="orchestration-api").auth
    assert (auth.client_id, auth.audience) == ("alias-id", "orchestration-api")


def test_aliases_may_not_disagree_with_the_primary_name():
    message = problems(CAMUNDA_CLIENT_ID="a", CAMUNDA_CLIENT_AUTH_CLIENTID="b", **{k: v for k, v in OAUTH.items() if k != "CAMUNDA_CLIENT_ID"})
    assert "CAMUNDA_CLIENT_ID" in message and "differ" in message
    assert SECRET not in message


@pytest.mark.parametrize("strategy", ["basic", "BASIC", " Basic "])
def test_the_strategy_name_is_case_insensitive(strategy):
    assert isinstance(settings(CAMUNDA_AUTH_STRATEGY=strategy, **BASIC).auth, BasicAuth)


def test_an_unknown_strategy_lists_the_valid_ones():
    message = problems(CAMUNDA_AUTH_STRATEGY="KERBEROS")
    assert "NONE, BASIC, OAUTH" in message


@pytest.mark.parametrize("name", ["CAMUNDA_BASIC_AUTH_USERNAME", "CAMUNDA_BASIC_AUTH_PASSWORD"])
def test_half_a_basic_pair_is_an_error_where_the_sdk_alone_would_fall_back_to_no_authentication(name):
    missing = "CAMUNDA_BASIC_AUTH_PASSWORD" if name == "CAMUNDA_BASIC_AUTH_USERNAME" else "CAMUNDA_BASIC_AUTH_USERNAME"
    message = problems(**{name: "x"})
    assert f"{missing} is required" in message


@pytest.mark.parametrize("missing", ["CAMUNDA_CLIENT_ID", "CAMUNDA_CLIENT_SECRET", "CAMUNDA_OAUTH_URL"])
def test_oauth_needs_id_secret_and_token_url(missing):
    env = {k: v for k, v in OAUTH.items() if k != missing}
    message = problems(CAMUNDA_AUTH_STRATEGY="OAUTH", **env)
    assert f"{missing} is required" in message
    assert SECRET not in message


def test_oauth_without_a_token_url_never_falls_back_to_the_saas_login_address():
    message = problems(CAMUNDA_CLIENT_ID="id", CAMUNDA_CLIENT_SECRET=SECRET)
    assert "CAMUNDA_OAUTH_URL is required" in message
    assert "login.cloud.camunda.io" not in message


@pytest.mark.parametrize(
    "url, fragment",
    [
        ("http://idp.example/token", "https"),
        ("idp.example/token", "https://"),
        ("https://client:pw@idp.example/token", "user name or password"),
        ("https://", "no host"),
    ],
)
def test_the_token_url_must_be_https(url, fragment):
    message = problems(CAMUNDA_CLIENT_ID="id", CAMUNDA_CLIENT_SECRET=SECRET, CAMUNDA_OAUTH_URL=url)
    assert "CAMUNDA_OAUTH_URL" in message and fragment in message
    assert SECRET not in message


def test_a_plain_http_token_url_is_accepted_on_loopback_only():
    for host in ("localhost", "127.0.0.1"):
        auth = settings(CAMUNDA_CLIENT_ID="id", CAMUNDA_CLIENT_SECRET=SECRET, CAMUNDA_OAUTH_URL=f"http://{host}:9/token").auth
        assert isinstance(auth, OAuthClientCredentials)


def test_both_groups_without_a_strategy_is_ambiguous():
    message = problems(**BASIC, **OAUTH)
    assert "CAMUNDA_AUTH_STRATEGY" in message
    assert SECRET not in message


def test_a_strategy_contradicting_the_credentials_is_an_error():
    assert "BASIC but CAMUNDA_CLIENT_ID" in problems(CAMUNDA_AUTH_STRATEGY="BASIC", CAMUNDA_CLIENT_ID="x", **BASIC)
    assert "OAUTH but CAMUNDA_BASIC_AUTH_USERNAME" in problems(CAMUNDA_AUTH_STRATEGY="OAUTH", **BASIC, **OAUTH)
    assert "NONE but CAMUNDA_BASIC_AUTH_USERNAME" in problems(CAMUNDA_AUTH_STRATEGY="NONE", **BASIC)


def test_a_group_wins_when_the_strategy_names_it_even_with_the_other_unset():
    assert isinstance(settings(CAMUNDA_AUTH_STRATEGY="OAUTH", **OAUTH).auth, OAuthClientCredentials)
    assert settings(CAMUNDA_AUTH_STRATEGY="NONE").auth == NoAuth()


def test_every_problem_is_reported_not_only_the_first():
    with pytest.raises(ConfigurationError) as caught:
        ConnectionSettings.from_environment({"CAMUNDA_REST_ADDRESS": "nope", "CAMUNDA_BASIC_AUTH_USERNAME": "demo"})
    assert len(caught.value.problems) == 2


def test_the_tenant_is_passed_through_stripped():
    assert settings(CAMUNDA_TENANT_ID=" tenant-a ").tenant_id == "tenant-a"


# --- what leaves this module -----------------------------------------------------------------------------------------

def test_no_secret_is_in_the_printed_form_of_the_settings():
    for env in (BASIC, OAUTH):
        result = settings(**env)
        for text in (repr(result), str(result), repr(result.auth), result.describe()):
            assert SECRET not in text


def test_describe_names_the_mode_and_the_non_secret_parts():
    assert settings().describe() == "http://localhost:8080/v2, authentication NONE"
    assert settings(**BASIC).describe() == "http://localhost:8080/v2, authentication BASIC, user demo"
    assert "client id my-client" in settings(**OAUTH).describe()


def test_describe_warns_about_credentials_over_plain_http_except_on_loopback():
    # Day 27: plain http to another machine is refused unless the operator said the network is trusted, so the warning
    # is for that case: it stays in the log line of a setup that was allowed on purpose.
    trusted = {"CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS": "true"}
    assert "WARNING" in settings(CAMUNDA_REST_ADDRESS="http://camunda.internal:8080", **BASIC, **trusted).describe()
    assert "WARNING" not in settings(CAMUNDA_REST_ADDRESS="http://localhost:8080", **BASIC).describe()
    assert "WARNING" not in settings(CAMUNDA_REST_ADDRESS="https://camunda.example", **BASIC).describe()
    assert "WARNING" not in settings(CAMUNDA_REST_ADDRESS="http://camunda.internal:8080").describe()


def test_sdk_configuration_holds_exactly_what_each_mode_needs():
    assert settings().to_sdk_configuration() == {
        "CAMUNDA_REST_ADDRESS": "http://localhost:8080/v2",
        "CAMUNDA_REST_ADDRESS_EXACT": False,
        "CAMUNDA_AUTH_STRATEGY": "NONE",
        "CAMUNDA_TOKEN_DISK_CACHE_DISABLE": True,
    }
    assert settings(CAMUNDA_TENANT_ID="t", **BASIC).to_sdk_configuration() == {
        "CAMUNDA_REST_ADDRESS": "http://localhost:8080/v2",
        "CAMUNDA_REST_ADDRESS_EXACT": False,
        "CAMUNDA_AUTH_STRATEGY": "BASIC",
        "CAMUNDA_BASIC_AUTH_USERNAME": "demo",
        "CAMUNDA_BASIC_AUTH_PASSWORD": SECRET,
        "CAMUNDA_TOKEN_DISK_CACHE_DISABLE": True,
        "CAMUNDA_TENANT_ID": "t",
    }
    assert settings(**OAUTH).to_sdk_configuration() == {
        "CAMUNDA_REST_ADDRESS": "http://localhost:8080/v2",
        "CAMUNDA_REST_ADDRESS_EXACT": False,
        "CAMUNDA_AUTH_STRATEGY": "OAUTH",
        "CAMUNDA_CLIENT_ID": "my-client",
        "CAMUNDA_CLIENT_SECRET": SECRET,
        "CAMUNDA_OAUTH_URL": OAUTH["CAMUNDA_OAUTH_URL"],
        "CAMUNDA_TOKEN_AUDIENCE": "zeebe.camunda.io",
        "CAMUNDA_TOKEN_DISK_CACHE_DISABLE": True,
    }
