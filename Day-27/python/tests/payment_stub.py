"""A made-up payment API for trying the payment worker (days 11 and 12) on one machine. Standard library only.

Usage: python tools/payment_stub.py [--host 127.0.0.1] [--port 8089] [--fail-first N] [--delay-first SECONDS]

It listens on 127.0.0.1 (change it with --host, see below) and serves one call, POST /payments:

* needs an Idempotency-Key header and a JSON body with orderId, customerId, amount and currency;
* approves amounts up to APPROVAL_LIMIT (whatever the currency) and declines larger ones;
* answers 201 for a new key, and 200 with the first answer when the same key arrives with the same body;
* answers 409 when a key is reused with a different body;
* when PAYMENT_API_TOKEN is set in its environment, answers 401 without "Authorization: Bearer <token>".

Two switches simulate trouble, both counted per idempotency key (day 12):

* --fail-first N answers 503 to the first N valid requests and charges nothing for them;
* --delay-first SECONDS records the charge and then holds back that first answer, so a caller with a shorter timeout
  gives up although the money has "moved". The next request with the key gets the recorded answer.

Everything is kept in memory and forgotten on restart. It is not a model of any real payment provider.

--host (day 14) exists for one reason: inside a container the stub has to listen on 0.0.0.0 so that another container can
reach it, and the docker-compose.worker.yaml of day 14 passes it. The stub has no real authentication and no real data,
so do not publish its port to a network you do not trust. The default stays 127.0.0.1.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APPROVAL_LIMIT = Decimal("10000")
FIELDS = ("orderId", "customerId", "amount", "currency")
MAX_BODY_BYTES = 10_000


class PaymentStub(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, token: str | None = None, fail_first: int = 0, delay_first: float = 0.0,
                 host: str = "127.0.0.1"):
        super().__init__((host, port), _Handler)
        self.token = token or None
        self.fail_first = fail_first
        self.delay_first = delay_first
        self.refused: dict[str, int] = {}  # idempotency key -> simulated failures so far
        self.payments: dict[str, tuple[dict, dict]] = {}  # idempotency key -> (request, answer)
        self.lock = threading.Lock()

    def charge(self, key: str, request: dict) -> tuple[int, dict]:
        with self.lock:
            if self.refused.get(key, 0) < self.fail_first:
                self.refused[key] = self.refused.get(key, 0) + 1
                return 503, {"error": "simulated outage"}
            if key in self.payments:
                first, answer = self.payments[key]
                if first != request:
                    return 409, {"error": "idempotency key reused with a different request"}
                return 200, answer
            answer = {"paymentId": f"pay-{len(self.payments) + 1}", "status": "APPROVED"}
            if request["amount"] > APPROVAL_LIMIT:
                answer.update(status="DECLINED", declineReason="amount over the stub's limit")
            self.payments[key] = (request, answer)
            return 201, answer


class _Handler(BaseHTTPRequestHandler):
    server: PaymentStub

    def do_POST(self) -> None:  # noqa: N802 (name required by BaseHTTPRequestHandler)
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > MAX_BODY_BYTES:
            return self._send(400, {"error": "missing or too large body"})
        raw = self.rfile.read(int(length))
        if self.path != "/payments":
            return self._send(404, {"error": "not found"})
        expected = f"Bearer {self.server.token}".encode()
        if self.server.token and not hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected):
            return self._send(401, {"error": "unauthorized"})
        key = self.headers.get("Idempotency-Key", "")
        if not key:
            return self._send(400, {"error": "Idempotency-Key header is required"})
        try:
            request = json.loads(raw, parse_float=Decimal)
        except ValueError:
            return self._send(400, {"error": "body is not JSON"})
        if not _is_payment(request):
            return self._send(400, {"error": "expected " + ", ".join(FIELDS) + " with a positive amount"})
        status, answer = self.server.charge(key, request)
        if status == 201 and self.server.delay_first:
            time.sleep(self.server.delay_first)  # outside the lock: other requests are served meanwhile
        return self._send(status, answer)

    def _send(self, status: int, body: dict) -> None:
        payload = json.dumps(body).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True  # the caller gave up, for example during --delay-first


def _is_payment(request: object) -> bool:
    if not isinstance(request, dict) or set(request) != set(FIELDS):
        return False
    amount = request["amount"]
    if isinstance(amount, bool) or not isinstance(amount, (int, Decimal)) or amount <= 0:
        return False
    return all(isinstance(request[name], str) and request[name] for name in FIELDS if name != "amount")


def main() -> None:
    parser = argparse.ArgumentParser(description="Local stand-in for a payment API.")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on; 0.0.0.0 inside a container")
    parser.add_argument("--port", type=int, default=8089)
    parser.add_argument("--fail-first", type=int, default=0, metavar="N", help="503 for the first N requests per key")
    parser.add_argument("--delay-first", type=float, default=0.0, metavar="SECONDS",
                        help="hold back the answer to the first charge of a key")
    args = parser.parse_args()
    if args.fail_first < 0 or not 0 <= args.delay_first <= 3600:
        parser.error("--fail-first must not be negative, --delay-first must be between 0 and 3600 seconds")
    token = os.environ.get("PAYMENT_API_TOKEN")
    with PaymentStub(args.port, token, args.fail_first, args.delay_first, args.host) as server:
        print(f"payment stub on http://{args.host}:{server.server_port}, token {'required' if server.token else 'not required'}",
              flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
