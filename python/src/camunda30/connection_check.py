"""Connect to a Camunda 8.10 cluster and print its topology.

    python -m camunda30.connection_check            # or: camunda30-check
    python -m camunda30.connection_check --timeout 5

Exit codes: 0 connected, 1 the request failed, 2 the settings are wrong. Nothing here prints a secret.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any, TextIO

import httpx
from camunda_orchestration_sdk.errors import ApiError, MissingRequiredFieldError

from .client_factory import DEFAULT_TIMEOUT_SECONDS, build_client
from .config import ConfigurationError, ConnectionSettings

EXIT_OK = 0
EXIT_REQUEST_FAILED = 1
EXIT_BAD_SETTINGS = 2

ClientFactory = Callable[..., Any]


def summarize(topology: Any) -> str:
    """One line from a TopologyResponse."""
    return (
        f"connected: gateway {topology.gateway_version}, {len(topology.brokers)} broker(s), "
        f"{topology.partitions_count} partition(s), replication factor {topology.replication_factor}"
    )


def _explain_api_error(error: ApiError) -> str:
    """The status and a hint. The response body is left out: it can echo what the request contained."""
    hints = {
        401: "the cluster did not accept the credentials; check the user or client id and secret, and that "
        "CAMUNDA_AUTH_STRATEGY matches how the cluster authenticates",
        403: "authenticated, but not allowed to do this",
        404: "no such endpoint; check that CAMUNDA_REST_ADDRESS points at the Orchestration Cluster REST API",
    }
    hint = hints.get(error.status_code, "see the response body in a debugger or the cluster log")
    return f"request failed: HTTP {error.status_code}: {hint}"


def _explain_http_error(error: httpx.HTTPError) -> str:
    if isinstance(error, httpx.HTTPStatusError):  # the token endpoint refused: say who, not the URL
        return f"request failed: the token endpoint answered HTTP {error.response.status_code}; check the client id, secret and audience"
    if isinstance(error, httpx.TimeoutException):
        return "request failed: timed out; is the cluster reachable and CAMUNDA_REST_ADDRESS right?"
    return f"request failed: {type(error).__name__}: {error}. Is the cluster running and CAMUNDA_REST_ADDRESS right?"


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    client_factory: ClientFactory = build_client,
) -> int:
    parser = argparse.ArgumentParser(prog="camunda30-check", description="Connect to Camunda 8.10 and print the topology.")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS, metavar="SECONDS",
                        help=f"per-request timeout, default {DEFAULT_TIMEOUT_SECONDS:g}")
    args = parser.parse_args(argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr

    try:
        settings = ConnectionSettings.from_environment(env, secret_files=True)
    except ConfigurationError as error:
        for problem in error.problems:
            print(f"settings: {problem}", file=err)
        return EXIT_BAD_SETTINGS

    print(f"connecting with {settings.describe()}", file=out)
    try:
        client = client_factory(settings, timeout_seconds=args.timeout)
    except ValueError as error:  # the SDK refused something these settings let through
        print(f"settings: the SDK rejected the configuration: {error}", file=err)
        return EXIT_BAD_SETTINGS

    try:
        with client:
            topology = client.get_topology()
    except ApiError as error:
        print(_explain_api_error(error), file=err)
        return EXIT_REQUEST_FAILED
    except httpx.HTTPError as error:
        print(_explain_http_error(error), file=err)
        return EXIT_REQUEST_FAILED
    except MissingRequiredFieldError as error:  # a KeyError subclass: the answer lacks a field this SDK major requires
        reason = error.args[0] if error.args else "a required field is missing"
        print(f"request failed: the response does not match this SDK version: {reason}", file=err)
        return EXIT_REQUEST_FAILED
    except ValueError as error:  # for example an OAuth token response without a token
        print(f"request failed: {error}", file=err)
        return EXIT_REQUEST_FAILED

    print(summarize(topology), file=out)
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
