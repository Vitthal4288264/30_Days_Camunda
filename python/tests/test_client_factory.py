"""The real SDK (camunda-orchestration-sdk, pinned in pyproject.toml) built from the settings. No request is sent."""

import asyncio

import pytest
from camunda_orchestration_sdk import CamundaClient
from camunda_orchestration_sdk.runtime.configuration_resolver import CamundaSdkConfiguration

from camunda30.client_factory import build_async_client, build_client
from camunda30.config import DEFAULT_TOKEN_AUDIENCE, ConnectionSettings

BASIC = {"CAMUNDA_BASIC_AUTH_USERNAME": "demo", "CAMUNDA_BASIC_AUTH_PASSWORD": "pw-for-tests"}
OAUTH = {"CAMUNDA_CLIENT_ID": "id", "CAMUNDA_CLIENT_SECRET": "secret-for-tests", "CAMUNDA_OAUTH_URL": "https://idp.example/token"}


def provider_name(client) -> str:
    return type(client.auth_provider).__name__


def test_the_default_token_audience_is_the_one_the_installed_sdk_uses():
    assert CamundaSdkConfiguration.model_fields["CAMUNDA_TOKEN_AUDIENCE"].default == DEFAULT_TOKEN_AUDIENCE


@pytest.mark.parametrize(
    "env, strategy, provider",
    [({}, "NONE", "NullAuthProvider"), (BASIC, "BASIC", "BasicAuthProvider"), (OAUTH, "OAUTH", "OAuthClientCredentialsAuthProvider")],
)
def test_each_mode_builds_a_client_with_the_matching_authentication(env, strategy, provider):
    settings = ConnectionSettings.from_environment({"CAMUNDA_REST_ADDRESS": "https://cluster.example/abc", **env})
    with build_client(settings) as client:
        assert client.configuration.CAMUNDA_AUTH_STRATEGY == strategy
        assert provider_name(client) == provider
        assert client.configuration.CAMUNDA_REST_ADDRESS == "https://cluster.example/abc/v2" == settings.rest_address


@pytest.mark.parametrize("given", ["http://localhost:8080", "http://localhost:8080/", "http://localhost:8080/v2", "https://c.example/abc-1"])
def test_the_address_the_settings_computed_is_the_address_the_sdk_ends_up_with(given):
    settings = ConnectionSettings.from_environment({"CAMUNDA_REST_ADDRESS": given})
    with build_client(settings) as client:
        assert client.configuration.CAMUNDA_REST_ADDRESS == settings.rest_address


def test_explicit_settings_win_over_stray_variables_that_appear_after_they_were_checked(monkeypatch):
    settings = ConnectionSettings.from_environment({"CAMUNDA_REST_ADDRESS": "http://localhost:8080"})
    monkeypatch.setenv("ZEEBE_REST_ADDRESS", "http://elsewhere.invalid:9")
    monkeypatch.setenv("CAMUNDA_REST_ADDRESS_EXACT", "true")
    monkeypatch.setenv("CAMUNDA_CLIENT_AUTH_CLIENTID", "stray-id")
    monkeypatch.setenv("CAMUNDA_TENANT_ID", "stray-tenant")
    with build_client(settings) as client:
        assert client.configuration.CAMUNDA_REST_ADDRESS == "http://localhost:8080/v2"
        assert client.configuration.CAMUNDA_AUTH_STRATEGY == "NONE"
        assert provider_name(client) == "NullAuthProvider"


def test_a_blank_audience_in_the_environment_does_not_reach_the_token_request(monkeypatch):
    settings = ConnectionSettings.from_environment({**OAUTH})
    monkeypatch.setenv("CAMUNDA_TOKEN_AUDIENCE", "")
    with build_client(settings) as client:
        assert client.configuration.CAMUNDA_TOKEN_AUDIENCE == DEFAULT_TOKEN_AUDIENCE


def test_characterization_the_sdk_alone_ignores_half_a_basic_pair_and_runs_without_authentication(monkeypatch):
    """What the settings layer exists to prevent. If an SDK release changes this, the test says so."""
    monkeypatch.setenv("CAMUNDA_BASIC_AUTH_USERNAME", "demo")
    with CamundaClient() as client:
        assert client.configuration.CAMUNDA_AUTH_STRATEGY == "NONE"


def test_characterization_the_sdk_alone_would_send_a_secret_to_the_saas_login_address_by_default(monkeypatch):
    monkeypatch.setenv("CAMUNDA_CLIENT_ID", "id")
    monkeypatch.setenv("CAMUNDA_CLIENT_SECRET", "secret-for-tests")
    with CamundaClient() as client:
        assert client.configuration.CAMUNDA_AUTH_STRATEGY == "OAUTH"
        assert client.configuration.CAMUNDA_OAUTH_URL == "https://login.cloud.camunda.io/oauth/token"


def test_the_tenant_reaches_the_sdk_configuration():
    settings = ConnectionSettings.from_environment({"CAMUNDA_TENANT_ID": "tenant-a"})
    with build_client(settings) as client:
        assert client.configuration.CAMUNDA_TENANT_ID == "tenant-a"
        assert client.configuration.CAMUNDA_TENANT_IDS == ["tenant-a"]


def test_the_async_client_is_built_from_the_same_settings():
    settings = ConnectionSettings.from_environment({**BASIC, "CAMUNDA_REST_ADDRESS": "http://localhost:8080"})

    async def build() -> tuple[str, str]:
        async with build_async_client(settings) as client:
            return client.configuration.CAMUNDA_REST_ADDRESS, type(client.auth_provider).__name__

    assert asyncio.run(build()) == ("http://localhost:8080/v2", "BasicAuthProvider")
