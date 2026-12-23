"""Start the day 24 payment confirmation process and publish the messages it waits for.

Standard library only. Every command except those with --dry-run needs a running cluster.

    python tools/publish_payment_message.py start PAY-1001-1 --order-id ORD-1001 --amount 99.90 --currency EUR
    python tools/publish_payment_message.py confirmed PAY-1001-1 --provider-reference PSP-8841 --amount 99.90 --currency EUR
    python tools/publish_payment_message.py failed PAY-1001-1 --provider-reference PSP-8841 --reason CARD_DECLINED
    python tools/publish_payment_message.py confirmed PAY-1001-1 ... --dry-run     # show the request, send nothing

PAYMENT_ID is the correlation key: the process subscribes with `= paymentId`, so the message must carry the same
text. It is one key per payment attempt, not per order (see docs/day24_payment_confirmation.md).

`confirmed` and `failed` publish by default (POST /messages/publication): the message is buffered for --ttl-ms and
the call does not say whether anything received it. With --correlate they use POST /messages/correlation instead:
nothing is buffered, and the answer says at once whether a waiting instance took the message (exit code 2 if none
did). The 8.10 docs list no time to live and no message id for that call, so --correlate refuses both options.

Settings come from the environment, the same ones as tools/camunda_ops.py (see .env.example):
CAMUNDA_REST_URL, CAMUNDA_ACCESS_TOKEN, or CAMUNDA_USERNAME with CAMUNDA_PASSWORD.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

from camunda_ops import Client, OpsError, settings

PROCESS_ID = "payment-confirmation"
CONFIRMED = "payment-confirmed"
FAILED = "payment-failed"
PUBLISH_PATH = "/messages/publication"
CORRELATE_PATH = "/messages/correlation"
DEFAULT_TTL_MS = 3_600_000  # one hour: longer than the model's 30 minute window, so an early answer is not lost
MAX_TTL_MS = 7 * 24 * 3_600_000  # this script's own guard, not a limit from the docs
MAX_KEY_LENGTH = 256  # the lower of the two limits the 8.10 messages page gives (RDBMS-backed storage)
NAME = re.compile(r"[A-Za-z0-9._:-]{1,128}")
REASON = re.compile(r"[A-Za-z0-9_.-]{1,64}")
CURRENCY = re.compile(r"[A-Z]{3}")
NOT_FOUND = " HTTP 404 "
EXIT_NOT_CORRELATED = 2


def payment_id(text: str) -> str:
    """The correlation key. It has to be a non-empty string; an empty key is a special case in the docs, so it is refused."""
    if not text or text != text.strip():
        raise OpsError("the payment id must not be empty or start or end with spaces")
    if len(text) > MAX_KEY_LENGTH:
        raise OpsError(f"the payment id is {len(text)} characters long, the docs allow {MAX_KEY_LENGTH} at least")
    return text


def amount_number(text: str) -> int | float:
    """A positive amount as a JSON number, exactly as typed. An amount a JSON double would round is refused."""
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise OpsError(f"the amount '{text}' is not a number") from None
    if not value.is_finite() or value <= 0 or value >= Decimal(10) ** 15:
        raise OpsError(f"the amount '{text}' must be a positive number below 10^15")
    if value == value.to_integral_value():
        return int(value)
    number = float(value)
    if Decimal(repr(number)) != value:
        raise OpsError(f"the amount '{text}' cannot be written as a JSON number without rounding")
    return number


def checked(pattern: re.Pattern[str], text: str, what: str) -> str:
    if not pattern.fullmatch(text or ""):
        raise OpsError(f"the {what} '{text}' does not look right (expected {pattern.pattern})")
    return text


def start_variables(order_id: str, payment: str, amount: str, currency: str) -> dict:
    """The variables the process needs at its start: orderId, paymentId, amount and currency."""
    return {
        "orderId": checked(NAME, order_id, "order id"),
        "paymentId": payment_id(payment),
        "amount": amount_number(amount),
        "currency": checked(CURRENCY, currency, "currency"),
    }


def message_request(kind: str, payment: str, provider_reference: str, *, amount: str | None = None,
                    currency: str | None = None, reason: str | None = None, ttl_ms: int | None = None,
                    message_id: str | None = None, correlate: bool = False) -> tuple[str, dict]:
    """The REST path and JSON body for one message. `kind` is CONFIRMED or FAILED."""
    reference = checked(NAME, provider_reference, "provider reference")
    if kind == CONFIRMED:
        if amount is None or currency is None:
            raise OpsError("a confirmation needs --amount and --currency")
        variables = {"providerReference": reference, "paidAmount": amount_number(amount),
                     "paidCurrency": checked(CURRENCY, currency, "currency")}
    elif kind == FAILED:
        if reason is None:
            raise OpsError("a failure needs --reason")
        variables = {"providerReference": reference, "failureReason": checked(REASON, reason, "reason")}
    else:
        raise OpsError(f"unknown message {kind}")
    body: dict = {"name": kind, "correlationKey": payment_id(payment), "variables": variables}
    if correlate:
        if ttl_ms is not None or message_id is not None:
            raise OpsError("--correlate does not buffer or deduplicate: --ttl-ms and --message-id do not apply to it")
        return CORRELATE_PATH, body
    ttl = DEFAULT_TTL_MS if ttl_ms is None else ttl_ms
    if not 0 <= ttl <= MAX_TTL_MS:
        raise OpsError(f"--ttl-ms must be between 0 and {MAX_TTL_MS}")
    # Without a message id the cluster cannot tell a repeated delivery from a new message. The provider's own
    # reference identifies the event, so the same reference is the same message while it is buffered.
    body["timeToLive"] = ttl
    body["messageId"] = checked(NAME, message_id, "message id") if message_id else f"{kind}:{reference}"
    return PUBLISH_PATH, body


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="publish_payment_message.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name: str, text: str, *, payment_help: str = "the payment id, the correlation key") -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=text, description=text)
        p.add_argument("payment_id", help=payment_help)
        p.add_argument("--dry-run", action="store_true", help="show the request, send nothing, no cluster needed")
        return p

    p = command("start", f"start an instance of {PROCESS_ID} with the variables the model needs")
    p.add_argument("--order-id", required=True)
    p.add_argument("--amount", required=True, help="the amount due, for example 99.90")
    p.add_argument("--currency", required=True, help="three capital letters, for example EUR")
    for name, text in ((CONFIRMED, "the provider says the payment arrived"), (FAILED, "the provider says the payment failed")):
        p = command("confirmed" if name == CONFIRMED else "failed", f"publish {name}: {text}")
        p.add_argument("--provider-reference", required=True, help="the provider's id for this event or payment")
        p.add_argument("--ttl-ms", type=int, help=f"how long the cluster buffers it (default {DEFAULT_TTL_MS})")
        p.add_argument("--message-id", help="default: <message name>:<provider reference>")
        p.add_argument("--correlate", action="store_true", help="correlate at once instead of buffering")
        if name == CONFIRMED:
            p.add_argument("--amount", required=True, help="the amount the provider received")
            p.add_argument("--currency", required=True)
        else:
            p.add_argument("--reason", required=True, help="the provider's reason code, for example CARD_DECLINED")
    return parser


def run(args: argparse.Namespace, client: Client | None, base: str) -> int:
    """Build the request, show it for a dry run, otherwise send it. Returns the exit code."""
    if args.command == "start":
        path, body = "/process-instances", {"processDefinitionId": PROCESS_ID, "variables": start_variables(
            args.order_id, args.payment_id, args.amount, args.currency)}
    else:
        kind = CONFIRMED if args.command == "confirmed" else FAILED
        path, body = message_request(
            kind, args.payment_id, args.provider_reference, amount=getattr(args, "amount", None),
            currency=getattr(args, "currency", None), reason=getattr(args, "reason", None), ttl_ms=args.ttl_ms,
            message_id=args.message_id, correlate=args.correlate)
        if body.get("timeToLive") == 0:
            print("warning: time to live 0 buffers nothing. If the instance is not waiting yet, the message is "
                  "discarded.", file=sys.stderr)
    if args.dry_run:
        print(f"dry run, nothing sent. Would POST {base}{path} with:")
        print(json.dumps(body, indent=2))
        return 0
    assert client is not None
    try:
        answer = client.call("POST", path, body)
    except OpsError as err:
        if path == CORRELATE_PATH and NOT_FOUND in str(err):
            print("not correlated: no instance is waiting for this name and key (my reading of the 404)", file=sys.stderr)
            return EXIT_NOT_CORRELATED
        raise
    print("ok" if answer is None else json.dumps(answer, indent=2))
    return 0


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None, client: Client | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        base, headers = settings(os.environ if env is None else env)
        return run(args, client or Client(base, headers), base)
    except OpsError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
