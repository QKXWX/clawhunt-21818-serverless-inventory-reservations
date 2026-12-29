"""Thread-safe in-memory inventory store implementing the task.md protocol.

The legacy handler in this workspace does not use this module yet.  It is
provided so the refactored handler can depend on the store protocol through
``context.store`` and so local runs have a deterministic default implementation.
"""

from __future__ import annotations

from collections.abc import Mapping
from threading import Lock
from typing import Protocol

DEFAULT_INITIAL_STOCK: dict[str, int] = {
    "SKU-001": 10,
    "SKU-002": 5,
    "SKU-003": 2,
    "SKU-004": 10,
}


class InventoryStore(Protocol):
    """The storage protocol documented in task.md."""

    def reserve(self, event_id: str, reservation_id: str, sku: str, quantity: int) -> str: ...

    def release(self, event_id: str, reservation_id: str) -> str: ...

    def get_stock(self, sku: str) -> int | None: ...

    def get_reservation(self, reservation_id: str) -> dict | None: ...


class MemoryStore:
    """Atomic, idempotent in-memory store for local runs and tests."""

    def __init__(self, initial_stock: Mapping[str, int] | None = None) -> None:
        source = DEFAULT_INITIAL_STOCK if initial_stock is None else initial_stock
        self._stock: dict[str, int] = dict(source)
        self._reservations: dict[str, dict] = {}
        self._applied_events: set[str] = set()
        self._lock = Lock()

    def reserve(self, event_id: str, reservation_id: str, sku: str, quantity: int) -> str:
        with self._lock:
            if event_id in self._applied_events:
                return "duplicate"
            if reservation_id in self._reservations:
                return "conflict"
            if sku not in self._stock:
                return "unknown_sku"
            if self._stock[sku] < quantity:
                return "insufficient_stock"
            self._applied_events.add(event_id)
            self._stock[sku] -= quantity
            self._reservations[reservation_id] = {
                "sku": sku,
                "quantity": quantity,
                "status": "active",
            }
            return "reserved"

    def release(self, event_id: str, reservation_id: str) -> str:
        with self._lock:
            if event_id in self._applied_events:
                return "duplicate"
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                return "not_found"
            if reservation["status"] == "released":
                return "already_released"
            self._applied_events.add(event_id)
            reservation["status"] = "released"
            self._stock[reservation["sku"]] += reservation["quantity"]
            return "released"

    def get_stock(self, sku: str) -> int | None:
        with self._lock:
            return self._stock.get(sku)

    def get_reservation(self, reservation_id: str) -> dict | None:
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            return dict(reservation) if reservation is not None else None


_DEFAULT_STORE = MemoryStore()


def get_default_store() -> MemoryStore:
    return _DEFAULT_STORE
