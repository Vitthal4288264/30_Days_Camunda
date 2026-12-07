"""A made-up payment API for trying the day 11 worker on one machine. Standard library only.

Usage: python tools/payment_stub.py [--port 8089]

It listens on 127.0.0.1 and serves one call, POST /payments:

* needs an Idempotency-Key header and a JSON body with orderId, customerId, amount and currency;
* approves amounts up to APPROVAL_LIMIT (whatever the currency) and declines larger ones;
* answers 201 for a new key, and 200 with the first answer when the same key arrives with the same body;
* answers 409 when a key is reused with a different body;
* when PAYMENT_API_TOKEN is set in its environment, answers 401 without "Authorization: Bearer <token>".

Everything is kept in memory and forgotten on restart. It is not a model of any real payment provider.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APPROVAL_LIMIT = Decimal("10000")
FIELDS = ("orderId", "customerId", "amount", "currency")
MAX_BODY_BYTES = 10_000


class PaymentStub(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, token: str | None = None):
        super().__init__(("127.0.0.1", port), _Handler)
        self.token = token or None
        self.payments: dict[str, tuple[dict, dict]] = {}  # idempotency key -> (request, answer)
        self.lock = threading.Lock()

    def charge(self, key: str, request: dict) -> tuple[int, dict]:
        with self.lock:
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
        return self._send(*self.server.charge(key, request))

    def _send(self, status: int, body: dict) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def _is_payment(request: object) -> bool:
    if not isinstance(request, dict) or set(request) != set(FIELDS):
        return False
    amount = request["amount"]
    if isinstance(amount, bool) or not isinstance(amount, (int, Decimal)) or amount <= 0:
        return False
    return all(isinstance(request[name], str) and request[name] for name in FIELDS if name != "amount")


def main() -> None:
    parser = argparse.ArgumentParser(description="Local stand-in for a payment API.")
    parser.add_argument("--port", type=int, default=8089)
    args = parser.parse_args()
    with PaymentStub(args.port, os.environ.get("PAYMENT_API_TOKEN")) as server:
        print(f"payment stub on http://127.0.0.1:{server.server_port}, token {'required' if server.token else 'not required'}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
