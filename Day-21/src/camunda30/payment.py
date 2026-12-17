"""The payment API of days 11 and 12, as the Python worker of day 19 uses it. The twin of the Java classes in
java/.../payment/ (PaymentRequest, PaymentResponse, PaymentApiSettings, HttpPaymentClient).

The API is made up, and tools/payment_stub.py stands in for it. Its contract: POST {base}/payments with a JSON request and
an Idempotency-Key header; 200 or 201 with a JSON answer is an answer, anything else is a PaymentApiError. The client
does not retry: retries belong to the job.

Three things worth knowing:

* nothing here puts the token, the request or the response body into an error message, because a failed job carries
  the message to the cluster and to logs;
* the timeout is two limits. httpx applies its number to each phase (connect, write, read) separately, so a server that
  answers headers at once and then drips its body would never trip it. asyncio.wait_for adds a limit on the whole call;
* tests/java_payment_cases.json holds what the real Java classes answered for the same orders (tools/java_payment_cases.py
  records it), and a test compares PaymentRequest with it, message for message.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from .config import ConfigurationError

BASE_URL_VARIABLE = "PAYMENT_API_BASE_URL"
TOKEN_VARIABLE = "PAYMENT_API_TOKEN"
TIMEOUT_VARIABLE = "PAYMENT_API_TIMEOUT_SECONDS"
# The local stub of tools/payment_stub.py, as in the Java application.yaml.
DEFAULT_BASE_URL = "http://localhost:8089"
DEFAULT_TIMEOUT_SECONDS = 10.0

APPROVED = "APPROVED"
DECLINED = "DECLINED"
_STATUSES = (APPROVED, DECLINED)

_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
# A sanity limit of this project, not a rule of any payment system.
MAX_INTEGER_DIGITS = 12
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _currency_table(*groups: tuple[int, str]) -> dict[str, int]:
    return {code: decimals for decimals, codes in groups for code in codes.split()}


# Number of decimals per currency code, as java.util.Currency of JDK 21 knows them (Currency.getDefaultFractionDigits),
# including a few obsolete codes. Python has no ISO 4217 table of its own, and the Java code decides what an order may
# carry, so this is a copy of the JDK's answer. The 15 pseudo currencies with -1 decimals (XXX, XAU ...) are left out
# on purpose: the Java code refuses them. tests/java_payment_cases.json holds the JDK's table, and a test compares.
CURRENCY_DECIMALS = _currency_table(
    (0, """
    ADP BEF BIF BYB BYR CLP DJF ESP GNF GRD ISK ITL JPY KMF KRW LUF MGF PTE PYG ROL RWF TPE TRL UGX UYI VND VUV XAF
    XOF XPF
    """),
    (2, """
    AED AFA AFN ALL AMD ANG AOA ARS ATS AUD AWG AYM AZM AZN BAM BBD BDT BGL BGN BMD BND BOB BOV BRL BSD BTN BWP BYN
    BZD CAD CDF CHE CHF CHW CNY COP COU CRC CSD CUC CUP CVE CYP CZK DEM DKK DOP DZD EEK EGP ERN ETB EUR FIM FJD FKP
    FRF GBP GEL GHC GHS GIP GMD GTQ GWP GYD HKD HNL HRK HTG HUF IDR IEP ILS INR IRR JMD KES KGS KHR KPW KYD KZT LAK
    LBP LKR LRD LSL LTL LVL MAD MDL MGA MKD MMK MNT MOP MRO MRU MTL MUR MVR MWK MXN MXV MYR MZM MZN NAD NGN NIO NLG
    NOK NPR NZD PAB PEN PGK PHP PKR PLN QAR RON RSD RUB RUR SAR SBD SCR SDD SDG SEK SGD SHP SIT SKK SLE SLL SOS SRD
    SRG SSP STD STN SVC SYP SZL THB TJS TMM TMT TOP TRY TTD TWD TZS UAH USD USN USS UYU UZS VEB VED VEF VES WST XAD
    XCD XCG YER YUM ZAR ZMK ZMW ZWD ZWG ZWL ZWN ZWR
    """),
    (3, "BHD IQD JOD KWD LYD OMR TND"),
    (4, "CLF"),
)


class PaymentApiError(Exception):
    """The payment API gave no usable answer. The charge may or may not have happened.

    status_code is the HTTP status when a response arrived, otherwise None (a timeout, a refused or broken connection).
    payment_failures.reaction_to() decides what to do from it.
    """

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class PaymentRequest:
    """What is sent to the payment API. An instance is always fit to send: the ids are safe to put in an HTTP header,
    and the amount is positive and has exactly the number of decimals of its currency (``Decimal("100.00")``).

    Error messages name the field and never repeat its value. They are the Java ones.
    """

    order_id: str
    customer_id: str
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        _require_id("orderId", self.order_id)
        _require_id("customerId", self.customer_id)
        decimals = CURRENCY_DECIMALS.get(self.currency) if isinstance(self.currency, str) else None
        if decimals is None:
            raise ValueError("currency must be an ISO 4217 currency code")
        amount = self.amount
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise ValueError("amount must be greater than zero")
        _, digits, exponent = amount.as_tuple()
        digits = list(digits)
        while len(digits) > 1 and digits[-1] == 0:  # the shortest form: 100.50 is 10050E-2 -> 1005E-1
            digits.pop()
            exponent += 1
        if -exponent > decimals:
            raise ValueError("amount has more decimals than the currency allows")
        if len(digits) + exponent > MAX_INTEGER_DIGITS:
            raise ValueError("amount is too large")
        object.__setattr__(self, "amount", amount.quantize(Decimal(1).scaleb(-decimals)))

    @classmethod
    def from_order(cls, order: Mapping[str, object]) -> PaymentRequest:
        """Reads the ``order`` process variable: orderId, customerId, amount (a number) and currency.

        Raises ValueError with one of the Java messages. The problems are checked in the Java order: the amount's type
        first, then the two ids, the currency, and the value of the amount last.
        """
        amount = order.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or (
            isinstance(amount, float) and not math.isfinite(amount)
        ):
            raise ValueError("amount must be a number")
        # Through the text form of a float, never Decimal(float), which would copy the binary rounding error.
        exact = Decimal(amount) if isinstance(amount, int) else Decimal(repr(amount))
        return cls(_text(order, "orderId"), _text(order, "customerId"), exact, _text(order, "currency"))

    @property
    def idempotency_key(self) -> str:
        """Identifies the charge to the payment API. Built from the order, not from the job, so a retry, a job timeout
        and a second process instance for the same order all send the same key."""
        return f"order-{self.order_id}"

    def to_json(self) -> bytes:
        """The request body. json.dumps cannot write a Decimal, and a float would lose the decimals of the currency."""
        return (
            '{"orderId": %s, "customerId": %s, "amount": %s, "currency": %s}'
            % (json.dumps(self.order_id), json.dumps(self.customer_id), format(self.amount, "f"), json.dumps(self.currency))
        ).encode("utf-8")


def _text(order: Mapping[str, object], field_name: str) -> str | None:
    value = order.get(field_name)
    return value if isinstance(value, str) else None


def _require_id(field_name: str, value: object) -> None:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"{field_name} must be 1 to 64 letters, digits, dots, underscores or hyphens")


@dataclass(frozen=True)
class PaymentResponse:
    """The part of the payment API's answer that this application uses. Other fields are ignored, so the API can add
    some without breaking the worker. A decline is an answer, not an error: the process decides what happens next."""

    payment_id: str
    status: str  # APPROVED or DECLINED
    decline_reason: str | None = None


def parse_response(body: bytes, status_code: int) -> PaymentResponse:
    """The answer of a 200 or 201, or a PaymentApiError that does not quote the body."""
    try:
        data = json.loads(body)
    except ValueError:  # JSONDecodeError and UnicodeDecodeError; both quote the body in their text
        raise PaymentApiError(f"payment API answered HTTP {status_code} with unreadable JSON", status_code) from None
    if data is not None and not isinstance(data, dict):
        raise PaymentApiError(f"payment API answered HTTP {status_code} with unreadable JSON", status_code)
    data = data or {}
    status, payment_id = data.get("status"), data.get("paymentId")
    if status is not None and status not in _STATUSES or payment_id is not None and not isinstance(payment_id, str):
        raise PaymentApiError(f"payment API answered HTTP {status_code} with unreadable JSON", status_code)
    if status is None or not payment_id or not payment_id.strip():
        raise PaymentApiError(f"payment API answered HTTP {status_code} without paymentId and status", status_code)
    reason = data.get("declineReason")
    return PaymentResponse(payment_id, status, reason if isinstance(reason, str) else None)


@dataclass(frozen=True)
class PaymentApiSettings:
    """Where the payment API is and how to talk to it. Checked when built; the messages name the variable and never
    repeat a value.

    base_url: for example https://payments.example.com/api ("/payments" is appended).
    token: bearer token, or None. A blank value counts as None.
    timeout_seconds: the longest one call may take, from start to the last byte of the answer.
    """

    base_url: str = DEFAULT_BASE_URL
    token: str | None = field(default=None, repr=False)
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        token = self.token.strip() if isinstance(self.token, str) else None
        object.__setattr__(self, "token", token or None)
        problems = _problems(self.base_url, self.token, self.timeout_seconds)
        if problems:
            raise ConfigurationError(problems)

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> PaymentApiSettings:
        env = os.environ if env is None else env
        problems: list[str] = []
        base_url = (env.get(BASE_URL_VARIABLE) or "").strip() or DEFAULT_BASE_URL
        token = (env.get(TOKEN_VARIABLE) or "").strip() or None
        raw_timeout = (env.get(TIMEOUT_VARIABLE) or "").strip()
        timeout = DEFAULT_TIMEOUT_SECONDS
        if raw_timeout:
            try:
                timeout = float(raw_timeout)
            except ValueError:
                problems.append(f"{TIMEOUT_VARIABLE} must be a number of seconds")
        problems.extend(_problems(base_url, token, timeout))
        if problems:
            raise ConfigurationError(list(dict.fromkeys(problems)))
        return cls(base_url, token, timeout)

    @property
    def payments_url(self) -> str:
        return self.base_url.rstrip("/") + "/payments"

    def describe(self) -> str:
        """One line for a log: never the token."""
        return f"{self.base_url}, token {'set' if self.token else 'none'}, timeout {self.timeout_seconds:g} s"


def _problems(base_url: str, token: str | None, timeout_seconds: float) -> list[str]:
    problems: list[str] = []
    host = None
    scheme = ""
    try:
        parts = urlsplit(base_url)
        host, scheme = parts.hostname, parts.scheme
        _ = parts.port  # raises ValueError for a port that is not a number
        if scheme not in ("http", "https") or not host:
            problems.append(f"{BASE_URL_VARIABLE} must be an http or https URL with a host")
        elif parts.username is not None or parts.password is not None or parts.query or parts.fragment:
            problems.append(f"{BASE_URL_VARIABLE} must not contain credentials, a query or a fragment")
    except ValueError:
        problems.append(f"{BASE_URL_VARIABLE} must be an http or https URL with a host")
    if token is not None:
        # An HTTP library may quote a header value it rejects, which would put the token into a log.
        if not all(" " < char < "\x7f" for char in token):
            problems.append(f"{TOKEN_VARIABLE} has characters that cannot go into a header")
        elif scheme != "https" and host not in _LOOPBACK_HOSTS:
            problems.append(f"refusing to send {TOKEN_VARIABLE} over plain http to another host")
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not math.isfinite(timeout_seconds)
        or timeout_seconds <= 0
    ):
        problems.append(f"{TIMEOUT_VARIABLE} must be a positive number of seconds")
    return problems


class PaymentClient(Protocol):
    """The one thing the worker needs from a payment system. A protocol, so worker tests need no HTTP server."""

    async def charge(self, request: PaymentRequest, idempotency_key: str) -> PaymentResponse:
        """Charges once per idempotency key. Raises PaymentApiError when no usable answer arrived."""
        ...


class HttpPaymentClient:
    """PaymentClient over HTTP and JSON, with httpx. Use it as an async context manager, so the connection pool is closed.

    No redirects are followed: a 3xx is an answer the code does not know, and a redirect could carry the token elsewhere.
    """

    def __init__(self, settings: PaymentApiSettings, *, http: httpx.AsyncClient | None = None):
        self._settings = settings
        self._owns_http = http is None
        self._http = (
            http
            if http is not None
            else httpx.AsyncClient(timeout=httpx.Timeout(settings.timeout_seconds), follow_redirects=False)
        )

    async def __aenter__(self) -> HttpPaymentClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def charge(self, request: PaymentRequest, idempotency_key: str) -> PaymentResponse:
        headers = {"Content-Type": "application/json", "Accept": "application/json", "Idempotency-Key": idempotency_key}
        if self._settings.token:
            headers["Authorization"] = f"Bearer {self._settings.token}"
        seconds = self._settings.timeout_seconds
        try:
            response = await asyncio.wait_for(
                self._http.post(self._settings.payments_url, content=request.to_json(), headers=headers), seconds
            )
        except (asyncio.TimeoutError, httpx.TimeoutException):
            raise PaymentApiError(f"payment API did not answer within {seconds:g} s") from None
        except httpx.HTTPError as error:
            raise PaymentApiError(f"payment API call failed: {type(error).__name__}") from error
        if response.status_code not in (200, 201):
            raise PaymentApiError(f"payment API answered HTTP {response.status_code}", response.status_code)
        return parse_response(response.content, response.status_code)
