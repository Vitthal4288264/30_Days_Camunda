"""The inventory rules without any SDK: agreement with Java, and many coroutines on one stock."""

import asyncio
import contextlib
import json
from pathlib import Path

import pytest

from camunda30.inventory import (
    DEFAULT_STOCK,
    OUT_OF_STOCK,
    RESERVED,
    ConflictingOrderError,
    InMemoryInventory,
    OrderError,
    OrderRequest,
    parse_stock,
)

JAVA = json.loads((Path(__file__).parent / "java_inventory_cases.json").read_text(encoding="utf-8"))


def order(order_id, sku="BOLT-10", quantity=1) -> OrderRequest:
    return OrderRequest.from_order({"orderId": order_id, "items": [{"sku": sku, "quantity": quantity}]})


async def database_round_trip():
    """Gives other coroutines their turn, as any real await on a database would."""
    await asyncio.sleep(0)


def test_the_answers_are_the_java_ones_for_the_same_orders_in_the_same_sequence():
    async def replay():
        inventory = InMemoryInventory(parse_stock(JAVA["seed"]))
        answers = []
        for step in JAVA["steps"]:
            try:
                reservation = await inventory.reserve(OrderRequest.from_order(step["order"]))
            except OrderError as problem:
                answers.append({"invalid": str(problem)})
            except ConflictingOrderError as problem:
                answers.append({"conflict": str(problem)})
            else:
                answers.append({
                    "status": reservation.status,
                    "reservationId": reservation.reservation_id,
                    "reason": reservation.reason,
                })
        return answers

    assert len(JAVA["steps"]) >= 40
    assert asyncio.run(replay()) == [step["answer"] for step in JAVA["steps"]]


@pytest.mark.parametrize("quantity", [float("nan"), float("inf"), float("-inf")])
def test_numbers_json_does_not_have_are_refused_like_any_bad_quantity(quantity):
    with pytest.raises(OrderError, match="quantity must be a whole number"):
        order("A-1", quantity=quantity)


def test_messages_do_not_repeat_what_was_sent():
    with pytest.raises(OrderError) as problem:
        OrderRequest.from_order({"orderId": "secret order!", "items": [{"sku": "BOLT-10", "quantity": 1}]})
    assert "secret" not in str(problem.value)


def test_many_orders_at_once_never_oversell():
    async def scenario():
        inventory = InMemoryInventory({"BOLT-10": 20}, save=database_round_trip)
        results = await asyncio.gather(*(inventory.reserve(order(f"A-{n}")) for n in range(200)))
        return inventory, [r.status for r in results], [r.reservation_id for r in results if r.reservation_id]

    inventory, statuses, ids = asyncio.run(scenario())
    assert (statuses.count(RESERVED), statuses.count(OUT_OF_STOCK)) == (20, 180)
    assert len(set(ids)) == 20 and inventory.available("BOLT-10") == 0


def test_the_same_order_delivered_many_times_at_once_takes_the_stock_once():
    async def scenario():
        inventory = InMemoryInventory({"BOLT-10": 100}, save=database_round_trip)
        results = await asyncio.gather(*(inventory.reserve(order("A-1", quantity=4)) for _ in range(64)))
        return inventory, set(results)

    inventory, results = asyncio.run(scenario())
    assert len(results) == 1 and inventory.available("BOLT-10") == 96


def test_without_the_lock_two_orders_both_get_the_last_unit():
    """Why the lock is there: the check and the taking are on two sides of an await."""

    async def scenario():
        inventory = InMemoryInventory({"BOLT-10": 1}, save=database_round_trip)
        inventory._lock = contextlib.nullcontext()  # only in this test
        results = await asyncio.gather(inventory.reserve(order("A-1")), inventory.reserve(order("A-2")))
        return [r.status for r in results], inventory.available("BOLT-10")

    assert asyncio.run(scenario()) == ([RESERVED, RESERVED], -1)


@pytest.mark.parametrize("failure", [ConnectionError("database away"), asyncio.CancelledError()],
                         ids=["error", "cancelled"])
def test_a_save_that_does_not_finish_takes_nothing_and_the_order_can_come_again(failure):
    """A stopping worker cancels the jobs in progress (day 16), so this is not only about errors."""
    attempts = []

    async def fails_once():
        attempts.append(1)
        if len(attempts) == 1:
            raise failure

    async def scenario():
        inventory = InMemoryInventory({"BOLT-10": 5}, save=fails_once)
        with pytest.raises(type(failure)):
            await inventory.reserve(order("A-1", quantity=2))
        left_after_failure = inventory.available("BOLT-10")
        again = await inventory.reserve(order("A-1", quantity=2))
        return left_after_failure, again.status, again.reservation_id, inventory.available("BOLT-10")

    assert asyncio.run(scenario()) == (5, RESERVED, "res-1", 3)


def test_the_default_stock_and_blank_entries():
    assert parse_stock(DEFAULT_STOCK) == {"BOLT-10": 100, "NUT-20": 100, "WASHER-30": 50}
    assert parse_stock(" BOLT-10 = 3 ,, NUT-20=0,") == {"BOLT-10": 3, "NUT-20": 0}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("BOLT-10", "must look like SKU=quantity"),
        ("BOLT-10=many", "must be a whole number"),
        ("BOLT-10=1_000", "must be a whole number"),
        ("BOLT-10=-1", "must be from 0 to"),
        ("BOLT-10=1000001", "must be from 0 to"),
        ("two words=1", "a stock sku must be"),
        ("BOLT-10=1,BOLT-10=2", "appears twice"),
    ],
)
def test_a_bad_stock_list_is_refused(text, message):
    with pytest.raises(ValueError, match=message):
        parse_stock(text)
