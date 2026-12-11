"""A stand-in for the two HTTP endpoints the connection check touches, on the loopback interface.

It is NOT Camunda. GET /v2/topology answers with a response shaped like the documented 8.10 one (the field names were
compared with the "Get cluster topology" page and with the SDK's own model), and POST /oauth/token plays an identity
provider. Every request is recorded, so a test can check what the real SDK actually sent.
"""

from __future__ import annotations

import base64
import json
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


class Recorded(NamedTuple):
    method: str
    path: str
    headers: dict  # header names in lower case
    body: bytes

    def form(self) -> dict:
        return {key: values[0] for key, values in parse_qs(self.body.decode()).items()}


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # a client that gave up early is not worth a traceback
        pass


class StubCluster:
    def __init__(self, *, basic=None, bearer=None, oauth_client=None, token="stub-access-token", topology_delay=0.0):
        """basic: (user, password) the topology endpoint demands, bearer: the token it demands,
        oauth_client: (client id, secret) the token endpoint accepts. With none of them, anything is accepted."""
        self.basic, self.bearer, self.oauth_client, self.token = basic, bearer, oauth_client, token
        self.topology_delay = topology_delay
        self.requests: list[Recorded] = []
        self._server = _Server(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def requests_to(self, path: str) -> list[Recorded]:
        return [r for r in self.requests if r.path == path]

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
                if recorded.path != "/oauth/token":
                    return self._send(404, {"title": "Not Found", "status": 404}, "application/problem+json")
                form = recorded.form()
                if cluster.oauth_client is not None and (
                    (form.get("client_id"), form.get("client_secret")) != cluster.oauth_client
                ):
                    return self._send(401, {"error": "invalid_client"})
                self._send(200, {"access_token": cluster.token, "token_type": "Bearer", "expires_in": 300})

        return Handler
