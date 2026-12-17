"""The payment request, response and settings of day 19, and the failure policy, compared with what the Java classes answered.

tests/java_payment_cases.json was recorded by tools/java_payment_cases.py from the real PaymentRequest and
PaymentFailurePolicy classes. No network and no SDK here.
"""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from camunda30 import payment, payment_failures
from camunda30.config import ConfigurationError
from camunda30.payment import (
    CURRENCY_DECIMALS,
    PaymentApiError,
    PaymentApiSettings,
    PaymentRequest,
    PaymentResponse,
    parse_response,
)
from camunda30.payment_failures import Reaction, reaction_to, retry_back_off_ms

JAVA = json.loads((Path(__file__).parent / "java_payment_cases.json").read_text(encoding="ascii"))
ORDER = {"orderId": "A-1001", "customerId": "C-1001", "amount": 1499.5, "currency": "INR"}


def _label(case):
    return json.dumps(case["order"], sort_keys=True)[:100]


# --- the request: the same answers as Java ------------------------------------------------------------------------


@pytest.mark.parametrize("case", JAVA["orders"], ids=_label)
def test_an_order_gives_the_same_request_or_the_same_message_as_in_java(case):
    if "error" in case:
        with pytest.raises(ValueError) as problem:
            PaymentRequest.from_order(case["order"])
        assert str(problem.value) == case["error"]
        return
    request = PaymentRequest.from_order(case["order"])
    expected = case["request"]
    assert request.order_id == expected["orderId"]
    assert request.customer_id == expected["customerId"]
    assert format(request.amount, "f") == expected["amount"]  # the scale counts: "100.00", not "100"
    assert request.currency == expected["currency"]
    assert request.idempotency_key == expected["idempotencyKey"]


def test_the_currency_table_is_the_one_the_jdk_answered():
    known = {code: decimals for code, decimals in JAVA["currencies"].items() if decimals >= 0}
    assert CURRENCY_DECIMALS == known
    pseudo = {code for code, decimals in JAVA["currencies"].items() if decimals < 0}
    assert {"XXX", "XAU", "XTS"} <= pseudo and not pseudo & set(CURRENCY_DECIMALS)


def test_the_recorded_java_file_covers_what_the_port_decides_on():
    # Every status the policy can see, and the cases that matter for the request.
    assert set(JAVA["reactions"]) == {str(status) for status in range(100, 600)} | {"none"}
    assert len(JAVA["orders"]) >= 80


def test_the_request_body_has_the_amount_with_the_decimals_of_its_currency():
    request = PaymentRequest.from_order(ORDER)
    assert request.to_json() == b'{"orderId": "A-1001", "customerId": "C-1001", "amount": 1499.50, "currency": "INR"}'
    sent = json.loads(request.to_json(), parse_float=Decimal)
    assert sent == {"orderId": "A-1001", "customerId": "C-1001", "amount": Decimal("1499.50"), "currency": "INR"}
    yen = PaymentRequest.from_order({**ORDER, "amount": 100, "currency": "JPY"})
    assert b'"amount": 100,' in yen.to_json()


def test_a_float_is_read_through_its_text_not_its_binary_value():
    assert PaymentRequest.from_order({**ORDER, "amount": 19.99}).amount == Decimal("19.99")
    # 0.1 + 0.2 is 0.30000000000000004 as a float, which has 17 decimals: refused, not rounded.
    with pytest.raises(ValueError, match="more decimals"):
        PaymentRequest.from_order({**ORDER, "amount": 0.1 + 0.2})


def test_a_request_built_directly_is_checked_too():
    for amount in (Decimal("NaN"), Decimal("Infinity"), 100.5, "100", None, Decimal(0), Decimal(-1)):
        with pytest.raises(ValueError, match="amount must be greater than zero"):
            PaymentRequest("A-1", "C-1", amount, "INR")
    request = PaymentRequest("A-1", "C-1", Decimal("5"), "EUR")
    assert request.amount == Decimal("5.00") and str(request.amount) == "5.00"
    with pytest.raises(AttributeError):
        request.amount = Decimal(1)  # frozen


def test_error_messages_never_repeat_the_value():
    secret = "SECRET-123 456"
    for field in ("orderId", "customerId", "currency"):
        with pytest.raises(ValueError) as problem:
            PaymentRequest.from_order({**ORDER, field: secret})
        assert secret not in str(problem.value)


def test_the_idempotency_key_is_built_from_the_order_not_the_job():
    assert PaymentRequest.from_order(ORDER).idempotency_key == "order-A-1001"
    assert PaymentRequest.from_order({**ORDER, "amount": 1}).idempotency_key == "order-A-1001"


# --- the response ----------------------------------------------------------------------------------------------


def test_an_approved_and_a_declined_answer_are_answers():
    assert parse_response(b'{"paymentId": "pay-1", "status": "APPROVED"}', 201) == PaymentResponse("pay-1", "APPROVED", None)
    declined = parse_response(
        b'{"paymentId": "pay-2", "status": "DECLINED", "declineReason": "over the limit", "future": [1]}', 200
    )
    assert declined == PaymentResponse("pay-2", "DECLINED", "over the limit")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"", "unreadable JSON"),
        (b"not json SECRET-BODY", "unreadable JSON"),
        (b'{"paymentId": "p", "status": "SECRET-STATUS"}', "unreadable JSON"),
        (b"\xff\xfe\x00", "unreadable JSON"),
        (b"[1, 2]", "unreadable JSON"),
        (b'"APPROVED"', "unreadable JSON"),
        (b'{"paymentId": "p", "status": "PENDING"}', "unreadable JSON"),
        (b'{"paymentId": "p", "status": 0}', "unreadable JSON"),
        (b'{"paymentId": ["p"], "status": "APPROVED"}', "unreadable JSON"),
        (b"null", "without paymentId and status"),
        (b"{}", "without paymentId and status"),
        (b'{"status": "APPROVED"}', "without paymentId and status"),
        (b'{"paymentId": "pay-1"}', "without paymentId and status"),
        (b'{"paymentId": "  ", "status": "APPROVED"}', "without paymentId and status"),
        (b'{"paymentId": null, "status": null}', "without paymentId and status"),
    ],
)
def test_an_unusable_answer_is_an_error_that_keeps_the_status_and_does_not_quote_the_body(body, message):
    with pytest.raises(PaymentApiError) as problem:
        parse_response(body, 200)
    assert message in str(problem.value) and problem.value.status_code == 200
    assert "SECRET" not in str(problem.value)


def test_a_body_that_is_not_json_is_not_quoted_even_in_the_chain():
    with pytest.raises(PaymentApiError) as problem:
        parse_response(b"SECRET-BODY {", 201)
    assert problem.value.__cause__ is None and problem.value.__suppress_context__


# --- the settings ---------------------------------------------------------------------------------------------


def test_nothing_set_means_the_local_stub():
    settings = PaymentApiSettings.from_environment({})
    assert (settings.base_url, settings.token, settings.timeout_seconds) == ("http://localhost:8089", None, 10.0)
    assert settings.payments_url == "http://localhost:8089/payments"


def test_the_variables_are_read_and_blank_counts_as_unset():
    settings = PaymentApiSettings.from_environment({
        "PAYMENT_API_BASE_URL": " https://payments.example.com/api/ ",
        "PAYMENT_API_TOKEN": "  tok-123  ",
        "PAYMENT_API_TIMEOUT_SECONDS": "2.5",
    })
    assert settings.token == "tok-123" and settings.timeout_seconds == 2.5
    assert settings.payments_url == "https://payments.example.com/api/payments"
    blank = PaymentApiSettings.from_environment(
        {"PAYMENT_API_BASE_URL": " ", "PAYMENT_API_TOKEN": " ", "PAYMENT_API_TIMEOUT_SECONDS": ""}
    )
    assert blank == PaymentApiSettings()


@pytest.mark.parametrize(
    ("variable", "value", "problem"),
    [
        ("PAYMENT_API_BASE_URL", "ftp://pay.example.com", "PAYMENT_API_BASE_URL must be an http or https URL with a host"),
        ("PAYMENT_API_BASE_URL", "pay.example.com", "PAYMENT_API_BASE_URL must be an http or https URL with a host"),
        ("PAYMENT_API_BASE_URL", "http://", "PAYMENT_API_BASE_URL must be an http or https URL with a host"),
        ("PAYMENT_API_BASE_URL", "http://host:port", "PAYMENT_API_BASE_URL must be an http or https URL with a host"),
        ("PAYMENT_API_BASE_URL", "http://u:p@pay.example.com", "must not contain credentials, a query or a fragment"),
        ("PAYMENT_API_BASE_URL", "https://pay.example.com?x=1", "must not contain credentials, a query or a fragment"),
        ("PAYMENT_API_BASE_URL", "https://pay.example.com/#top", "must not contain credentials, a query or a fragment"),
        ("PAYMENT_API_TOKEN", "has space", "PAYMENT_API_TOKEN has characters that cannot go into a header"),
        ("PAYMENT_API_TOKEN", "line\nbreak", "PAYMENT_API_TOKEN has characters that cannot go into a header"),
        ("PAYMENT_API_TOKEN", "töken", "PAYMENT_API_TOKEN has characters that cannot go into a header"),
        ("PAYMENT_API_TIMEOUT_SECONDS", "soon", "PAYMENT_API_TIMEOUT_SECONDS must be a number of seconds"),
        ("PAYMENT_API_TIMEOUT_SECONDS", "0", "PAYMENT_API_TIMEOUT_SECONDS must be a positive number of seconds"),
        ("PAYMENT_API_TIMEOUT_SECONDS", "-3", "PAYMENT_API_TIMEOUT_SECONDS must be a positive number of seconds"),
        ("PAYMENT_API_TIMEOUT_SECONDS", "nan", "PAYMENT_API_TIMEOUT_SECONDS must be a positive number of seconds"),
        ("PAYMENT_API_TIMEOUT_SECONDS", "inf", "PAYMENT_API_TIMEOUT_SECONDS must be a positive number of seconds"),
    ],
)
def test_wrong_settings_are_named_and_the_value_is_not_repeated(variable, value, problem):
    with pytest.raises(ConfigurationError) as error:
        PaymentApiSettings.from_environment({variable: value})
    assert any(problem in line for line in error.value.problems)
    if variable != "PAYMENT_API_TIMEOUT_SECONDS":  # an address or a token must not be echoed; a bad number may be
        assert value.strip() not in str(error.value)


def test_a_token_goes_over_https_or_to_the_loopback_address_only():
    with pytest.raises(ConfigurationError, match="refusing to send PAYMENT_API_TOKEN over plain http"):
        PaymentApiSettings("http://pay.example.com", "tok")
    for base in ("https://pay.example.com", "http://localhost:8089", "http://127.0.0.1:8089", "http://[::1]:8089"):
        assert PaymentApiSettings(base, "tok").token == "tok"
    assert PaymentApiSettings("http://pay.example.com").token is None  # no token, nothing to protect


def test_several_problems_are_reported_together():
    with pytest.raises(ConfigurationError) as error:
        PaymentApiSettings.from_environment(
            {"PAYMENT_API_BASE_URL": "nope", "PAYMENT_API_TIMEOUT_SECONDS": "soon"}
        )
    assert len(error.value.problems) == 2


def test_the_token_is_not_in_repr_or_description():
    settings = PaymentApiSettings("https://pay.example.com", "tok-SECRET")
    assert "SECRET" not in repr(settings) and "SECRET" not in settings.describe()
    assert settings.describe() == "https://pay.example.com, token set, timeout 10 s"
    assert PaymentApiSettings().describe() == "http://localhost:8089, token none, timeout 10 s"


# --- the failure policy -----------------------------------------------------------------------------------------


def _failure(status):
    return PaymentApiError("x", None if status == "none" else int(status))


@pytest.mark.parametrize("status", sorted(JAVA["reactions"]))
def test_every_status_gets_the_reaction_java_gives_it(status):
    assert reaction_to(_failure(status)).value == JAVA["reactions"][status]


@pytest.mark.parametrize("retries_left", sorted(JAVA["backoff_millis"], key=int))
def test_the_back_off_is_the_one_java_waits(retries_left):
    assert retry_back_off_ms(int(retries_left)) == JAVA["backoff_millis"][retries_left]


def test_the_reactions_in_words():
    assert reaction_to(PaymentApiError("no answer")) is Reaction.RETRY_LATER
    assert [reaction_to(_failure(s)) for s in (408, 429, 500, 503, 200)] == [Reaction.RETRY_LATER] * 5
    assert [reaction_to(_failure(s)) for s in (409, 422)] == [Reaction.REJECT] * 2
    assert [reaction_to(_failure(s)) for s in (400, 401, 403, 404, 302)] == [Reaction.NEEDS_OPERATOR] * 5


def test_the_retry_timeline_with_three_retries_in_the_model():
    # attempt 1 fails -> 2 left -> 10 s; attempt 2 fails -> 1 left -> 60 s; attempt 3 fails -> 0 left -> incident
    assert [retry_back_off_ms(left) for left in (2, 1, 0)] == [10_000, 60_000, 60_000]
    assert payment_failures.FIRST_BACK_OFF_MS < payment_failures.LAST_BACK_OFF_MS


def test_the_module_exports_what_the_worker_imports():
    assert payment.PaymentClient and payment.HttpPaymentClient
