#!/usr/bin/env python3
"""Generate a batch of customer verification requests, the input of the day 23 multi-instance models.

    python tools/generate_verification_batch.py --output batch.json
    python tools/generate_verification_batch.py --count 100 --seed 23 --rejected 15 --output batch.json --expected expected.json
    python tools/camunda_ops.py start --process-id batch-customer-verification --variables @batch.json

The output is the variables document of a new process instance: `batchId` and `requests`, a list with one entry per
customer to verify. Each entry holds a `requestId` and a `customer` object with the fields the validate-customer
workers of day 9 and day 16 read (customerId, name, email, country). Some customers break exactly the rules those
workers check, so the batch holds a known number of rejections. `--expected` writes down which requests those are and
the messages the workers give, so a run can be compared with what was promised.

The same seed gives the same batch, byte for byte. All people are made up and every address ends in example.com.
Standard library only; nothing here talks to a cluster.

The 8.10 variables page says the payload of a process instance is limited to 4 MB, that about 1.5 MB is safe for a
command that carries variables (such as starting an instance) and that 1 MB or less is a good target. --max-bytes
(default 1,000,000) stops the script when the batch would be bigger.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

DEFAULT_COUNT = 100
DEFAULT_SEED = 23
REJECTED_SHARE = 0.15  # default share of rejected customers: 15 of 100
DEFAULT_MAX_BYTES = 1_000_000

FIRST_NAMES = ["Asha", "Ravi", "Meera", "Karan", "Isha", "Neel", "Tara", "Omar", "Lena", "Jonas", "Sofia", "Mateo"]
LAST_NAMES = ["Rao", "Iyer", "Shah", "Nair", "Patel", "Mehta", "Keller", "Novak", "Silva", "Haas", "Lund", "Costa"]
COUNTRIES = ["IN", "DE", "NL", "SE", "ES", "PT", "FR", "IT", "PL", "NO"]

# The messages are the ones CustomerValidator.java (day 9) gives; the Python twin (day 16) gives the same ones.
EMAIL_REQUIRED = "email is required"
EMAIL_INVALID = "email is not a valid address"
COUNTRY_INVALID = "country must be a two-letter ISO 3166 code in upper case"
NAME_REQUIRED = "name is required"
ID_NOT_TEXT = "customerId must be text"


def _drop_email(customer: dict) -> list[str]:
    del customer["email"]
    return [EMAIL_REQUIRED]


def _bad_email(customer: dict) -> list[str]:
    customer["email"] = customer["name"].split()[0].lower() + "-at-example.com"
    return [EMAIL_INVALID]


def _lower_case_country(customer: dict) -> list[str]:
    customer["country"] = customer["country"].lower()
    return [COUNTRY_INVALID]


def _unknown_country(customer: dict) -> list[str]:
    customer["country"] = "XX"
    return [COUNTRY_INVALID]


def _blank_name(customer: dict) -> list[str]:
    customer["name"] = "   "
    return [NAME_REQUIRED]


def _numeric_id(customer: dict) -> list[str]:
    customer["customerId"] = int(customer["customerId"].split("-")[1])
    return [ID_NOT_TEXT]


def _email_and_country(customer: dict) -> list[str]:
    del customer["email"]
    customer["country"] = ""
    return [EMAIL_REQUIRED, "country is required"]  # one message per broken field, in the validator's field order


# A defect changes a valid customer in place and returns the messages the validators give for the result.
DEFECTS = [_drop_email, _bad_email, _lower_case_country, _unknown_country, _blank_name, _numeric_id, _email_and_country]


class BatchError(ValueError):
    """The arguments cannot make a batch."""


def build_batch(count: int = DEFAULT_COUNT, seed: int = DEFAULT_SEED, rejected: int | None = None) -> tuple[dict, dict]:
    """The variables of a new batch, and what the validate-customer workers are expected to answer for it.

    The defects are dealt out in turn, in an order the seed decides, so a batch with at least as many rejections as
    there are kinds of defect holds every kind.
    """
    if count < 0:
        raise BatchError("--count cannot be negative")
    if rejected is None:
        rejected = round(count * REJECTED_SHARE)
    if not 0 <= rejected <= count:
        raise BatchError(f"--rejected must be between 0 and --count ({count}), got {rejected}")
    rng = random.Random(seed)
    broken = set(rng.sample(range(count), rejected))
    defect_order = rng.sample(DEFECTS, len(DEFECTS))
    dealt = 0
    requests: list[dict] = []
    expected_errors: dict[str, list[str]] = {}
    for index in range(count):
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        request_id = f"REQ-{index + 1:04d}"
        customer = {
            "customerId": f"C-{1001 + index}",
            "name": f"{first} {last}",
            "email": f"{first}.{last}.{1001 + index}@example.com".lower(),
            "country": rng.choice(COUNTRIES),
        }
        if index in broken:
            expected_errors[request_id] = defect_order[dealt % len(defect_order)](customer)
            dealt += 1
        requests.append({"requestId": request_id, "customer": customer})
    batch_id = f"BATCH-{seed:04d}-{count}"
    batch = {"batchId": batch_id, "requests": requests}
    expected = {
        "batchId": batch_id,
        "requestCount": count,
        "validCount": count - rejected,
        "rejectedCount": rejected,
        "rejected": expected_errors,
    }
    return batch, expected


def encode(document: dict) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate a batch of customer verification requests (day 23).")
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT, help=f"requests in the batch (default {DEFAULT_COUNT})")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"same seed, same batch (default {DEFAULT_SEED})")
    parser.add_argument("--rejected", type=int, help="customers that break a rule (default: 15 percent of --count)")
    parser.add_argument("--output", type=Path, help="write the variables here (default: standard output)")
    parser.add_argument("--expected", type=Path, help="also write which requests the workers should reject, and why")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES, help=f"refuse a batch bigger than this (default {DEFAULT_MAX_BYTES})")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        batch, expected = build_batch(args.count, args.seed, args.rejected)
    except BatchError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    text = encode(batch)
    size = len(text.encode("utf-8"))
    if size > args.max_bytes:
        print(f"error: the batch is {size} bytes, over --max-bytes {args.max_bytes}. The 8.10 variables page "
              "suggests keeping variables at 1 MB or less; send fewer requests per instance.", file=sys.stderr)
        return 2
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    if args.expected:
        args.expected.write_text(encode(expected), encoding="utf-8")
    print(f"{args.count} requests, {expected['rejectedCount']} expected rejections, {size} bytes of variables", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
