"""Build a Camunda client from checked settings.

The explicit configuration is passed to the SDK, which merges it over the environment (explicit wins), so a stray
CAMUNDA_* variable for something these settings own cannot change the result.
"""

from __future__ import annotations

from typing import Any, cast

import httpx
from camunda_orchestration_sdk import CamundaAsyncClient, CamundaClient

from .config import ConnectionSettings

DEFAULT_TIMEOUT_SECONDS = 30.0


def _configuration(settings: ConnectionSettings) -> Any:
    # The SDK types this as a TypedDict with the same keys; a plain dict is accepted at run time.
    return cast(Any, settings.to_sdk_configuration())


def build_client(settings: ConnectionSettings, *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> CamundaClient:
    """The synchronous client. Use it as a context manager so the connection pool is closed."""
    return CamundaClient(configuration=_configuration(settings), timeout=httpx.Timeout(timeout_seconds))


def build_async_client(
    settings: ConnectionSettings, *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
) -> CamundaAsyncClient:
    """The asynchronous client, for FastAPI, asyncio code and (from day 16) job workers."""
    return CamundaAsyncClient(configuration=_configuration(settings), timeout=httpx.Timeout(timeout_seconds))
