"""A structurally different correct implementation used by the verifier.

Everything lives in one module: a small atomic store class, a decoder and a
class-based batch processor.  It deliberately shares no code with the reference
solution and must pass the same external-behaviour tests.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from threading import Lock
from typing import Any

_DEFAULT_CATALOG: dict[str, int] = {
    "SKU-001": 10,
    "SKU-002": 5,
    "SKU-003": 2,
    "SKU-004": 10,
}


class _AtomicStore:
    """Thread-safe store with the four methods required by task.md."""

    def __init__(self, initial_stock: dict[str, int] | None = None) -> None:
        source = _DEFAULT_CATALOG if initial_stock is None else initial_stock
        self._stock: dict[str, int] = dict(source)
        self._reservations: dict[str, dict] = {}
        self._events: set[str] = set()
        self._mutex = Lock()

    def reserve(self, event_id: str, reservation_id: str, sku: str, quantity: int) -> str:
        with self._mutex:
            if event_id in self._events:
                return "duplicate"
            if reservation_id in self._reservations:
                return "conflict"
            if sku not in self._stock:
                return "unknown_sku"
            if self._stock[sku] < quantity:
                return "insufficient_stock"
            self._events.add(event_id)
            self._stock[sku] -= quantity
            self._reservations[reservation_id] = {
                "sku": sku,
                "quantity": quantity,
                "status": "active",
            }
            return "reserved"

    def release(self, event_id: str, reservation_id: str) -> str:
        with self._mutex:
            if event_id in self._events:
                return "duplicate"
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                return "not_found"
            if reservation["status"] == "released":
                return "already_released"
            self._events.add(event_id)
            reservation["status"] = "released"
            self._stock[reservation["sku"]] += reservation["quantity"]
            return "released"

    def get_stock(self, sku: str) -> int | None:
        with self._mutex:
            return self._stock.get(sku)

    def get_reservation(self, reservation_id: str) -> dict | None:
        with self._mutex:
            reservation = self._reservations.get(reservation_id)
            return dict(reservation) if reservation is not None else None


_DEFAULT_STORE = _AtomicStore()


@dataclass
class _Tally:
    processed: int = 0
    duplicates: int = 0
    failed: int = 0
    failures: list[dict] = field(default_factory=list)
    failed_ids: set[str] = field(default_factory=set)
    reservation_order: list[str] = field(default_factory=list)
    reservation_seen: set[str] = field(default_factory=set)

    def fail(self, message_id: str | None) -> None:
        self.failed += 1
        if message_id is not None and message_id not in self.failed_ids:
            self.failed_ids.add(message_id)
            self.failures.append({"itemIdentifier": message_id})

    def touch(self, reservation_id: str) -> None:
        if reservation_id not in self.reservation_seen:
            self.reservation_seen.add(reservation_id)
            self.reservation_order.append(reservation_id)


class InventoryBatch:
    def __init__(self, store: Any) -> None:
        self.store = store

    @staticmethod
    def _message_id(record: Any) -> str | None:
        if isinstance(record, dict):
            raw = record.get("messageId")
            if isinstance(raw, str) and raw.strip():
                return raw
        return None

    @staticmethod
    def _decode(body: Any) -> tuple[str, str, str, str | None, int | None] | None:
        if not isinstance(body, str):
            return None
        try:
            payload = json.loads(body)
        except (TypeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        event_id = payload.get("event_id")
        reservation_id = payload.get("reservation_id")
        action = payload.get("action")
        if not isinstance(event_id, str) or not event_id.strip():
            return None
        if not isinstance(reservation_id, str) or not reservation_id.strip():
            return None
        if action == "reserve":
            sku = payload.get("sku")
            quantity = payload.get("quantity")
            if not isinstance(sku, str) or not sku.strip():
                return None
            if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
                return None
            return event_id.strip(), reservation_id.strip(), action, sku.strip(), quantity
        if action == "release":
            return event_id.strip(), reservation_id.strip(), action, None, None
        return None

    def run(self, records: list[Any]) -> dict:
        tally = _Tally()
        for record in records:
            message_id = self._message_id(record)
            if not isinstance(record, dict) or message_id is None:
                tally.fail(message_id)
                continue
            decoded = self._decode(record.get("body"))
            if decoded is None:
                tally.fail(message_id)
                continue
            event_id, reservation_id, action, sku, quantity = decoded
            try:
                if action == "reserve":
                    status = self.store.reserve(event_id, reservation_id, sku, quantity)
                else:
                    status = self.store.release(event_id, reservation_id)
            except Exception:
                tally.fail(message_id)
                continue
            if status == "reserved" or status == "released":
                tally.processed += 1
            elif status == "duplicate":
                tally.duplicates += 1
            else:
                tally.fail(message_id)
                continue
            tally.touch(reservation_id)

        # Every write is done; read the snapshots for the response.
        reservations: dict[str, dict] = {}
        stock: dict[str, int] = {}
        for reservation_id in tally.reservation_order:
            snapshot = self.store.get_reservation(reservation_id)
            if snapshot is None:
                continue
            reservations[reservation_id] = snapshot
            sku = snapshot.get("sku")
            if isinstance(sku, str) and sku not in stock:
                available = self.store.get_stock(sku)
                if available is not None:
                    stock[sku] = available

        return {
            "processed": tally.processed,
            "duplicates": tally.duplicates,
            "failed": tally.failed,
            "reservations": reservations,
            "stock": stock,
            "batchItemFailures": tally.failures,
        }


def handler(event: dict, context: object | None = None) -> dict:
    if not isinstance(event, dict):
        raise ValueError("event must be a dict")
    records = event.get("Records", [])
    if not isinstance(records, list):
        raise ValueError("Records must be a list")
    store = getattr(context, "store", None)
    if store is None:
        store = _DEFAULT_STORE
    return InventoryBatch(store).run(records)
