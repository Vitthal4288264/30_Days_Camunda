#!/usr/bin/env python3
"""Record what the Java inventory of day 13 answers, so the Python inventory of day 17 can be compared with it.

    python3 tools/java_inventory_cases.py            # rewrite python/tests/java_inventory_cases.json
    python3 tools/java_inventory_cases.py --check    # exit 1 when the file no longer matches the Java code

Needs a JDK (javac and java, 17 or later). The classes of the Java "order" package have no dependencies, so this
compiles them together with a small driver. The driver reads the orders below one after another into ONE inventory, so
later answers depend on earlier ones (stock used up, an order id seen before).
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
JAVA_FOLDER = ROOT / "java/src/main/java/io/github/vitthal4288264/camunda30/order"
SOURCES = [JAVA_FOLDER / f"{name}.java" for name in (
    "OrderRequest", "Reservation", "InventoryService", "InMemoryInventory", "ConflictingOrderException")]
FIXTURE = ROOT / "python/tests/java_inventory_cases.json"

SEED = "BOLT-10=10,NUT-20=5,WASHER-30=0"


def _order(order_id="A-1", items=None, **more) -> dict:
    return {"orderId": order_id, "items": [_line()] if items is None else items, **more}


def _line(sku="BOLT-10", quantity=1, **more) -> dict:
    return {"sku": sku, "quantity": quantity, **more}


ORDERS: list[dict] = [
    # a reservation, the same order again, the same order id with other quantities
    _order("A-1", [_line("BOLT-10", 4), _line("NUT-20", 2)], customerId="C-1001"),
    _order("A-1", [_line("NUT-20", 2), _line("BOLT-10", 4)]),
    _order("A-1", [_line("BOLT-10", 5), _line("NUT-20", 2)]),
    # all or nothing, then the last units
    _order("A-2", [_line("BOLT-10", 1), _line("NUT-20", 4)]),
    _order("A-3", [_line("BOLT-10", 7), _line("WASHER-30", 1), _line("GEAR-1", 1)]),
    _order("A-4", [_line("BOLT-10", 6), _line("NUT-20", 3)]),
    _order("A-5", [_line("BOLT-10", 1)]),
    # an out-of-stock answer is remembered
    _order("A-2", [_line("BOLT-10", 1), _line("NUT-20", 4)]),
    _order("A-2", [_line("BOLT-10", 1)]),
    # quantities
    _order("Q-1", [_line(quantity=0)]),
    _order("Q-2", [_line(quantity=-1)]),
    _order("Q-3", [_line(quantity=1001)]),
    _order("Q-4", [_line(quantity=1.5)]),
    _order("Q-5", [_line(quantity="2")]),
    _order("Q-6", [_line(quantity=True)]),
    _order("Q-7", [_line(quantity=None)]),
    _order("Q-8", [_line(sku="NUT-20", quantity=2.0)]),
    _order("Q-9", [_line(quantity=1000)]),
    _order("Q-10", [_line(quantity=1e30)]),
    _order("Q-11", [{"sku": "BOLT-10"}]),
    # which problem is reported first
    _order("P-1", [_line(sku="bad sku", quantity=0)]),
    _order("P-2", [_line(sku="bad sku", quantity=2000)]),
    _order("bad id", [_line(quantity="x")]),
    _order("bad id", []),
    # ids
    _order("P-3", [_line(sku="")]),
    _order("P-4", [_line(sku=7)]),
    _order("P-5", [_line(sku="B" * 65)]),
    _order("I" * 65),
    _order(""),
    _order("Å-1"),
    {"items": [_line()]},
    _order(12345),
    # the list of lines
    {"orderId": "L-1"},
    _order("L-2", []),
    _order("L-3", "BOLT-10"),
    _order("L-4", ["BOLT-10"]),
    _order("L-5", [None]),
    _order("L-6", [_line(), _line()]),
    _order("L-7", [_line(sku=f"S-{n}") for n in range(50)]),
    _order("L-8", [_line(sku=f"S-{n}") for n in range(51)]),
]

_DRIVER = """
import io.github.vitthal4288264.camunda30.order.*;
import java.util.*;

public class Driver {
    static Map<String, Object> obj(Object... pairs) {
        Map<String, Object> map = new LinkedHashMap<>();
        for (int i = 0; i < pairs.length; i += 2) {
            map.put((String) pairs[i], pairs[i + 1]);
        }
        return map;
    }

    static List<Object> list(Object... values) {
        return new ArrayList<>(Arrays.asList(values));
    }

    public static void main(String[] args) {
        InventoryService inventory = new InMemoryInventory(InMemoryInventory.parseStock("%s"));
        for (Map<String, Object> order : orders()) {
            try {
                Reservation r = inventory.reserve(OrderRequest.fromOrder(order));
                System.out.println(String.join("\\t", "ok", r.status().name(), Objects.toString(r.reservationId(), ""),
                        Objects.toString(r.reason(), "")));
            } catch (IllegalArgumentException | ConflictingOrderException problem) {
                String kind = problem instanceof ConflictingOrderException ? "conflict" : "invalid";
                System.out.println(String.join("\\t", kind, problem.getMessage()));
            }
        }
    }

    static List<Map<String, Object>> orders() {
        List<Map<String, Object>> all = new ArrayList<>();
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
        return f"Integer.valueOf({value})"
    if isinstance(value, float):
        return f"Double.valueOf({value!r})"
    if isinstance(value, str):
        # Built from char codes: no escaping rules of javac to get wrong.
        return f"new String(new char[]{{{','.join(str(ord(c)) for c in value)}}})"
    # "(Object) null" keeps a list of one null from being read as a null array.
    if isinstance(value, list):
        return f"list({', '.join('(Object) ' + _java_literal(v) for v in value)})"
    if isinstance(value, dict):
        pairs = ", ".join(f"{_java_literal(k)}, {_java_literal(v)}" for k, v in value.items())
        return f"obj({pairs})"
    raise TypeError(type(value).__name__)


def _driver_source() -> str:
    lines = [f"        all.add({_java_literal(order)});" for order in ORDERS]
    return _DRIVER % (SEED, "\n".join(lines))


def _answer(row: list[str]) -> dict:
    if row[0] == "ok":
        return {"status": row[1], "reservationId": row[2] or None, "reason": row[3] or None}
    return {row[0]: row[1]}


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
    if len(rows) != len(ORDERS):
        raise RuntimeError(f"expected {len(ORDERS)} answers from Java, got {len(rows)}")
    return {
        "generated_by": "tools/java_inventory_cases.py, running the classes of java/.../order/ on one inventory",
        "seed": SEED,
        "steps": [{"order": order, "answer": _answer(row)} for order, row in zip(ORDERS, rows)],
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
        if committed != answers:
            print(f"{FIXTURE.relative_to(ROOT)} no longer matches the Java inventory", file=sys.stderr)
            return 1
        print(f"{FIXTURE.relative_to(ROOT)} matches the Java inventory ({len(ORDERS)} orders)")
        return 0
    FIXTURE.write_text(json.dumps(answers, indent=1, ensure_ascii=True) + "\n", encoding="ascii")
    print(f"wrote {FIXTURE.relative_to(ROOT)}: {len(ORDERS)} orders")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
