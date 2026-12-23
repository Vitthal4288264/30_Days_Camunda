"""Day 21: the deployed order application on a real engine. Opt-in.

Every other test of this project runs offline. These need a Camunda 8.10 cluster AND the order application with its
payment API running next to it, for example compose.yaml next to Camunda's Docker Compose quickstart. They are skipped
unless INTEGRATION_CAMUNDA_ADDRESS is set:

    INTEGRATION_CAMUNDA_ADDRESS=http://localhost:8080 pytest -m integration

They deploy the order model, start instances and wait for each one to complete. They talk only to the cluster, so what
they check is the application as deployed, not the one imported here. The variables that come back tell which way an
instance went. Order ids are new on every run, because the application remembers the orders it has seen.
"""

import asyncio
import os
import uuid
from pathlib import Path

import pytest
from camunda_orchestration_sdk import ProcessCreationById, ProcessDefinitionId
from camunda_orchestration_sdk.models import ProcessInstanceCreationInstructionBaseVariables

from camunda30.client_factory import build_async_client
from camunda30.config import ConnectionSettings

ADDRESS = os.environ.get("INTEGRATION_CAMUNDA_ADDRESS", "").strip()
# Read now: conftest.py removes CAMUNDA_* from the environment before each test. Credentials set there still apply.
ENVIRONMENT = {**os.environ, "CAMUNDA_REST_ADDRESS": ADDRESS}

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not ADDRESS, reason="INTEGRATION_CAMUNDA_ADDRESS is not set (needs a cluster and the application)"),
]

PROJECT = Path(__file__).resolve().parents[1]
MODEL = "day14_order_fulfillment.bpmn"
CUSTOMER = {"customerId": "C-1001", "name": "Asha Rao", "email": "asha@example.com", "country": "IN"}
# The cluster holds the request open until the instance ends. Shorter than the client's own HTTP timeout (30 s).
COMPLETION_TIMEOUT_MS = 20_000


def client():
    return build_async_client(ConnectionSettings.from_environment(ENVIRONMENT))


def order(sku="BOLT-10", quantity=1, amount=100, order_id=None):
    return {
        "orderId": order_id or f"IT-{uuid.uuid4().hex[:12]}",
        "customerId": "C-1001",
        "amount": amount,
        "currency": "INR",
        "items": [{"sku": sku, "quantity": quantity}],
    }


@pytest.fixture(scope="module", autouse=True)
def deployed_model():
    # python/ keeps the models in ../bpmn, a Day-N snapshot keeps them next to pyproject.toml.
    model = next(p for p in (PROJECT / MODEL, PROJECT.parent / "bpmn" / MODEL) if p.is_file())

    async def deploy():
        async with client() as camunda:
            await camunda.deploy_resources_from_files([model])

    if ADDRESS:
        asyncio.run(deploy())


def run_to_the_end(order_variables, customer=CUSTOMER):
    """Start one instance and return its variables once it has completed. An instance that does not end in time (no
    worker, or an incident) raises an error here."""

    async def run():
        async with client() as camunda:
            result = await camunda.create_process_instance(
                data=ProcessCreationById(
                    process_definition_id=ProcessDefinitionId("order-fulfillment"),
                    variables=ProcessInstanceCreationInstructionBaseVariables.from_dict(
                        {"customer": customer, "order": order_variables}
                    ),
                    await_completion=True,
                    request_timeout=COMPLETION_TIMEOUT_MS,
                )
            )
            return result.variables.to_dict()

    return asyncio.run(run())


def test_a_good_order_is_validated_reserved_and_paid():
    result = run_to_the_end(order())
    assert result["customerValid"] is True
    assert result["reservationStatus"] == "RESERVED"
    assert result["paymentStatus"] == "APPROVED"


def test_an_invalid_customer_ends_before_stock_and_payment():
    result = run_to_the_end(order(), customer={**CUSTOMER, "email": "not-an-address"})
    assert result["customerValid"] is False
    assert "reservationStatus" not in result and "paymentStatus" not in result


def test_an_order_beyond_the_stock_is_never_charged():
    # 1000 is the most one line may ask for (a larger number is a broken order, an incident). The seed holds 100.
    result = run_to_the_end(order(sku="NUT-20", quantity=1_000))
    assert result["reservationStatus"] == "OUT_OF_STOCK"
    assert "paymentStatus" not in result


def test_a_declined_payment_takes_the_declined_path():
    result = run_to_the_end(order(amount=20_000))  # over the stub's limit
    assert result["paymentStatus"] == "DECLINED"
    assert result["paymentDeclineReason"]


def test_a_refused_charge_reaches_the_error_boundary_event():
    first = order()
    run_to_the_end(first)
    # The same order id with another amount: the stock decision repeats, the payment API refuses the reused key (409).
    result = run_to_the_end({**first, "amount": 200})
    assert "409" in result["paymentFailureReason"]
    assert "paymentStatus" not in result
