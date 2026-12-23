"""A stand-in for the HTTP endpoints the connection check and the workers touch, on the loopback interface.

It is NOT Camunda. POST /v2/process-instances answers like the "Create process instance" page and the SDK's result
model, with a made-up key; nothing is started. GET /v2/topology answers with a response shaped like the documented 8.10 one (the field names were
compared with the "Get cluster topology" page and with the SDK's own model), and POST /oauth/token plays an identity
provider. The job endpoints (activate, complete, fail, throw error) follow the "Activate jobs", "Complete job" and
"Fail job" pages: a queue of jobs is handed out once, and every command is answered with 204 unless a test says
otherwise. There is no process engine behind it: no timeouts, no retries, no incidents.
Every request is recorded, so a test can check what the real SDK actually sent.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NamedTuple
from urllib.parse import parse_qs

TOPOLOGY = {
    "brokers": [
        {
            "nodeId": 0,
            "brokerId": "0",
            "host": "broker-0",
            "port": 26501,
            "partitions": [{"partitionId": 1, "role": "leader", "health": "healthy", "state": "active"}],
            "version": "8.10.0-stub",
        }
    ],
    "clusterId": None,
    "clusterSize": 1,
    "partitionsCount": 1,
    "replicationFactor": 1,
    "gatewayVersion": "8.10.0-stub",
    "lastCompletedChangeId": "-1",
}

_JOB_COMMAND = re.compile(r"/v2/jobs/(\d+)/(completion|failure|error)")


def activated_job(key: int, variables: dict, *, job_type: str = "validate-customer", retries: int = 3) -> dict:
    """One entry of an "Activate jobs" answer, with every field the 8.10 page marks as required."""
    return {
        "type": job_type,
        "processDefinitionId": "customer-validation",
        "processDefinitionVersion": 1,
        "elementId": "Task_ValidateCustomer",
        "customHeaders": {},
        "worker": "stub",
        "retries": retries,
        "deadline": int(time.time() * 1000) + 30_000,
        "variables": variables,
        "tenantId": "<default>",
        "physicalTenantId": "default",
        "jobKey": str(key),
        "processInstanceKey": str(key + 1000),
        "processDefinitionKey": "2251799813686749",
        "elementInstanceKey": str(key + 2000),
        "kind": "BPMN_ELEMENT",
        "listenerEventType": "UNSPECIFIED",
        "userTask": None,
        "tags": [],
        "rootProcessInstanceKey": None,
        "businessId": None,
        "priority": 0,
        "jobLeaseToken": None,
    }


class Recorded(NamedTuple):
    method: str
    path: str
    headers: dict  # header names in lower case
    body: bytes

    def json(self) -> dict:
        return json.loads(self.body)

    def form(self) -> dict:
        return {key: values[0] for key, values in parse_qs(self.body.decode()).items()}


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # a client that gave up early is not worth a traceback
        pass


class StubCluster:
    def __init__(self, *, basic=None, bearer=None, oauth_client=None, token="stub-access-token", topology_delay=0.0,
                 jobs=(), command_status=None, start_status=None, start_delay=0.0, start_answer=None):
        """basic: (user, password) the topology endpoint demands, bearer: the token it demands,
        oauth_client: (client id, secret) the token endpoint accepts. With none of them, anything is accepted.
        jobs: activated_job() dicts to hand out, each once. command_status: {job key: HTTP status} for the commands
        that should be refused instead of answered with 204.
        start_status refuses POST /v2/process-instances with that status, start_delay answers it late, and
        start_answer replaces the body of its 200."""
        self.basic, self.bearer, self.oauth_client, self.token = basic, bearer, oauth_client, token
        self.topology_delay = topology_delay
        self.jobs = list(jobs)
        self.command_status = dict(command_status or {})
        self.start_status, self.start_delay, self.start_answer = start_status, start_delay, start_answer
        self._started = 0
        self._jobs_lock = threading.Lock()
        self.requests: list[Recorded] = []
        self._server = _Server(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def requests_to(self, path: str) -> list[Recorded]:
        return [r for r in self.requests if r.path == path]

    def job_commands(self) -> dict:
        """{(job key, "completion" | "failure" | "error"): request body} for every command received."""
        matches = ((_JOB_COMMAND.fullmatch(r.path), r) for r in list(self.requests))
        return {(int(m[1]), m[2]): r.json() for m, r in matches if m}

    def _take_jobs(self, job_type: str, limit: int) -> list:
        with self._jobs_lock:
            taken = [job for job in self.jobs if job["type"] == job_type][:limit]
            for job in taken:
                self.jobs.remove(job)
            return taken

    def __enter__(self) -> "StubCluster":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _authorized(self, header: str | None) -> bool:
        if self.basic is not None:
            expected = "Basic " + base64.b64encode(f"{self.basic[0]}:{self.basic[1]}".encode()).decode()
            return header == expected
        if self.bearer is not None:
            return header == f"Bearer {self.bearer}"
        return True

    def _handler(self):
        cluster = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep the test output clean
                pass

            def _record(self) -> Recorded:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                recorded = Recorded(self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body)
                cluster.requests.append(recorded)
                return recorded

            def _send(self, status: int, payload: dict, content_type: str = "application/json") -> None:
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _problem(self, status: int, title: str) -> None:
                problem = {"type": "about:blank", "title": title, "status": status, "detail": "stub", "instance": self.path}
                self._send(status, problem, "application/problem+json")

            def _jobs(self, recorded: Recorded) -> None:
                if not cluster._authorized(recorded.headers.get("authorization")):
                    return self._problem(401, "Unauthorized")
                if recorded.path == "/v2/jobs/activation":
                    wanted = recorded.json()
                    jobs = cluster._take_jobs(wanted["type"], wanted["maxJobsToActivate"])
                    if not jobs:
                        time.sleep(0.02)  # stands for a (very short) long poll
                    return self._send(200, {"jobs": jobs})
                command = _JOB_COMMAND.fullmatch(recorded.path)
                if command is None:
                    return self._problem(404, "Not Found")
                status = cluster.command_status.get(int(command[1]))
                if status:
                    return self._problem(status, "Refused")
                self.send_response(204)
                self.end_headers()

            def _start_instance(self, recorded: Recorded) -> None:
                if not cluster._authorized(recorded.headers.get("authorization")):
                    return self._problem(401, "Unauthorized")
                if cluster.start_delay:
                    time.sleep(cluster.start_delay)
                if cluster.start_status:
                    return self._problem(cluster.start_status, "Refused")
                if cluster.start_answer is not None:
                    return self._send(200, cluster.start_answer)
                wanted = recorded.json()
                with cluster._jobs_lock:
                    cluster._started += 1
                    number = cluster._started
                self._send(200, {
                    "processDefinitionId": wanted["processDefinitionId"],
                    "processDefinitionVersion": 1,
                    "tenantId": wanted.get("tenantId", "<default>"),
                    "variables": {},
                    "processDefinitionKey": "2251799813686749",
                    "processInstanceKey": str(2251799813690000 + number),
                    "tags": [],
                    "businessId": None,
                })

            def do_GET(self):
                recorded = self._record()
                if recorded.path != "/v2/topology":
                    return self._send(404, {"title": "Not Found", "status": 404}, "application/problem+json")
                if cluster.topology_delay:
                    time.sleep(cluster.topology_delay)
                if not cluster._authorized(recorded.headers.get("authorization")):
                    return self._send(
                        401, {"type": "about:blank", "title": "Unauthorized", "status": 401, "detail": "no", "instance": "/v2/topology"},
                        "application/problem+json",
                    )
                self._send(200, TOPOLOGY)

            def do_POST(self):
                recorded = self._record()
                if recorded.path.startswith("/v2/jobs/"):
                    return self._jobs(recorded)
                if recorded.path == "/v2/process-instances":
                    return self._start_instance(recorded)
                if recorded.path != "/oauth/token":
                    return self._send(404, {"title": "Not Found", "status": 404}, "application/problem+json")
                form = recorded.form()
                if cluster.oauth_client is not None and (
                    (form.get("client_id"), form.get("client_secret")) != cluster.oauth_client
                ):
                    return self._send(401, {"error": "invalid_client"})
                self._send(200, {"access_token": cluster.token, "token_type": "Bearer", "expires_in": 300})

        return Handler
