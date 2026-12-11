"""Connection settings for the Camunda 8.10 Python SDK.

The SDK reads CAMUNDA_* variables from the environment by itself. This module reads the same variables first, checks
them, and hands the SDK one explicit configuration for the things it owns (REST address, authentication, tenant).
The explicit configuration wins over the environment inside the SDK, so the values that were checked are the values
that are used. Everything else the SDK reads (TLS, logging, backpressure, worker defaults) is left to the SDK.

Why a layer on top of a client that already reads the environment:

* it fails before the first request and names the variable, without ever printing a secret value;
* it refuses combinations the SDK would resolve silently. With only a user name set, for example, the SDK
  falls back to no authentication instead of complaining;
* it never lets an OAuth client secret travel to an address nobody chose. The SDK's default token URL is the one of
  Camunda SaaS, so a self-managed setup that forgets the URL would send its secret there.

Plain standard library: this module does not import the SDK, so the settings can be tested without it.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import ClassVar, Union
from urllib.parse import urlsplit

REST_ADDRESS = "CAMUNDA_REST_ADDRESS"
REST_ADDRESS_ALIAS = "ZEEBE_REST_ADDRESS"
AUTH_STRATEGY = "CAMUNDA_AUTH_STRATEGY"
BASIC_USERNAME = "CAMUNDA_BASIC_AUTH_USERNAME"
BASIC_PASSWORD = "CAMUNDA_BASIC_AUTH_PASSWORD"
CLIENT_ID = "CAMUNDA_CLIENT_ID"
CLIENT_ID_ALIAS = "CAMUNDA_CLIENT_AUTH_CLIENTID"
CLIENT_SECRET = "CAMUNDA_CLIENT_SECRET"
CLIENT_SECRET_ALIAS = "CAMUNDA_CLIENT_AUTH_CLIENTSECRET"
OAUTH_URL = "CAMUNDA_OAUTH_URL"
TOKEN_AUDIENCE = "CAMUNDA_TOKEN_AUDIENCE"
TENANT_ID = "CAMUNDA_TENANT_ID"
LOAD_ENVFILE = "CAMUNDA_LOAD_ENVFILE"

# Used when nothing is set: the address of a local Camunda 8 Run, as in the SDK's own default.
DEFAULT_REST_ADDRESS = "http://localhost:8080/v2"
# The SDK's own default for the token audience (configuration reference of the 8.10 docs). A test compares it with
# the installed SDK, so a change upstream shows up.
DEFAULT_TOKEN_AUDIENCE = "zeebe.camunda.io"

STRATEGIES = ("NONE", "BASIC", "OAUTH")
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class ConfigurationError(ValueError):
    """The settings are wrong. Carries one message per problem; none of them contains a secret value."""

    def __init__(self, problems: Sequence[str]):
        self.problems = tuple(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class NoAuth:
    """No Authorization header. The default of a local Camunda 8 Run and of Docker Compose."""

    strategy: ClassVar[str] = "NONE"


@dataclass(frozen=True)
class BasicAuth:
    """User name and password, sent as HTTP basic authentication with every request."""

    strategy: ClassVar[str] = "BASIC"
    username: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class OAuthClientCredentials:
    """OAuth 2.0 client credentials. The SDK fetches the token itself and sends it as a bearer token."""

    strategy: ClassVar[str] = "OAUTH"
    client_id: str
    client_secret: str = field(repr=False)
    token_url: str
    audience: str = DEFAULT_TOKEN_AUDIENCE


Authentication = Union[NoAuth, BasicAuth, OAuthClientCredentials]


def _value(env: Mapping[str, str], name: str) -> str | None:
    """A variable's value without surrounding blanks; blank counts as unset (the SDK also strips basic credentials)."""
    raw = env.get(name)
    if raw is None:
        return None
    return raw.strip() or None


def _aliased(env: Mapping[str, str], primary: str, alias: str, problems: list[str]) -> str | None:
    """A variable the SDK knows under two names. Both may be set, but only to the same value."""
    first, second = _value(env, primary), _value(env, alias)
    if first and second and first != second:
        problems.append(f"{primary} and {alias} are both set and differ; set only {primary}")
        return first
    return first or second


def normalize_rest_address(value: str) -> str:
    """The REST address as the SDK will use it: no trailing slash and a final /v2.

    Raises ValueError with a reason that does not repeat the value (an address may carry a password by mistake).
    """
    try:
        parts = urlsplit(value)
        host = parts.hostname
        _ = parts.port  # raises ValueError for a port that is not a number
    except ValueError:
        raise ValueError("is not a valid URL") from None
    if parts.scheme not in ("http", "https"):
        raise ValueError("must start with http:// or https://, for example http://localhost:8080")
    if not host:
        raise ValueError("has no host name")
    if parts.username is not None or parts.password is not None:
        raise ValueError("must not contain a user name or password; use the authentication variables")
    if parts.query or parts.fragment:
        raise ValueError("must not contain a query or a fragment")
    path = parts.path.rstrip("/")
    if not path.endswith("/v2"):
        path += "/v2"
    return f"{parts.scheme}://{parts.netloc}{path}"


def _check_token_url(value: str) -> str | None:
    """Why the token URL cannot be used, or None. The client secret goes to this address, so it must be https
    (plain http only for a loopback address, as in tests and local development)."""
    try:
        parts = urlsplit(value)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        return "is not a valid URL"
    if parts.scheme not in ("http", "https"):
        return "must start with https://"
    if not host:
        return "has no host name"
    if parts.username is not None or parts.password is not None:
        return "must not contain a user name or password"
    if parts.scheme == "http" and host not in LOOPBACK_HOSTS:
        return "must use https, because the client secret is sent to it (plain http is accepted for localhost only)"
    return None


@dataclass(frozen=True)
class ConnectionSettings:
    """Everything needed to build a client: where the cluster is, how to authenticate, which tenant."""

    rest_address: str = DEFAULT_REST_ADDRESS
    auth: Authentication = NoAuth()
    tenant_id: str | None = None

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> ConnectionSettings:
        """Read and check the variables. Raises ConfigurationError listing every problem found."""
        env = os.environ if env is None else env
        problems: list[str] = []

        if _value(env, LOAD_ENVFILE) is not None:
            problems.append(
                f"{LOAD_ENVFILE} is not supported here. Load your .env into the environment instead "
                "(set -a; . ./.env; set +a), so that the values that are checked are the values that are used"
            )

        rest_address = DEFAULT_REST_ADDRESS
        raw_address = _aliased(env, REST_ADDRESS, REST_ADDRESS_ALIAS, problems)
        if raw_address is not None:
            try:
                rest_address = normalize_rest_address(raw_address)
            except ValueError as error:
                problems.append(f"{REST_ADDRESS} {error}")

        auth = cls._read_authentication(env, problems)
        tenant_id = _value(env, TENANT_ID)

        if problems:
            raise ConfigurationError(problems)
        assert auth is not None
        return cls(rest_address=rest_address, auth=auth, tenant_id=tenant_id)

    @staticmethod
    def _read_authentication(env: Mapping[str, str], problems: list[str]) -> Authentication | None:
        username, password = _value(env, BASIC_USERNAME), _value(env, BASIC_PASSWORD)
        client_id = _aliased(env, CLIENT_ID, CLIENT_ID_ALIAS, problems)
        client_secret = _aliased(env, CLIENT_SECRET, CLIENT_SECRET_ALIAS, problems)
        oauth_url, audience = _value(env, OAUTH_URL), _value(env, TOKEN_AUDIENCE)

        basic_set = [name for name, value in ((BASIC_USERNAME, username), (BASIC_PASSWORD, password)) if value]
        oauth_set = [
            name
            for name, value in (
                (CLIENT_ID, client_id), (CLIENT_SECRET, client_secret), (OAUTH_URL, oauth_url), (TOKEN_AUDIENCE, audience)
            )
            if value
        ]

        requested = _value(env, AUTH_STRATEGY)
        if requested is not None:
            strategy = requested.upper()
            if strategy not in STRATEGIES:
                problems.append(f"{AUTH_STRATEGY} must be one of {', '.join(STRATEGIES)}")
                return None
        elif basic_set and oauth_set:
            problems.append(
                f"both basic ({', '.join(basic_set)}) and OAuth ({', '.join(oauth_set)}) variables are set; "
                f"set {AUTH_STRATEGY} to BASIC or OAUTH and unset the other group"
            )
            return None
        elif basic_set:
            strategy = "BASIC"
        elif oauth_set:
            strategy = "OAUTH"
        else:
            strategy = "NONE"

        if strategy == "NONE":
            if basic_set or oauth_set:
                problems.append(f"{AUTH_STRATEGY} is NONE but {', '.join(basic_set + oauth_set)} is set; unset it or choose a strategy")
            return NoAuth()

        if strategy == "BASIC":
            if oauth_set:
                problems.append(f"{AUTH_STRATEGY} is BASIC but {', '.join(oauth_set)} is set; unset it or use OAUTH")
            for name, value in ((BASIC_USERNAME, username), (BASIC_PASSWORD, password)):
                if not value:
                    problems.append(f"{name} is required for BASIC authentication")
            if username and password:
                return BasicAuth(username=username, password=password)
            return None

        # OAUTH
        if basic_set:
            problems.append(f"{AUTH_STRATEGY} is OAUTH but {', '.join(basic_set)} is set; unset it or use BASIC")
        for name, value in ((CLIENT_ID, client_id), (CLIENT_SECRET, client_secret), (OAUTH_URL, oauth_url)):
            if not value:
                problems.append(f"{name} is required for OAUTH authentication")
        if oauth_url:
            reason = _check_token_url(oauth_url)
            if reason:
                problems.append(f"{OAUTH_URL} {reason}")
        if client_id and client_secret and oauth_url and not _check_token_url(oauth_url):
            return OAuthClientCredentials(
                client_id=client_id,
                client_secret=client_secret,
                token_url=oauth_url,
                audience=audience or DEFAULT_TOKEN_AUDIENCE,
            )
        return None

    def to_sdk_configuration(self) -> dict[str, object]:
        """The explicit configuration for CamundaClient(configuration=...). Keys are the SDK's own variable names."""
        configuration: dict[str, object] = {
            REST_ADDRESS: self.rest_address,
            # The address is already normalized; say so instead of leaving it to a variable of the environment.
            "CAMUNDA_REST_ADDRESS_EXACT": False,
            AUTH_STRATEGY: self.auth.strategy,
        }
        if isinstance(self.auth, BasicAuth):
            configuration[BASIC_USERNAME] = self.auth.username
            configuration[BASIC_PASSWORD] = self.auth.password
        elif isinstance(self.auth, OAuthClientCredentials):
            configuration[CLIENT_ID] = self.auth.client_id
            configuration[CLIENT_SECRET] = self.auth.client_secret
            configuration[OAUTH_URL] = self.auth.token_url
            # Always explicit: a blank TOKEN_AUDIENCE in the environment would otherwise reach the SDK as an empty value.
            configuration[TOKEN_AUDIENCE] = self.auth.audience
        if self.tenant_id:
            configuration[TENANT_ID] = self.tenant_id
        return configuration

    def describe(self) -> str:
        """One line for a log: where, how, never a secret."""
        parts = [self.rest_address, f"authentication {self.auth.strategy}"]
        if isinstance(self.auth, BasicAuth):
            parts.append(f"user {self.auth.username}")
        elif isinstance(self.auth, OAuthClientCredentials):
            parts.append(f"client id {self.auth.client_id}, token URL {self.auth.token_url}, audience {self.auth.audience}")
        if self.tenant_id:
            parts.append(f"tenant {self.tenant_id}")
        host = urlsplit(self.rest_address).hostname
        if self.auth.strategy != "NONE" and self.rest_address.startswith("http://") and host not in LOOPBACK_HOSTS:
            parts.append("WARNING: credentials travel over plain http")
        return ", ".join(parts)
