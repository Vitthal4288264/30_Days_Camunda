"""Start, cancel and refund orders of the day 26 models, and stop an instance the hard way.

Standard library only. Every command except those with --dry-run needs a running cluster.

    python tools/cancel_order.py start ORD-1001 --payment-id PAY-1001-1 --amount 99.90 --currency EUR
    python tools/cancel_order.py cancel ORD-1001 --reason CHANGED_MIND
    python tools/cancel_order.py refund PAY-1001-1 --order-id ORD-1001 --amount 99.90 --currency EUR
    python tools/cancel_order.py terminate 2251799813685249 --yes
    python tools/cancel_order.py cancel ORD-1001 --dry-run      # show the request, send nothing

`start` starts `order-with-cancellation`. `cancel` asks the running order to cancel itself: it correlates the message
`order-cancel-requested` with the correlation key `= orderId`, so the model undoes what it has done (compensation).
It uses POST /messages/correlation, which buffers nothing and says at once whether an instance took the message
(exit code 2 if none did: the order is unknown, or the cancel window has closed, or it is already being cancelled).
A buffered message would be the wrong tool here: a cancel request that waits around for a later order with the same
id is worse than a clear "too late".
`refund` starts `payment-refund` on its own, for a return after delivery, when no order process is running any more.
`terminate` cancels a process instance with POST /process-instances/{key}/cancellation. That does NOT compensate:
nothing is undone, and the compensation handlers that are running are terminated (8.10 compensation page). It is
for instances that are stuck, not for orders. It refuses to run without --yes.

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

from camunda_ops import Client, OpsError, settings
from publish_payment_message import NAME, REASON, amount_number, checked, payment_id, start_variables

ORDER_PROCESS = "order-with-cancellation"
REFUND_PROCESS = "payment-refund"
CANCEL_MESSAGE = "order-cancel-requested"
CORRELATE_PATH = "/messages/correlation"
DEFAULT_REASON = "CUSTOMER_REQUEST"
INSTANCE_KEY = re.compile(r"[0-9]{1,19}")
CURRENCY = re.compile(r"[A-Z]{3}")
NOT_FOUND = " HTTP 404 "
EXIT_NOT_CORRELATED = 2


def order_key(text: str) -> str:
    """The correlation key. The model subscribes with `= orderId`, so the message needs exactly that text."""
    if not text or text != text.strip():
        raise OpsError("the order id must not be empty or start or end with spaces")
    return checked(NAME, text, "order id")


def cancel_request(order_id: str, reason: str = DEFAULT_REASON) -> tuple[str, dict]:
    """The REST path and body that ask one order to cancel itself."""
    body = {"name": CANCEL_MESSAGE, "correlationKey": order_key(order_id),
            "variables": {"cancelReason": checked(REASON, reason, "reason")}}
    return CORRELATE_PATH, body


def start_request(order_id: str, payment: str, amount: str, currency: str) -> tuple[str, dict]:
    variables = start_variables(order_key(order_id), payment, amount, currency)
    return "/process-instances", {"processDefinitionId": ORDER_PROCESS, "variables": variables}


def refund_request(payment: str, order_id: str, amount: str, currency: str) -> tuple[str, dict]:
    """The refund process takes what the call activity of the order model hands it: paymentId, orderId, refundAmount, currency."""
    variables = {"paymentId": payment_id(payment), "orderId": order_key(order_id), "refundAmount": amount_number(amount),
                 "currency": checked(CURRENCY, currency, "currency")}
    return "/process-instances", {"processDefinitionId": REFUND_PROCESS, "variables": variables}


def terminate_request(instance_key: str) -> tuple[str, dict]:
    return f"/process-instances/{checked(INSTANCE_KEY, instance_key, 'process instance key')}/cancellation", {}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cancel_order.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name: str, text: str, first: str, help_: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=text, description=text)
        p.add_argument(first, help=help_)
        p.add_argument("--dry-run", action="store_true", help="show the request, send nothing, no cluster needed")
        return p

    p = command("start", f"start an instance of {ORDER_PROCESS}", "order_id", "the order id, the correlation key of the cancel message")
    p.add_argument("--payment-id", required=True, help="for example PAY-1001-1")
    p.add_argument("--amount", required=True, help="the amount charged, for example 99.90")
    p.add_argument("--currency", required=True, help="three capital letters, for example EUR")
    p = command("cancel", f"ask an order to cancel itself (message {CANCEL_MESSAGE})", "order_id", "the order id")
    p.add_argument("--reason", default=DEFAULT_REASON, help=f"a reason code (default {DEFAULT_REASON})")
    p = command("refund", f"start {REFUND_PROCESS} on its own", "payment_id", "the payment to refund")
    p.add_argument("--order-id", required=True)
    p.add_argument("--amount", required=True, help="the amount to give back, for example 99.90")
    p.add_argument("--currency", required=True)
    p = command("terminate", "cancel a process instance without compensating anything", "instance_key",
                "the process instance key (a number)")
    p.add_argument("--yes", action="store_true", help="confirm that nothing will be undone")
    return parser


def build(args: argparse.Namespace) -> tuple[str, dict]:
    if args.command == "start":
        return start_request(args.order_id, args.payment_id, args.amount, args.currency)
    if args.command == "cancel":
        return cancel_request(args.order_id, args.reason)
    if args.command == "refund":
        return refund_request(args.payment_id, args.order_id, args.amount, args.currency)
    if not args.yes and not args.dry_run:
        raise OpsError("terminate does not undo anything (no compensation). Add --yes if that is what you want.")
    return terminate_request(args.instance_key)


def run(args: argparse.Namespace, client: Client | None, base: str) -> int:
    """Build the request, show it for a dry run, otherwise send it. Returns the exit code."""
    path, body = build(args)
    if args.dry_run:
        print(f"dry run, nothing sent. Would POST {base}{path} with:")
        print(json.dumps(body, indent=2))
        return 0
    assert client is not None
    try:
        answer = client.call("POST", path, body)
    except OpsError as err:
        if path == CORRELATE_PATH and NOT_FOUND in str(err):
            print("not cancelled: no order with this id is waiting for a cancel request. It never started, its cancel "
                  "window is closed (my reading of the 404), or it is already being cancelled.", file=sys.stderr)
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
