"""The inventory step of the order process. The Python twin of the Java "order" package from day 13.

No Camunda types here. For the "order" variable and for what gets reserved, the answers are meant to be the Java ones,
message for message, so that either worker can serve the same process; tests/java_inventory_cases.json holds what the
real Java classes answered, and a test compares these with it.

The stock lives in the memory of this process, as in Java. It is shared by every job the worker handles, so it has to
be safe for many of them at once. In asyncio that means: code between two "await"s runs without interruption, but
across an "await" other jobs run and can change what was just checked. Here the check, the "save" and the taking of
the stock are kept together by an asyncio.Lock. A real database would do this with a transaction and a unique key on
the order id; a lock in one process does nothing for a second worker process.

Error messages name the field and never repeat its value.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

# Sanity limits of this project, the same as in Java.
MAX_LINES = 50
MAX_QUANTITY = 1000
MAX_STOCK = 1_000_000
DEFAULT_STOCK = "BOLT-10=100,NUT-20=100,WASHER-30=50"

RESERVED = "RESERVED"
OUT_OF_STOCK = "OUT_OF_STOCK"

QUANTITY_MESSAGE = f"quantity must be a whole number from 1 to {MAX_QUANTITY}"
CONFLICT_MESSAGE = "the order id was reserved before with different quantities"

_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_WHOLE_NUMBER = re.compile(r"[+-]?[0-9]+")


class OrderError(ValueError):
    """The "order" variable cannot be read. Trying again would read the same thing."""


class ConflictingOrderError(ValueError):
    """An order id came back with other quantities than the first time."""


@dataclass(frozen=True)
class OrderRequest:
    """An order id and the units wanted per sku, in the order the lines came in. Always well formed."""

    order_id: str
    quantities: Mapping[str, int]

    @classmethod
    def from_order(cls, order: Mapping[str, object]) -> OrderRequest:
        """Read "orderId" and "items" ([{"sku": ..., "quantity": ...}]). Other fields are ignored.

        The order of the checks is the Java one, so both workers report the same problem for the same input.
        """
        items = order.get("items")
        if not isinstance(items, list):
            raise OrderError("items must be a list")
        lines: list[tuple[str, int]] = []
        for item in items:
            if not isinstance(item, Mapping):
                raise OrderError("each item must be an object")
            quantity = _whole_number(item.get("quantity"))
            sku = _require_id("sku", item.get("sku"))
            if quantity < 1:
                raise OrderError(QUANTITY_MESSAGE)
            lines.append((sku, quantity))
        order_id = _require_id("orderId", order.get("orderId"))
        if not lines:
            raise OrderError("items must hold at least one line")
        if len(lines) > MAX_LINES:
            raise OrderError(f"items must hold at most {MAX_LINES} lines")
        quantities = dict(lines)
        if len(quantities) != len(lines):
            raise OrderError("a sku may appear only once in items")
        return cls(order_id, quantities)


def _require_id(field: str, value: object) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise OrderError(f"{field} must be 1 to 64 letters, digits, dots, underscores or hyphens")
    return value


def _whole_number(value: object) -> int:
    """A JSON number without a fraction (2 or 2.0), at most MAX_QUANTITY either side of zero."""
    # bool is a subclass of int in Python. In Java true is not a number, so it is refused here too.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OrderError(QUANTITY_MESSAGE)
    # The range is checked first: it is false for NaN and infinity, which int() cannot take.
    if not -MAX_QUANTITY <= value <= MAX_QUANTITY or value != int(value):
        raise OrderError(QUANTITY_MESSAGE)
    return int(value)


@dataclass(frozen=True)
class Reservation:
    """Both outcomes are results the process routes on. Out of stock is not an error."""

    order_id: str
    status: str
    reservation_id: str | None = None
    reason: str | None = None


async def _no_database() -> None:
    """Nothing to wait for: the stock is a dict."""


class InMemoryInventory:
    """All lines or none, one decision per order id, safe for many coroutines on one event loop (not for threads)."""

    def __init__(self, stock: Mapping[str, int], *, save: Callable[[], Awaitable[None]] = _no_database):
        """save stands for the database round trip of a real store. It is awaited between checking the stock and
        taking it, which is where a real store would wait, so tests can put a delay or a failure there."""
        for sku, quantity in stock.items():
            _require_stock(sku, quantity)
        self._stock = dict(stock)
        self._decisions: dict[str, tuple[Mapping[str, int], Reservation]] = {}
        self._last_number = 0
        self._save = save
        self._lock = asyncio.Lock()

    async def reserve(self, order: OrderRequest) -> Reservation:
        """Raises ConflictingOrderError if this order id was reserved before with different quantities."""
        async with self._lock:
            known = self._decisions.get(order.order_id)
            if known is not None:
                quantities, reservation = known
                if quantities != order.quantities:
                    raise ConflictingOrderError(CONFLICT_MESSAGE)
                return reservation

            problems = []
            for sku, quantity in order.quantities.items():
                if sku not in self._stock:
                    problems.append(f"unknown sku {sku}")
                elif self._stock[sku] < quantity:
                    problems.append(f"not enough stock for {sku}")

            # If this raises or is cancelled, nothing has changed yet and the job can simply run again.
            await self._save()

            if problems:
                reservation = Reservation(order.order_id, OUT_OF_STOCK, reason="; ".join(problems))
            else:
                for sku, quantity in order.quantities.items():
                    self._stock[sku] -= quantity
                self._last_number += 1
                reservation = Reservation(order.order_id, RESERVED, reservation_id=f"res-{self._last_number}")
            self._decisions[order.order_id] = (dict(order.quantities), reservation)
            return reservation

    def available(self, sku: str) -> int:
        return self._stock.get(sku, 0)


def parse_stock(text: str) -> dict[str, int]:
    """Read "BOLT-10=100,NUT-20=100". Blank entries are skipped."""
    stock: dict[str, int] = {}
    for entry in text.split(","):
        if not entry.strip():
            continue
        sku, equals, quantity = entry.partition("=")
        sku, quantity = sku.strip(), quantity.strip()
        if not equals:
            raise ValueError("a stock entry must look like SKU=quantity")
        if not _WHOLE_NUMBER.fullmatch(quantity):
            raise ValueError("a stock quantity must be a whole number")
        _require_stock(sku, int(quantity))
        if sku in stock:
            raise ValueError("a sku appears twice in the stock list")
        stock[sku] = int(quantity)
    return stock


def _require_stock(sku: str, quantity: int) -> None:
    if not _ID.fullmatch(sku):
        raise ValueError("a stock sku must be 1 to 64 letters, digits, dots, underscores or hyphens")
    if not 0 <= quantity <= MAX_STOCK:
        raise ValueError(f"a stock quantity must be from 0 to {MAX_STOCK}")
