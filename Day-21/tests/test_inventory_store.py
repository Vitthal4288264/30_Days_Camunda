"""The inventory in a SQLite file (day 20): the same answers as the in-memory one, and decisions that stay."""

import asyncio
import os
import random
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from camunda30.inventory import (
    OUT_OF_STOCK,
    RESERVED,
    ConflictingOrderError,
    InMemoryInventory,
    OrderRequest,
)
from camunda30.inventory_store import SqliteInventory

SOURCES = str(Path(__file__).resolve().parents[1] / "src")
STOCK = {"BOLT-10": 10, "NUT-20": 5}


def order(order_id, **quantities) -> OrderRequest:
    wanted = quantities or {"BOLT-10": 1}
    return OrderRequest(order_id, dict(wanted))


@pytest.fixture
def database(tmp_path):
    return str(tmp_path / "stock.db")


def reserve(inventory, *orders):
    async def scenario():
        return [await inventory.reserve(o) for o in orders]

    return asyncio.run(scenario())


@pytest.mark.parametrize("seed", range(20))
def test_it_answers_like_the_in_memory_inventory_for_any_sequence_of_orders(database, seed):
    rng = random.Random(seed)
    skus = ["BOLT-10", "NUT-20", "UNKNOWN"]
    orders = []
    for _ in range(40):
        wanted = rng.sample(skus, rng.randint(1, 3))
        orders.append(OrderRequest(f"A-{rng.randint(1, 15)}", {sku: rng.randint(1, 4) for sku in wanted}))

    async def answers(inventory):
        found = []
        for o in orders:
            try:
                found.append(await inventory.reserve(o))
            except ConflictingOrderError as conflict:
                found.append(str(conflict))
        return found, [inventory.available(sku) for sku in skus]

    memory = asyncio.run(answers(InMemoryInventory(STOCK)))
    stored = asyncio.run(answers(SqliteInventory(database, STOCK)))
    assert stored == memory


def test_a_restart_keeps_the_stock_and_the_decisions_and_does_not_refill(database):
    first = SqliteInventory(database, STOCK)
    (reserved, refused) = reserve(first, order("A-1", **{"BOLT-10": 4}), order("A-2", **{"NUT-20": 6}))
    again = SqliteInventory(database, {"BOLT-10": 999})  # another seed: the database already has its stock
    assert (first.seeded, again.seeded) == (True, False)
    assert reserve(again, order("A-1", **{"BOLT-10": 4}), order("A-2", **{"NUT-20": 6})) == [reserved, refused]
    assert (reserved.status, refused.status) == (RESERVED, OUT_OF_STOCK)
    assert (again.available("BOLT-10"), again.available("NUT-20")) == (6, 5)
    (next_one,) = reserve(again, order("A-3"))
    assert (reserved.reservation_id, next_one.reservation_id) == ("res-1", "res-2")


def test_an_order_id_with_other_quantities_is_refused_and_changes_nothing(database):
    inventory = SqliteInventory(database, STOCK)
    reserve(inventory, order("A-1", **{"BOLT-10": 2}))
    with pytest.raises(ConflictingOrderError):
        reserve(inventory, order("A-1", **{"BOLT-10": 3}))
    assert inventory.available("BOLT-10") == 8


def test_one_order_asked_for_many_times_at_once_takes_the_stock_once(database):
    inventory = SqliteInventory(database, STOCK)

    async def scenario():
        return await asyncio.gather(*(inventory.reserve(order("A-1", **{"BOLT-10": 3})) for _ in range(30)))

    assert len(set(asyncio.run(scenario()))) == 1
    assert inventory.available("BOLT-10") == 7


def test_two_instances_on_one_file_never_oversell(database):
    first, second = SqliteInventory(database, {"BOLT-10": 20}), SqliteInventory(database, {"BOLT-10": 20})

    async def scenario():
        return await asyncio.gather(*((first, second)[n % 2].reserve(order(f"A-{n}")) for n in range(50)))

    results = asyncio.run(scenario())
    reserved = [r for r in results if r.status == RESERVED]
    assert len(reserved) == 20 and len({r.reservation_id for r in reserved}) == 20
    assert first.available("BOLT-10") == 0


def test_two_processes_on_one_file_never_oversell_and_agree_on_shared_orders(database):
    script = (
        "import asyncio, sys\n"
        "from camunda30.inventory import OrderRequest\n"
        "from camunda30.inventory_store import SqliteInventory\n"
        "inventory = SqliteInventory(sys.argv[1], {'BOLT-10': 40})\n"
        "async def main():\n"
        "    for n in range(30):\n"
        "        for name in (f'{sys.argv[2]}-{n}', f'shared-{n}'):\n"
        "            r = await inventory.reserve(OrderRequest(name, {'BOLT-10': 1}))\n"
        "            print(name, r.status, r.reservation_id)\n"
        "asyncio.run(main())\n"
    )
    env = {**os.environ, "PYTHONPATH": SOURCES}
    processes = [
        subprocess.Popen([sys.executable, "-c", script, database, name], env=env, stdout=subprocess.PIPE, text=True)
        for name in ("left", "right")
    ]
    answers = {}
    for process in processes:
        out, _ = process.communicate(timeout=60)
        assert process.returncode == 0
        for line in out.splitlines():
            name, status, reservation_id = line.split()
            assert answers.setdefault(name, (status, reservation_id)) == (status, reservation_id)
    reserved = [reservation_id for status, reservation_id in answers.values() if status == RESERVED]
    assert len(answers) == 90 and len(reserved) == 40 == len(set(reserved))
    assert SqliteInventory(database, {}).available("BOLT-10") == 0


def test_a_failure_in_the_middle_of_a_reservation_leaves_no_trace(database):
    inventory = SqliteInventory(database, STOCK)
    with sqlite3.connect(database) as db:
        db.execute("CREATE TRIGGER boom BEFORE INSERT ON reservations BEGIN SELECT RAISE(ABORT, 'boom'); END")
    db.close()
    with pytest.raises(sqlite3.IntegrityError):
        reserve(inventory, order("A-1", **{"BOLT-10": 4}))
    assert inventory.available("BOLT-10") == 10  # the stock was taken and the decision not written: rolled back


def test_a_database_locked_for_too_long_is_an_error(database):
    inventory = SqliteInventory(database, STOCK, busy_timeout_seconds=0.1)
    holder = sqlite3.connect(database, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError):
            reserve(inventory, order("A-1"))
    finally:
        holder.close()
    assert inventory.available("BOLT-10") == 10


def test_a_cancelled_reservation_still_ends_and_the_repeat_reads_what_was_decided(database):
    inventory = SqliteInventory(database, STOCK)
    holder = sqlite3.connect(database, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")  # makes the reservation wait inside its thread

    async def scenario():
        running = asyncio.create_task(inventory.reserve(order("A-1", **{"BOLT-10": 4})))
        await asyncio.sleep(0.2)
        running.cancel()
        holder.execute("ROLLBACK")
        with pytest.raises(asyncio.CancelledError):
            await running

    try:
        asyncio.run(scenario())  # asyncio.run waits for the thread before it returns
    finally:
        holder.close()
    assert inventory.available("BOLT-10") == 6
    (repeat,) = reserve(inventory, order("A-1", **{"BOLT-10": 4}))
    assert repeat.reservation_id == "res-1" and inventory.available("BOLT-10") == 6


@pytest.mark.parametrize("content", [b"this is not a database, only some text that is long enough\n" * 4])
def test_a_file_that_is_not_a_database_is_refused_at_the_start(database, content):
    Path(database).write_bytes(content)
    with pytest.raises(sqlite3.DatabaseError):
        SqliteInventory(database, STOCK)
    assert Path(database).read_bytes() == content


def test_a_database_of_something_else_is_refused_at_the_start(database):
    db = sqlite3.connect(database)
    db.execute("CREATE TABLE stock (name TEXT)")
    db.commit()
    db.close()
    with pytest.raises(sqlite3.OperationalError):
        SqliteInventory(database, STOCK)


def test_a_folder_that_does_not_exist_is_refused_at_the_start(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        SqliteInventory(str(tmp_path / "missing" / "stock.db"), STOCK)
