"""Deploy, run and troubleshoot the week 1 loan approval process over the Camunda 8.10 Orchestration Cluster REST API.

Standard library only. Every command except `deploy --dry-run` needs a running cluster.

    python tools/camunda_ops.py deploy --dry-run
    python tools/camunda_ops.py deploy
    python tools/camunda_ops.py start --variables @application.json
    python tools/camunda_ops.py incidents

Settings come from environment variables. The names are this script's own, see .env.example:

    CAMUNDA_REST_URL      base URL including /v2, default http://localhost:8080/v2
    CAMUNDA_ACCESS_TOKEN  sent as a bearer token (how you get one depends on your identity provider)
    CAMUNDA_USERNAME      with CAMUNDA_PASSWORD, sent as basic authentication
    CAMUNDA_PASSWORD

With none of the last three set, no Authorization header is sent. That fits the default local Camunda 8 Run.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

from validate_bpmn import validate_bpmn

DEFAULT_URL = "http://localhost:8080/v2"
PROCESS_ID = "loan-approval-week1"
MODEL_NAME = "day07_loan_approval_week1.bpmn"
BACKPRESSURE = "RESOURCE_EXHAUSTED"


class OpsError(Exception):
    """Something to show the user: a bad setting, bad input, or a request the cluster did not accept."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect, so an Authorization header cannot be carried to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def settings(env: Mapping[str, str]) -> tuple[str, dict[str, str]]:
    """Base URL and authentication headers from the environment."""
    base = (env.get("CAMUNDA_REST_URL") or DEFAULT_URL).rstrip("/")
    if urllib.parse.urlsplit(base).scheme not in ("http", "https"):
        raise OpsError(f"CAMUNDA_REST_URL must start with http:// or https://, got '{base}'")
    token = env.get("CAMUNDA_ACCESS_TOKEN")
    user, password = env.get("CAMUNDA_USERNAME"), env.get("CAMUNDA_PASSWORD")
    if token:
        return base, {"Authorization": f"Bearer {token}"}
    if bool(user) != bool(password):
        raise OpsError("set both CAMUNDA_USERNAME and CAMUNDA_PASSWORD, or neither")
    if user:
        pair = base64.b64encode(f"{user}:{password}".encode()).decode()
        return base, {"Authorization": f"Basic {pair}"}
    return base, {}


class Client:
    def __init__(self, base_url: str, headers: Mapping[str, str] | None = None, *, timeout: float = 30.0,
                 attempts: int = 4, sleep: Callable[[float], None] = time.sleep):
        self.base_url = base_url.rstrip("/")
        self.headers = dict(headers or {})
        self.timeout, self.attempts, self.sleep = timeout, attempts, sleep
        handlers: list[urllib.request.BaseHandler] = [_NoRedirect()]
        if urllib.parse.urlsplit(self.base_url).hostname in ("localhost", "127.0.0.1", "::1"):
            handlers.append(urllib.request.ProxyHandler({}))  # a local cluster is never behind a proxy
        self.opener = urllib.request.build_opener(*handlers)

    def call(self, method: str, path: str, payload: object | None = None, *,
             raw: bytes | None = None, content_type: str = "application/json") -> dict | None:
        """One request. Returns the decoded JSON body, or None when there is none (204).

        A 503 whose problem title contains RESOURCE_EXHAUSTED is backpressure; the docs recommend retrying
        those after a backoff. Nothing else is retried, so a command is never silently sent twice.
        """
        body = raw if raw is not None else None if payload is None else json.dumps(payload).encode()
        headers = {"Accept": "application/json", **self.headers}
        if body is not None:
            headers["Content-Type"] = content_type
        url = self.base_url + path
        for attempt in range(1, self.attempts + 1):
            request = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    text = response.read()
                return json.loads(text) if text.strip() else None
            except urllib.error.HTTPError as err:
                title, detail = _problem(err.read())
                if err.code == 503 and BACKPRESSURE in title and attempt < self.attempts:
                    self.sleep(2.0 ** (attempt - 1))
                    continue
                raise OpsError(f"{method} {url} -> HTTP {err.code} {title or err.reason}: {detail}".rstrip(": ")) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
                reason = getattr(err, "reason", err)
                raise OpsError(f"cannot reach {url}: {reason}. Is the cluster running?") from None
            except json.JSONDecodeError:
                raise OpsError(f"{method} {url} did not answer with JSON. Is CAMUNDA_REST_URL right?") from None
        raise OpsError("no attempts configured")


def _problem(body: bytes) -> tuple[str, str]:
    """Title and detail of an application/problem+json error body, tolerating anything else."""
    try:
        data = json.loads(body)
        return str(data.get("title", "")), str(data.get("detail", ""))
    except (ValueError, AttributeError):
        return "", body.decode(errors="replace")[:300]


# ---- deployment --------------------------------------------------------------------------------------


def default_model() -> Path:
    """The week 1 model: next to this file in a Day-7 snapshot, or in bpmn/ from the repo's tools/ folder."""
    here = Path(__file__).resolve().parent
    for candidate in (here / MODEL_NAME, here.parent / "bpmn" / MODEL_NAME):
        if candidate.is_file():
            return candidate
    raise OpsError(f"cannot find {MODEL_NAME}, pass the file to deploy")


def checked_resources(paths: list[Path]) -> list[tuple[str, bytes]]:
    """Read the files to deploy; refuse BPMN files the structural validator rejects."""
    resources = []
    for path in paths:
        if not path.is_file():
            raise OpsError(f"no such file: {path}")
        content = path.read_bytes()
        if path.suffix == ".bpmn":
            problems = validate_bpmn(content.decode("utf-8"))
            if problems:
                raise OpsError(f"{path} failed validation:\n  " + "\n  ".join(problems))
        resources.append((path.name, content))
    return resources


def multipart(resources: list[tuple[str, bytes]], boundary: str | None = None) -> tuple[str, bytes]:
    """A multipart/form-data body with one `resources` part per file, as the deploy endpoint takes it."""
    boundary = boundary or uuid.uuid4().hex
    parts = []
    for name, content in resources:
        if any(c in name for c in '"\r\n'):
            raise OpsError(f"cannot send a file named {name!r}")
        head = (f'--{boundary}\r\nContent-Disposition: form-data; name="resources"; filename="{name}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n")
        parts.append(head.encode() + content + b"\r\n")
    return f"multipart/form-data; boundary={boundary}", b"".join(parts) + f"--{boundary}--\r\n".encode()


def deploy(client: Client, paths: list[Path]) -> dict:
    content_type, body = multipart(checked_resources(paths))
    return client.call("POST", "/deployments", raw=body, content_type=content_type)


# ---- everything else ---------------------------------------------------------------------------------


def _key(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def search(client: Client, kind: str, criteria: dict) -> list[dict]:
    """First page (up to 50 items) of a search. Search endpoints are eventually consistent."""
    body = {"filter": {k: v for k, v in criteria.items() if v is not None}, "page": {"limit": 50}}
    return client.call("POST", f"/{kind}/search", body)["items"]


def start(client: Client, process_id: str, variables: dict) -> dict:
    return client.call("POST", "/process-instances", {"processDefinitionId": process_id, "variables": variables})


def set_variables(client: Client, scope_key: str, variables: dict, local: bool = False) -> None:
    client.call("PUT", f"/element-instances/{_key(scope_key)}/variables", {"variables": variables, "local": local})


def resolve(client: Client, incident_key: str, job_key: str | None = None, retries: int = 3) -> None:
    """Resolve an incident. For a job incident pass the job key so the job gets retries again first."""
    if job_key:
        if retries < 1:
            raise OpsError("--retries must be at least 1")
        client.call("PATCH", f"/jobs/{_key(job_key)}", {"changeset": {"retries": retries}})
    client.call("POST", f"/incidents/{_key(incident_key)}/resolution", {})


def activate(client: Client, job_type: str, max_jobs: int, timeout_ms: int, worker: str = "camunda-ops") -> list[dict]:
    body = {"type": job_type, "worker": worker, "timeout": timeout_ms, "maxJobsToActivate": max_jobs}
    return client.call("POST", "/jobs/activation", body)["jobs"]


def complete_job(client: Client, job_key: str, variables: dict) -> None:
    client.call("POST", f"/jobs/{_key(job_key)}/completion", {"variables": variables})


def fail_job(client: Client, job_key: str, retries: int, message: str, backoff_ms: int = 0) -> None:
    body = {"retries": retries, "errorMessage": message, "retryBackOff": backoff_ms}
    client.call("POST", f"/jobs/{_key(job_key)}/failure", body)


def throw_error(client: Client, job_key: str, error_code: str, message: str) -> None:
    client.call("POST", f"/jobs/{_key(job_key)}/error", {"errorCode": error_code, "errorMessage": message})


def complete_task(client: Client, user_task_key: str, variables: dict) -> None:
    client.call("POST", f"/user-tasks/{_key(user_task_key)}/completion", {"variables": variables})


def publish(client: Client, name: str, correlation_key: str, ttl_ms: int, variables: dict) -> dict:
    body = {"name": name, "correlationKey": correlation_key, "timeToLive": ttl_ms, "variables": variables}
    return client.call("POST", "/messages/publication", body)


def cancel(client: Client, instance_key: str) -> None:
    client.call("POST", f"/process-instances/{_key(instance_key)}/cancellation", {})


# ---- command line ------------------------------------------------------------------------------------


def json_object(text: str) -> dict:
    """A JSON object given inline, or read from a file with @path."""
    try:
        if text.startswith("@"):
            text = Path(text[1:]).read_text(encoding="utf-8")
        value = json.loads(text)
    except (OSError, ValueError) as err:
        raise OpsError(f"cannot read variables: {err}") from None
    if not isinstance(value, dict):
        raise OpsError("variables must be a JSON object")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="camunda_ops.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name: str, text: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, help=text, description=text)

    command("topology", "show the cluster topology, a quick check that the API answers")
    p = command("deploy", "validate and deploy resources (default: the week 1 loan approval model)")
    p.add_argument("files", nargs="*", type=Path)
    p.add_argument("--dry-run", action="store_true", help="validate and show what would be sent, no network")
    p = command("start", "start a process instance of the latest version")
    p.add_argument("--process-id", default=PROCESS_ID)
    p.add_argument("--variables", required=True, help="JSON object, or @file.json")
    p = command("instances", "list active process instances")
    p.add_argument("--process-id", default=PROCESS_ID)
    p.add_argument("--with-incidents", action="store_true")
    p = command("incidents", "list active incidents")
    p.add_argument("--instance", help="process instance key")
    p = command("jobs", "list jobs, to see what an instance is waiting for")
    p.add_argument("--instance", help="process instance key")
    p.add_argument("--type", help="job type")
    p = command("tasks", "list open user tasks")
    p.add_argument("--instance", help="process instance key")
    p = command("activate", "activate jobs by hand, standing in for a worker")
    p.add_argument("type")
    p.add_argument("--max", type=int, default=1)
    p.add_argument("--timeout-ms", type=int, default=300_000)
    p = command("complete-job", "complete an activated job")
    p.add_argument("job_key")
    p.add_argument("--variables", default="{}", help="JSON object, or @file.json")
    p = command("fail-job", "report a technical failure; zero retries left raises an incident")
    p.add_argument("job_key")
    p.add_argument("--retries", type=int, required=True, help="retries left after this failure")
    p.add_argument("--message", required=True)
    p.add_argument("--backoff-ms", type=int, default=0)
    p = command("throw-error", "report a business error that a BPMN error event can catch")
    p.add_argument("job_key")
    p.add_argument("error_code")
    p.add_argument("--message", default="")
    p = command("complete-task", "complete a user task")
    p.add_argument("user_task_key")
    p.add_argument("--variables", required=True, help="JSON object, or @file.json")
    p = command("set-variables", "set variables on an instance or element instance")
    p.add_argument("scope_key", help="process instance key or element instance key")
    p.add_argument("--variables", required=True, help="JSON object, or @file.json")
    p.add_argument("--local", action="store_true", help="keep them in exactly this scope")
    p = command("resolve", "resolve an incident (fix the cause first)")
    p.add_argument("incident_key")
    p.add_argument("--job", help="job key of a job incident, to give the job retries before resolving")
    p.add_argument("--retries", type=int, default=3)
    p = command("publish", "publish a message, buffered for --ttl-ms milliseconds")
    p.add_argument("name")
    p.add_argument("correlation_key")
    p.add_argument("--ttl-ms", type=int, default=3_600_000)
    p.add_argument("--variables", default="{}", help="JSON object, or @file.json")
    p = command("cancel", "cancel a running process instance")
    p.add_argument("instance_key")
    return parser


def _pick(items: list[dict], *fields: str) -> list[dict]:
    return [{f: item.get(f) for f in fields} for item in items]


def run(args: argparse.Namespace, client: Client) -> object:
    """Run one parsed command and return what should be printed."""
    c = args.command
    if c == "topology":
        return client.call("GET", "/topology")
    if c == "deploy":
        return deploy(client, args.files or [default_model()])
    if c == "start":
        return start(client, args.process_id, json_object(args.variables))
    if c == "instances":
        found = search(client, "process-instances", {
            "processDefinitionId": args.process_id, "state": "ACTIVE",
            "hasIncident": True if args.with_incidents else None})
        return _pick(found, "processInstanceKey", "processDefinitionVersion", "state", "hasIncident", "startDate")
    if c == "incidents":
        found = search(client, "incidents", {"state": "ACTIVE", "processInstanceKey": args.instance})
        return _pick(found, "incidentKey", "errorType", "elementId", "jobKey", "elementInstanceKey",
                     "processInstanceKey", "errorMessage")
    if c == "jobs":
        found = search(client, "jobs", {"processInstanceKey": args.instance, "type": args.type})
        return _pick(found, "jobKey", "type", "state", "retries", "elementId", "processInstanceKey", "errorMessage")
    if c == "tasks":
        found = search(client, "user-tasks", {"state": "CREATED", "processInstanceKey": args.instance})
        return _pick(found, "userTaskKey", "name", "elementId", "candidateGroups", "elementInstanceKey",
                     "processInstanceKey")
    if c == "activate":
        found = activate(client, args.type, args.max, args.timeout_ms)
        return _pick(found, "jobKey", "type", "retries", "elementId", "elementInstanceKey", "processInstanceKey",
                     "variables")
    if c == "complete-job":
        return complete_job(client, args.job_key, json_object(args.variables))
    if c == "fail-job":
        return fail_job(client, args.job_key, args.retries, args.message, args.backoff_ms)
    if c == "throw-error":
        return throw_error(client, args.job_key, args.error_code, args.message)
    if c == "complete-task":
        return complete_task(client, args.user_task_key, json_object(args.variables))
    if c == "set-variables":
        return set_variables(client, args.scope_key, json_object(args.variables), args.local)
    if c == "resolve":
        return resolve(client, args.incident_key, args.job, args.retries)
    if c == "publish":
        return publish(client, args.name, args.correlation_key, args.ttl_ms, json_object(args.variables))
    if c == "cancel":
        return cancel(client, args.instance_key)
    raise OpsError(f"unknown command {c}")


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "deploy" and args.dry_run:
            resources = checked_resources(args.files or [default_model()])
            base, _ = settings(os.environ if env is None else env)
            print(f"dry run, nothing sent. Would POST {base}/deployments with:")
            for name, content in resources:
                print(f"  resources: {name} ({len(content)} bytes)")
            return 0
        base, headers = settings(os.environ if env is None else env)
        result = run(args, Client(base, headers))
    except OpsError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print("ok" if result is None else json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
