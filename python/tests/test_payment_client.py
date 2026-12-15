"""The HTTP payment client against local servers on the loopback interface (not a payment system)."""

import asyncio
import json
import socket
import threading
import time
from decimal import Decimal

import httpx
import pytest

from camunda30.payment import HttpPaymentClient, PaymentApiError, PaymentApiSettings, PaymentRequest, PaymentResponse
from payment_api_server import Answer, ScriptedPaymentApi, approved

REQUEST = PaymentRequest.from_order({"orderId": "A-2001", "customerId": "C-1001", "amount": 100, "currency": "INR"})
SECRET_TOKEN = "tok-SECRET-123"


def charge(api, *, token=None, timeout=5.0, base_path=""):
    async def scenario():
        settings = PaymentApiSettings(api.url + base_path, token, timeout)
        async with HttpPaymentClient(settings) as client:
            return await client.charge(REQUEST, REQUEST.idempotency_key)

    return asyncio.run(scenario())


def failure_of(api, **kwargs) -> PaymentApiError:
    with pytest.raises(PaymentApiError) as problem:
        charge(api, **kwargs)
    return problem.value


# --- what is sent -----------------------------------------------------------------------------------------------


def test_a_charge_sends_the_request_with_the_idempotency_key_and_reads_the_answer():
    with ScriptedPaymentApi(approved("pay-7")) as api:
        response = charge(api)
    assert response == PaymentResponse("pay-7", "APPROVED", None)
    (seen,) = api.requests
    assert (seen.method, seen.path) == ("POST", "/payments")
    assert seen.headers["idempotency-key"] == "order-A-2001"
    assert seen.headers["content-type"] == "application/json" and seen.headers["accept"] == "application/json"
    assert "authorization" not in seen.headers
    assert json.loads(seen.body, parse_float=Decimal) == {
        "orderId": "A-2001", "customerId": "C-1001", "amount": Decimal("100.00"), "currency": "INR",
    }
    assert seen.body == REQUEST.to_json()


def test_the_token_is_sent_as_a_bearer_token_and_the_base_path_is_kept():
    with ScriptedPaymentApi() as api:
        charge(api, token=SECRET_TOKEN, base_path="/api/")
    assert api.requests[0].path == "/api/payments"
    assert api.requests[0].headers["authorization"] == f"Bearer {SECRET_TOKEN}"


def test_a_200_and_a_decline_are_answers_too():
    declined = {"paymentId": "pay-9", "status": "DECLINED", "declineReason": "over the limit"}
    with ScriptedPaymentApi(Answer(200, declined)) as api:
        assert charge(api) == PaymentResponse("pay-9", "DECLINED", "over the limit")


# --- what goes wrong: the status is kept, nothing secret is quoted ----------------------------------------------


@pytest.mark.parametrize("status", [400, 401, 403, 404, 408, 409, 422, 429, 500, 502, 503, 504, 204, 302])
def test_any_other_status_is_an_error_that_carries_the_status(status):
    body = {"error": "SECRET-BODY", "token": SECRET_TOKEN}
    with ScriptedPaymentApi(Answer(status, body)) as api:
        problem = failure_of(api, token=SECRET_TOKEN)
    assert problem.status_code == status
    assert str(problem) == f"payment API answered HTTP {status}"
    assert "SECRET" not in str(problem) and "SECRET" not in repr(problem)


def test_a_redirect_is_not_followed_and_the_token_does_not_travel_on():
    with ScriptedPaymentApi() as elsewhere:
        # The scripted server cannot set a header, so a tiny raw socket server plays the redirect to the other API.
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        reply = f"HTTP/1.1 302 Found\r\nLocation: {elsewhere.url}/payments\r\nContent-Length: 0\r\n\r\n".encode()

        def serve():
            connection, _ = server.accept()
            connection.recv(65536)
            connection.sendall(reply)
            connection.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            async def scenario():
                settings = PaymentApiSettings(f"http://127.0.0.1:{port}", SECRET_TOKEN, 5)
                async with HttpPaymentClient(settings) as client:
                    await client.charge(REQUEST, REQUEST.idempotency_key)

            with pytest.raises(PaymentApiError) as problem:
                asyncio.run(scenario())
        finally:
            server.close()
            thread.join(2)
    assert problem.value.status_code == 302
    assert elsewhere.requests == []


@pytest.mark.parametrize(
    "answer",
    [
        Answer(201, b"<html>SECRET-BODY</html>"),
        Answer(201, b""),
        Answer(200, {"status": "APPROVED"}),
        Answer(201, {"paymentId": "p", "status": "SECRET-STATUS"}),
    ],
    ids=["html", "empty", "no payment id", "unknown status"],
)
def test_an_unusable_2xx_keeps_its_status_and_does_not_quote_the_body(answer):
    with ScriptedPaymentApi(answer) as api:
        problem = failure_of(api)
    assert problem.status_code == answer.status
    assert "SECRET" not in str(problem)


def test_nobody_listening_is_an_error_without_a_status():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # the port is free again now
    async def scenario():
        async with HttpPaymentClient(PaymentApiSettings(f"http://127.0.0.1:{port}", None, 2)) as client:
            await client.charge(REQUEST, REQUEST.idempotency_key)

    with pytest.raises(PaymentApiError) as problem:
        asyncio.run(scenario())
    assert problem.value.status_code is None
    assert str(problem.value) == "payment API call failed: ConnectError"
    assert isinstance(problem.value.__cause__, httpx.ConnectError)


# --- timeouts -------------------------------------------------------------------------------------------------------


def test_an_api_that_does_not_answer_ends_after_the_timeout_without_a_status():
    started = time.monotonic()
    with ScriptedPaymentApi(Answer(201, {"paymentId": "p", "status": "APPROVED"}, delay=3.0)) as api:
        problem = failure_of(api, timeout=0.3)
    assert time.monotonic() - started < 2.5
    assert problem.status_code is None
    assert str(problem) == "payment API did not answer within 0.3 s"


def test_a_body_that_drips_is_cut_off_by_the_deadline_though_no_single_wait_is_long():
    """Headers come at once and a byte arrives every 50 ms, so httpx's per-read timeout (0.4 s) never trips.
    Only the limit on the whole call, 0.4 s here as well, ends it."""
    body = {"paymentId": "pay-1", "status": "APPROVED", "note": "x" * 60}
    drip = Answer(201, body, drip=0.05)  # about 4 s for the whole body

    async def plain_httpx():
        async with httpx.AsyncClient(timeout=httpx.Timeout(0.4)) as http:
            started = time.monotonic()
            await asyncio.wait_for(http.post(f"{api.url}/payments", content=b"{}"), 1.2)
            return time.monotonic() - started

    with ScriptedPaymentApi(drip) as api:
        # Control: httpx alone is still waiting for the body after the whole second it was given.
        with pytest.raises(asyncio.TimeoutError):
            asyncio.run(plain_httpx())
        started = time.monotonic()
        problem = failure_of(api, timeout=0.4)
    assert time.monotonic() - started < 2.0
    assert str(problem) == "payment API did not answer within 0.4 s" and problem.status_code is None


# --- the client itself ---------------------------------------------------------------------------------------------


def test_the_client_closes_what_it_opened_and_leaves_a_shared_http_client_open():
    async def scenario():
        own = HttpPaymentClient(PaymentApiSettings())
        async with own:
            pass
        shared_http = httpx.AsyncClient()
        async with HttpPaymentClient(PaymentApiSettings(), http=shared_http):
            pass
        still_open = not shared_http.is_closed
        await shared_http.aclose()
        return own._http.is_closed, still_open

    assert asyncio.run(scenario()) == (True, True)


def test_two_charges_at_once_both_get_their_answers():
    with ScriptedPaymentApi(Answer(201, {"paymentId": "pay-1", "status": "APPROVED"}, delay=0.2)) as api:

        async def scenario():
            async with HttpPaymentClient(PaymentApiSettings(api.url, None, 5)) as client:
                started = time.monotonic()
                answers = await asyncio.gather(*(client.charge(REQUEST, f"order-{n}") for n in range(2)))
                return answers, time.monotonic() - started

        answers, elapsed = asyncio.run(scenario())
    assert [a.payment_id for a in answers] == ["pay-1", "pay-1"]
    assert elapsed < 0.38  # overlapped: one call is 0.2 s
    assert {r.headers["idempotency-key"] for r in api.requests} == {"order-0", "order-1"}
