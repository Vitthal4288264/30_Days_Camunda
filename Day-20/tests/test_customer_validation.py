"""The validation rules, without the SDK: the cases of the Java tests, and a comparison with what Java really answered."""

import json
from pathlib import Path

import pytest

from camunda30.customer_validation import ISO_COUNTRIES, validate_customer

# Written by tools/java_validation_cases.py from the real CustomerValidator.java.
JAVA = json.loads(Path(__file__).with_name("java_validation_cases.json").read_text(encoding="ascii"))

VALID = {"customerId": "C-1001", "name": "Asha Rao", "email": "asha.rao@example.com", "country": "IN"}


@pytest.mark.parametrize("case", JAVA["cases"], ids=lambda case: ascii(case["customer"])[:80])
def test_the_rules_answer_what_the_java_validator_answered(case):
    assert validate_customer(case["customer"]) == case["errors"]


def test_the_country_list_is_the_jdk_one():
    assert ISO_COUNTRIES == set(JAVA["countries"])


def test_a_valid_customer_has_no_errors():
    assert validate_customer(VALID) == []


def test_every_broken_rule_is_reported_in_a_fixed_order():
    assert validate_customer({"email": "ola", "country": "no"}) == [
        "customerId is required",
        "name is required",
        "email is not a valid address",
        "country must be a two-letter ISO 3166 code in upper case",
    ]


def test_errors_name_the_field_and_never_repeat_the_value():
    customer = {"customerId": 424242, "name": ["Ola Nordmann"], "email": "ola.secret", "country": "Norway"}
    errors = " ".join(validate_customer(customer))
    for value in ("424242", "Ola", "ola.secret", "Norway"):
        assert value not in errors
