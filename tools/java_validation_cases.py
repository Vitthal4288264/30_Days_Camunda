#!/usr/bin/env python3
"""Record what the Java customer validator of day 9 answers, so the Python rules of day 16 can be compared with it.

    python3 tools/java_validation_cases.py            # rewrite python/tests/java_validation_cases.json
    python3 tools/java_validation_cases.py --check    # exit 1 when the file no longer matches the Java code

Needs a JDK (javac and java, 17 or later). Nothing else: CustomerValidator has no dependencies, so this compiles the
two real source files from java/ together with a small driver that feeds them the cases below.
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
JAVA_PACKAGE = "io/github/vitthal4288264/camunda30/validation"
SOURCES = [ROOT / "java/src/main/java" / JAVA_PACKAGE / name for name in ("CustomerValidator.java", "ValidationResult.java")]
FIXTURE = ROOT / "python/tests/java_validation_cases.json"

_OK = {"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}


def _with(**changes) -> dict:
    return {**_OK, **changes}


CASES: list[dict] = [
    _OK,
    {},
    _with(email="ola", country="NO"),
    _with(extra="ignored"),
    # wrong JSON types
    _with(customerId=1001),
    _with(name=True, email=["a@b.co"], country={"code": "IN"}),
    _with(customerId=12.5),
    # missing values
    {"customerId": None, "name": None, "email": None, "country": None},
    _with(customerId="", name="   ", email="\t\n", country=" "),
    # what counts as blank differs between Java and Python for a few characters
    _with(name=" "),
    _with(name=" "),
    _with(name=" "),
    _with(name=" "),
    _with(name="\u0085"),
    _with(name="\u001c"),
    _with(name="　"),
    # email shape
    *[
        _with(email=email)
        for email in (
            "a@b.co", "a@b", "a@@b.co", "a b@c.co", "a@b c.co", "a@b..co", "a@.b.co", "a@b.co.", "@b.co", "a@",
            "a@b.co\n", " a@b.co", "a b@c.co", "a b@c.co", "a\u000bb@c.co", "a\u001cb@c.co",
            "é@exämple.org", "x+tag@sub.example.co.uk",
        )
    ],
    # country codes
    *[_with(country=country) for country in ("GB", "UK", "in", "XX", "XK", "IN ", "IND", "AQ")],
]

_DRIVER = """
import io.github.vitthal4288264.camunda30.validation.CustomerValidator;
import java.util.*;

public class Driver {
    static String hex(String s) {
        StringBuilder out = new StringBuilder();
        s.chars().forEach(c -> out.append(String.format("%%04x", c)));
        return out.toString();
    }

    public static void main(String[] args) {
        CustomerValidator validator = new CustomerValidator();
        for (Map<String, Object> customer : cases()) {
            System.out.println("case\\t" + String.join("\\t", validator.validate(customer).errors()));
        }
        System.out.println("countries\\t" + String.join("\\t", new TreeSet<>(Arrays.asList(Locale.getISOCountries()))));
    }

    static List<Map<String, Object>> cases() {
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
        return f"Integer.valueOf({value})"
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
    for customer in CASES:
        lines.append("        m = new LinkedHashMap<>();")
        lines.extend(f"        m.put({_java_literal(k)}, {_java_literal(v)});" for k, v in customer.items())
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
    errors = [[e for e in row[1:] if e] for row in rows if row[0] == "case"]
    countries = next(row[1:] for row in rows if row[0] == "countries")
    if len(errors) != len(CASES):
        raise RuntimeError(f"expected {len(CASES)} answers from Java, got {len(errors)}")
    return {
        "generated_by": "tools/java_validation_cases.py, running java/.../validation/CustomerValidator.java",
        "countries": countries,
        "cases": [{"customer": customer, "errors": answer} for customer, answer in zip(CASES, errors)],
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
            print(f"{FIXTURE.relative_to(ROOT)} no longer matches the Java validator", file=sys.stderr)
            return 1
        print(f"{FIXTURE.relative_to(ROOT)} matches the Java validator ({len(CASES)} cases)")
        return 0
    FIXTURE.write_text(json.dumps(answers, indent=1, ensure_ascii=True) + "\n", encoding="ascii")
    print(f"wrote {FIXTURE.relative_to(ROOT)}: {len(CASES)} cases, {len(answers['countries'])} country codes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
