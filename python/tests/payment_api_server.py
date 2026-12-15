"""A scripted payment API on the loopback interface, for the tests of the HTTP client (day 19).

It plays the answers it is given, in order (the last one repeats), and records every request, so a test can check what
the real client sent. It can hold an answer back (``delay``) or drip its body one byte at a time (``drip``), the two
ways an API can be slow. It is NOT a payment system, and it is not tools/payment_stub.py: that stub keeps state per
idempotency key and is used where the behaviour of a whole API is the point (tests/payment_stub.py is a copy of it).
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NamedTuple


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes | str | dict | list | None = b""
    delay: float = 0.0  # seconds before anything is sent
    drip: float = 0.0  # seconds between two bytes of the body; the headers are sent at once


class Seen(NamedTuple):
    method: str
    path: str
    headers: dict  # header names in lower case
    body: bytes


def approved(payment_id: str = "pay-1") -> Answer:
    return Answer(201, {"paymentId": payment_id, "status": "APPROVED"})


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # a client that gave up early is not worth a traceback
        pass


class ScriptedPaymentApi:
    def __init__(self, *answers: Answer):
        self.answers = list(answers) or [approved()]
        self.requests: list[Seen] = []
        self._lock = threading.Lock()
        self._server = _Server(("127.0.0.1", 0), self._handler())
        # A short poll interval: shutdown() waits for one, and the default of 0.5 s would add that to every test.
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> "ScriptedPaymentApi":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _next(self) -> Answer:
        with self._lock:
            return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def _handler(self):
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                api.requests.append(Seen(self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                answer = api._next()
                if answer.delay:
                    time.sleep(answer.delay)
                payload = answer.body
                if isinstance(payload, (dict, list)):
                    payload = json.dumps(payload)
                if isinstance(payload, str):
                    payload = payload.encode("utf-8")
                payload = payload or b""
                try:
                    self.send_response(answer.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.flush()
                    if answer.drip:
                        for index in range(len(payload)):
                            self.wfile.write(payload[index : index + 1])
                            self.wfile.flush()
                            time.sleep(answer.drip)
                    else:
                        self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True  # the client gave up

        return Handler
