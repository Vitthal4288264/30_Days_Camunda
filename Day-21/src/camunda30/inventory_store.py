"""The inventory of inventory.py, kept in a SQLite file, so that a decision survives a restart.

A job can be handed out again after a restart, a timeout or a lost completion. InMemoryInventory answers such a repeat
correctly only while its process lives. Here the decision for an order id is written in the same transaction that takes
the stock, and order_id is the primary key, so one order gets one decision whichever process asks, and however often.
The rules and messages are those of InMemoryInventory; a test runs both side by side.

SQLite is in the standard library and enough for worker processes on one machine sharing a local file. It is not meant
for a network drive; several machines need a database server (the plan's final project names PostgreSQL).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing

from .inventory import (
    CONFLICT_MESSAGE,
    OUT_OF_STOCK,
    RESERVED,
    ConflictingOrderError,
    OrderRequest,
    Reservation,
)

# How long a writer waits for another one. It has to stay well below the job timeout.
BUSY_TIMEOUT_SECONDS = 5.0

_TABLES = (
    "CREATE TABLE stock (sku TEXT PRIMARY KEY, quantity INTEGER NOT NULL CHECK (quantity >= 0))",
    "CREATE TABLE reservations (order_id TEXT PRIMARY KEY, quantities TEXT NOT NULL, status TEXT NOT NULL, "
    "reservation_id TEXT UNIQUE, reason TEXT)",
)


class SqliteInventory:
    """Same "reserve" and "available" as InMemoryInventory. Every call opens its own connection."""

    def __init__(self, path: str, stock: Mapping[str, int], *, busy_timeout_seconds: float = BUSY_TIMEOUT_SECONDS):
        """Creates the tables and takes "stock" as the starting stock, in a new database only: a restart must not
        refill the shelves. "seeded" says which of the two happened. Raises sqlite3.Error if the file cannot be used."""
        self._path = path
        self._busy_timeout = busy_timeout_seconds
        with closing(self._connect()) as db, db:  # "with db" commits, or rolls back on an error
            db.execute("BEGIN IMMEDIATE")  # two processes starting at once: one seeds, the other sees the tables
            self.seeded = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'stock'").fetchone() is None
            if self.seeded:
                for statement in _TABLES:
                    db.execute(statement)
                db.executemany("INSERT INTO stock (sku, quantity) VALUES (?, ?)", list(stock.items()))
            else:
                db.execute("SELECT order_id, quantities, status, reservation_id, reason FROM reservations LIMIT 0")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path, timeout=self._busy_timeout)

    async def reserve(self, order: OrderRequest) -> Reservation:
        """Raises ConflictingOrderError if this order id was decided before with other quantities, and sqlite3.Error if
        the database cannot be used. In a thread, because SQLite blocks. Cancelling the caller does not stop the
        thread: the transaction still ends one way or the other, and the next attempt reads what was decided."""
        return await asyncio.to_thread(self._reserve, order)

    def _reserve(self, order: OrderRequest) -> Reservation:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")  # take the write lock before reading, so that no one changes it in between
            known = db.execute(
                "SELECT quantities, status, reservation_id, reason FROM reservations WHERE order_id = ?",
                (order.order_id,),
            ).fetchone()
            if known is not None:
                quantities, status, reservation_id, reason = known
                if json.loads(quantities) != dict(order.quantities):
                    raise ConflictingOrderError(CONFLICT_MESSAGE)
                return Reservation(order.order_id, status, reservation_id, reason)

            stock = dict(db.execute("SELECT sku, quantity FROM stock"))
            problems = []
            for sku, quantity in order.quantities.items():
                if sku not in stock:
                    problems.append(f"unknown sku {sku}")
                elif stock[sku] < quantity:
                    problems.append(f"not enough stock for {sku}")

            if problems:
                result = Reservation(order.order_id, OUT_OF_STOCK, reason="; ".join(problems))
            else:
                db.executemany(
                    "UPDATE stock SET quantity = quantity - ? WHERE sku = ?",
                    [(quantity, sku) for sku, quantity in order.quantities.items()],
                )
                (reserved,) = db.execute("SELECT COUNT(*) FROM reservations WHERE status = ?", (RESERVED,)).fetchone()
                result = Reservation(order.order_id, RESERVED, reservation_id=f"res-{reserved + 1}")
            db.execute(
                "INSERT INTO reservations (order_id, quantities, status, reservation_id, reason) VALUES (?, ?, ?, ?, ?)",
                (order.order_id, json.dumps(dict(order.quantities)), result.status, result.reservation_id, result.reason),
            )
            return result

    def available(self, sku: str) -> int:
        with closing(self._connect()) as db:
            row = db.execute("SELECT quantity FROM stock WHERE sku = ?", (sku,)).fetchone()
        return row[0] if row else 0
