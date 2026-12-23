"""A customer verification REST API: FastAPI in front of the day 16 rules and the day 9 process.

    camunda30-api                      # or: python -m camunda30.api
    camunda30-api --port 9000

* POST /customers/verify          runs the rules now and answers. No cluster involved.
* POST /customers/verifications   starts one "customer-validation" process instance and answers 202 with its key.
                                  A "validate-customer" worker (day 16 or 17) does the work.
* GET  /health                    this program is up. It says nothing about the cluster.

The connection settings come from the environment (day 15) and are checked at start. One SDK client is opened when
the application starts and closed when it shuts down.

The API has no authentication of its own (day 27). It listens on 127.0.0.1 unless told otherwise.

Exit codes: 0 stopped with Ctrl-C, 2 the settings are wrong. The rest is uvicorn's doing: 3 it could not start (for
example because the port is taken), and after SIGTERM it shuts down and then ends by that signal (143 in a shell).
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, Any, TextIO

import httpx
import uvicorn
from camunda_orchestration_sdk import (
    CamundaAsyncClient,
    ProcessCreationById,
    ProcessDefinitionId,
    ProcessInstanceCreationInstructionBaseVariables,
)
from camunda_orchestration_sdk.errors import ApiError, MissingRequiredFieldError
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from .client_factory import build_async_client
from .config import LOOPBACK_HOSTS, ConfigurationError, ConnectionSettings
from .customer_validation import validate_customer
from .customer_validation_worker import CUSTOMER_VARIABLE

# The process of bpmn/day09_customer_validation.bpmn.
PROCESS_ID = "customer-validation"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000

EXIT_OK = 0
EXIT_BAD_SETTINGS = 2

MAYBE_STARTED = "no usable answer from the cluster; the process may have been started, check before repeating"

# Named in full: with "python -m camunda30.api" the module is called "__main__".
log = logging.getLogger("camunda30.api")

ClientFactory = Callable[[ConnectionSettings], Any]


class Customer(BaseModel):
    """The request body. JSON names are camelCase (as in the process variables), Python names are snake_case.

    Pydantic checks the shape: the four fields are there, are text, are not absurdly long, and there are no others.
    Whether the values are acceptable is decided by validate_customer(), the rules the workers use.

    The length limits do a second job: a field with one also refuses half a surrogate pair (JSON can spell
    "\\ud800", which cannot be written out again).
    """

    model_config = ConfigDict(alias_generator=to_camel, extra="forbid")

    customer_id: str = Field(max_length=100)
    name: str = Field(max_length=200)
    email: str = Field(max_length=254)
    country: str = Field(max_length=100)

    def as_variable(self) -> dict[str, str]:
        """The object the process expects in its "customer" variable."""
        return self.model_dump(by_alias=True)


class _Answer(BaseModel):
    """A response body: built here with the Python names, written to JSON with the camelCase ones."""

    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True, validate_by_alias=True)


class Verification(_Answer):
    """The two names a worker writes into the process."""

    customer_valid: bool
    customer_validation_errors: list[str]


class VerificationStarted(_Answer):
    """Which process instance to look for, for example in Operate."""

    process_instance_key: str
    process_definition_id: str
    process_definition_version: int


def camunda_client(request: Request) -> CamundaAsyncClient:
    """The client the lifespan opened. A test can replace it through app.dependency_overrides."""
    return request.app.state.camunda


Camunda = Annotated[CamundaAsyncClient, Depends(camunda_client)]

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "up"}


@router.post("/customers/verify")
async def verify(customer: Customer) -> Verification:
    """Apply the rules now. A customer that breaks one is a normal answer (200), not an HTTP error."""
    errors = validate_customer(customer.as_variable())
    return Verification(customer_valid=not errors, customer_validation_errors=errors)


@router.post("/customers/verifications", status_code=202)
async def start_verification(customer: Customer, client: Camunda) -> VerificationStarted:
    """Start a process instance for this customer. 202: the instance exists, the verification is still to come."""
    instruction = ProcessCreationById(
        process_definition_id=ProcessDefinitionId(PROCESS_ID),
        variables=ProcessInstanceCreationInstructionBaseVariables.from_dict(
            {CUSTOMER_VARIABLE: customer.as_variable()}
        ),
    )
    try:
        created = await client.create_process_instance(data=instruction)
    except (ApiError, httpx.HTTPError, MissingRequiredFieldError, ValueError) as error:
        status, detail = cluster_problem(error)
        # The class and the status only: the messages of these exceptions can carry request or response content.
        log.warning("could not start %s: %s, answering %s", PROCESS_ID, type(error).__name__, status)
        raise HTTPException(status_code=status, detail=detail) from error
    log.info("started %s, process instance %s", PROCESS_ID, created.process_instance_key)
    return VerificationStarted(
        process_instance_key=created.process_instance_key,
        process_definition_id=created.process_definition_id,
        process_definition_version=created.process_definition_version,
    )


def cluster_problem(error: Exception) -> tuple[int, str]:
    """The status and message for a call to the cluster that failed.

    The caller of this API did nothing wrong, so none of these is a 4xx. The cluster's response body is never passed
    on: it can repeat what was sent.
    """
    if isinstance(error, ApiError):
        if error.status_code == 404:
            return 503, f"the cluster did not find the process '{PROCESS_ID}'; is it deployed?"
        if error.status_code in (429, 503):
            return 503, "the cluster is unavailable or is pushing back; try again later"
        if error.status_code == 504:
            return 504, MAYBE_STARTED
        return 502, f"the cluster refused the request (HTTP {error.status_code})"
    if isinstance(error, httpx.HTTPStatusError):  # from the token endpoint, before anything reached the cluster
        return 502, "could not get an access token for the cluster"
    if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout)):  # nothing was sent
        return 503, "the cluster cannot be reached"
    if isinstance(error, httpx.HTTPError):
        return 504, MAYBE_STARTED
    return 502, "the answer of the cluster or token endpoint could not be read"


async def _reject_request(request: Request, error: RequestValidationError) -> JSONResponse:
    """422 without the submitted values. FastAPI's default answer repeats them ("input" and "ctx")."""
    problems = [{"loc": entry["loc"], "msg": entry["msg"], "type": entry["type"]} for entry in error.errors()]
    return JSONResponse(status_code=422, content={"detail": problems})


def create_app(
    settings: ConnectionSettings | None = None, *, client_factory: ClientFactory = build_async_client
) -> FastAPI:
    """The application. Without settings it reads the environment when it starts, so that
    "uvicorn --factory camunda30.api:create_app" works too."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved = settings if settings is not None else ConnectionSettings.from_environment(secret_files=True)
        # Opening the client sends nothing, so the API starts even when the cluster is down.
        async with client_factory(resolved) as client:
            app.state.camunda = client
            yield

    app = FastAPI(title="Customer verification", version="0.1.0", lifespan=lifespan)
    app.include_router(router)
    app.add_exception_handler(RequestValidationError, _reject_request)
    return app


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    run: Callable[..., None] = uvicorn.run,
) -> int:
    parser = argparse.ArgumentParser(
        prog="camunda30-api", description="Serve the customer verification API until stopped."
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"address to listen on, default {DEFAULT_HOST}")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port to listen on, default {DEFAULT_PORT}")
    args = parser.parse_args(argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr

    try:
        settings = ConnectionSettings.from_environment(env, secret_files=True)
    except ConfigurationError as error:
        for problem in error.problems:
            print(f"settings: {problem}", file=err)
        return EXIT_BAD_SETTINGS

    if args.host not in LOOPBACK_HOSTS:
        print(f"warning: this API has no authentication and listens on {args.host}", file=err)
    print(f"customer verification API, cluster {settings.describe()}", file=out, flush=True)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(name)s: %(message)s")
    run(create_app(settings), host=args.host, port=args.port)
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
