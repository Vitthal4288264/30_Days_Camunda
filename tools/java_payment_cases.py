#!/usr/bin/env python3
"""Record what the Java payment classes of days 11 and 12 answer, so the Python port of day 19 can be compared with them.

    python3 tools/java_payment_cases.py            # rewrite python/tests/java_payment_cases.json
    python3 tools/java_payment_cases.py --check    # exit 1 when the file no longer matches the Java code

Needs a JDK (javac and java, 17 or later). Nothing else: PaymentFailurePolicy, PaymentApiException and PaymentRequest
have no dependencies, so this compiles the three real source files from java/ together with a small driver. It records

* the reaction to every HTTP status from 100 to 599 and to "no response",
* the retry back-off for 0 to 6 retries left,
* what PaymentRequest.fromOrder makes of the orders below: the request, or the message of the error,
* every three-letter code that Currency.getInstance accepts, with the number of decimals the JDK knows for it.

The currency table is what the JDK in use says; another JDK release can know other codes. The recorded file names the
Java version it was made with.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JAVA_PACKAGE = "io/github/vitthal4288264/camunda30/payment"
SOURCES = [
    ROOT / "java/src/main/java" / JAVA_PACKAGE / name
    for name in ("PaymentFailurePolicy.java", "PaymentApiException.java", "PaymentRequest.java")
]
FIXTURE = ROOT / "python/tests/java_payment_cases.json"

_OK = {"orderId": "A-1001", "customerId": "C-1001", "amount": 1499.5, "currency": "INR"}


def _with(**changes) -> dict:
    return {**_OK, **changes}


ORDERS: list[dict] = [
    _OK,
    {},
    _with(extra="ignored", note={"a": 1}),
    # amounts: whole numbers, trailing zeros, decimals of the currency
    _with(amount=100),
    _with(amount=100.0),
    _with(amount=100.10),
    _with(amount=1.0),
    _with(amount=0.01),
    _with(amount=0.1),
    _with(amount=19.99),
    _with(amount=1.005),
    _with(amount=0.001),
    _with(amount=100, currency="JPY"),
    _with(amount=100.5, currency="JPY"),
    _with(amount=0.5, currency="JPY"),
    _with(amount=1.234, currency="KWD"),
    _with(amount=1.2345, currency="KWD"),
    _with(amount=0.001, currency="BHD"),
    _with(amount=1.2345, currency="CLF"),
    _with(amount=1.23456, currency="CLF"),
    _with(amount=5, currency="EUR"),
    _with(amount=5, currency="USD"),
    # amounts that are not positive
    _with(amount=0),
    _with(amount=0.0),
    _with(amount=-0.0),
    _with(amount=-1),
    _with(amount=-0.01),
    # size limit: twelve digits before the decimal point
    _with(amount=999999999999),
    _with(amount=999999999999.99),
    _with(amount=1000000000000),
    _with(amount=1e12),
    _with(amount=1.5e11),
    _with(amount=1e22),
    _with(amount=9007199254740993),
    _with(amount=2147483648),
    # amounts that are not numbers
    _with(amount="100"),
    _with(amount=True),
    _with(amount=False),
    _with(amount=None),
    _with(amount=[100]),
    _with(amount={"value": 100}),
    {k: v for k, v in _OK.items() if k != "amount"},
    # ids
    _with(orderId=""),
    _with(orderId=None),
    _with(orderId=1001),
    _with(orderId="A 1001"),
    _with(orderId="A-1001 "),
    _with(orderId="A/1001"),
    _with(orderId="A-1001\n"),
    _with(orderId="a" * 64),
    _with(orderId="a" * 65),
    _with(orderId="Ärger-1"),
    _with(orderId="a.b_c-D9"),
    _with(customerId=""),
    _with(customerId=None),
    _with(customerId=["C-1001"]),
    _with(customerId="C 1001"),
    {k: v for k, v in _OK.items() if k != "orderId"},
    {k: v for k, v in _OK.items() if k != "customerId"},
    # currencies
    _with(currency=None),
    _with(currency=""),
    _with(currency="inr"),
    _with(currency="INR "),
    _with(currency=" INR"),
    _with(currency=356),
    _with(currency="ZZZ"),
    _with(currency="XXX"),
    _with(currency="XTS"),
    _with(currency="XAU"),
    _with(currency="XDR"),
    _with(currency="GBP"),
    _with(currency="BTC"),
    _with(currency="EURO"),
    _with(currency="EU"),
    _with(currency="ESP"),
    _with(currency="HRK"),
    _with(currency="VED"),
    {k: v for k, v in _OK.items() if k != "currency"},
    # which problem is reported first when there are several
    {"amount": 5},
    {"amount": 5, "orderId": "A-1"},
    {"amount": 5, "orderId": "A-1", "customerId": "C-1"},
    {"amount": 0, "orderId": "bad id", "customerId": "bad id", "currency": "ZZZ"},
    _with(orderId="bad id", customerId="bad id", currency="ZZZ", amount=0),
    _with(customerId="bad id", currency="ZZZ", amount=0),
    _with(currency="ZZZ", amount=0),
    _with(amount=0, currency="JPY"),
    _with(amount=1000000000000.001),
    _with(amount=1000000000000.5, currency="JPY"),
]

_DRIVER = """
import io.github.vitthal4288264.camunda30.payment.*;
import java.util.*;

public class Driver {
    public static void main(String[] args) {
        System.out.println("version\\t" + System.getProperty("java.version"));
        for (int status = 100; status <= 599; status++) {
            System.out.println("reaction\\t" + status + "\\t"
                    + PaymentFailurePolicy.reactionTo(new PaymentApiException("x", status)));
        }
        System.out.println("reaction\\tnone\\t"
                + PaymentFailurePolicy.reactionTo(new PaymentApiException("x", new RuntimeException("y"))));
        for (int left = 0; left <= 6; left++) {
            System.out.println("backoff\\t" + left + "\\t" + PaymentFailurePolicy.retryBackoff(left).toMillis());
        }
        for (Map<String, Object> order : orders()) {
            try {
                PaymentRequest request = PaymentRequest.fromOrder(order);
                System.out.println("order\\tok\\t" + request.orderId() + "\\t" + request.customerId() + "\\t"
                        + request.amount().toPlainString() + "\\t" + request.currency() + "\\t"
                        + request.idempotencyKey());
            } catch (IllegalArgumentException invalid) {
                System.out.println("order\\terror\\t" + invalid.getMessage());
            }
        }
        for (char a = 'A'; a <= 'Z'; a++) {
            for (char b = 'A'; b <= 'Z'; b++) {
                for (char c = 'A'; c <= 'Z'; c++) {
                    String code = "" + a + b + c;
                    try {
                        System.out.println("currency\\t" + code + "\\t" + Currency.getInstance(code).getDefaultFractionDigits());
                    } catch (IllegalArgumentException unknown) {
                        // not a currency of this JDK
                    }
                }
            }
        }
    }

    static List<Map<String, Object>> orders() {
        List<Map<String, Object>> all = new ArrayList<>();
        Map<String, Object> m;
%s
        return all;
    }
}
"""


def _java_literal(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "Boolean.TRUE" if value else "Boolean.FALSE"
    if isinstance(value, int):
        if -(2**31) <= value < 2**31:
            return f"Integer.valueOf({value})"
        return f"Long.valueOf({value}L)"
    if isinstance(value, float):
        return f"Double.valueOf({value!r})"
    if isinstance(value, str):
        # Built from char codes: no escaping rules of javac to get wrong.
        codes = ",".join(str(ord(c)) for c in value)
        return f"new String(new char[]{{{codes}}})"
    if isinstance(value, list):
        return f"List.of({', '.join(_java_literal(v) for v in value)})"
    if isinstance(value, dict):
        return f"Map.of({', '.join(f'{_java_literal(k)}, {_java_literal(v)}' for k, v in value.items())})"
    raise TypeError(type(value).__name__)


def _driver_source() -> str:
    lines = []
    for order in ORDERS:
        lines.append("        m = new LinkedHashMap<>();")
        lines.extend(f"        m.put({_java_literal(k)}, {_java_literal(v)});" for k, v in order.items())
        lines.append("        all.add(m);")
    return _DRIVER % "\n".join(lines)


def java_answers() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS")}
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        driver = work / "Driver.java"
        driver.write_text(_driver_source(), encoding="ascii")
        out = work / "classes"
        subprocess.run(["javac", "-encoding", "UTF-8", "-d", str(out), str(driver), *map(str, SOURCES)], check=True, env=env)
        run = subprocess.run(
            ["java", "-cp", str(out), "Driver"], check=True, env=env, capture_output=True, encoding="utf-8"
        )
    rows = [line.split("\t") for line in run.stdout.splitlines()]
    reactions = {row[1]: row[2] for row in rows if row[0] == "reaction"}
    backoffs = {row[1]: int(row[2]) for row in rows if row[0] == "backoff"}
    answers = [row[1:] for row in rows if row[0] == "order"]
    currencies = {row[1]: int(row[2]) for row in rows if row[0] == "currency"}
    if len(answers) != len(ORDERS):
        raise RuntimeError(f"expected {len(ORDERS)} answers from Java, got {len(answers)}")
    cases = []
    for order, answer in zip(ORDERS, answers):
        if answer[0] == "ok":
            keys = ("orderId", "customerId", "amount", "currency", "idempotencyKey")
            cases.append({"order": order, "request": dict(zip(keys, answer[1:]))})
        else:
            cases.append({"order": order, "error": answer[1]})
    return {
        "generated_by": "tools/java_payment_cases.py, running PaymentFailurePolicy, PaymentApiException and "
                        "PaymentRequest from java/.../payment/",
        "java_version": next(row[1] for row in rows if row[0] == "version"),
        "reactions": reactions,
        "backoff_millis": backoffs,
        "orders": cases,
        # Every code Currency.getInstance accepts. The JDK has pseudo currencies (XXX, XAU ...) with -1 decimals,
        # which PaymentRequest rejects; the Python port keeps only the codes with 0 or more.
        "currencies": currencies,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare with the committed file instead of writing it")
    args = parser.parse_args(argv)
    if not (shutil.which("javac") and shutil.which("java")):
        print("a JDK is needed (javac and java were not found)", file=sys.stderr)
        return 2
    answers = java_answers()
    if args.check:
        committed = json.loads(FIXTURE.read_text(encoding="utf-8"))
        committed.pop("java_version", None)
        compared = {k: v for k, v in answers.items() if k != "java_version"}
        if committed != compared:
            print(f"{FIXTURE.relative_to(ROOT)} no longer matches the Java payment classes", file=sys.stderr)
            return 1
        print(f"{FIXTURE.relative_to(ROOT)} matches the Java payment classes ({len(ORDERS)} orders)")
        return 0
    FIXTURE.write_text(json.dumps(answers, indent=1, ensure_ascii=True) + "\n", encoding="ascii")
    print(
        f"wrote {FIXTURE.relative_to(ROOT)}: {len(ORDERS)} orders, {len(answers['reactions'])} reactions, "
        f"{len(answers['currencies'])} currencies (Java {answers['java_version']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
