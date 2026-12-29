"""Shared helpers for the independent inventory verifier.

The target implementation is selected by INVENTORY_TARGET_ROOT and loaded fresh
in its own unittest process.  Nothing here imports code from the reference
solution; the store, oracle and helpers below are independent implementations of
the public contract in task.md.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TARGET_ROOT = Path(os.environ.get("INVENTORY_TARGET_ROOT", str(ROOT / "solution"))).resolve()

if not (TARGET_ROOT / "inventory").is_dir():
    raise RuntimeError(f"inventory package not found under {TARGET_ROOT}")

for _name in list(sys.modules):
    if _name == "inventory" or _name.startswith("inventory."):
        del sys.modules[_name]
sys.path.insert(0, str(TARGET_ROOT))
import inventory  # noqa: E402

handler = inventory.handler

# The default catalogue documented in task.md.  Only the default-store test
# relies on these values.
DEFAULT_CATALOG: dict[str, int] = {
    "SKU-001": 10,
    "SKU-002": 5,
    "SKU-003": 2,
    "SKU-004": 10,
}


class VerifierStore:
    """Independent implementation of the documented store protocol.

    Every method is atomic (one lock) and records its call so tests can check
    that the handler delegates the stock decision to the store.
    """

    def __init__(self, initial_stock: dict[str, int] | None = None) -> None:
        self._stock: dict[str, int] = dict(initial_stock or {})
        self._reservations: dict[str, dict] = {}
        self._applied_events: set[str] = set()
        self._lock = threading.Lock()
        self.call_log: list[tuple[Any, ...]] = []

    def reserve(self, event_id: str, reservation_id: str, sku: str, quantity: int) -> str:
        with self._lock:
            self.call_log.append(("reserve", event_id, reservation_id, sku, quantity))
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
            self.call_log.append(("release", event_id, reservation_id))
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
            self.call_log.append(("get_stock", sku))
            return self._stock.get(sku)

    def get_reservation(self, reservation_id: str) -> dict | None:
        with self._lock:
            self.call_log.append(("get_reservation", reservation_id))
            reservation = self._reservations.get(reservation_id)
            return dict(reservation) if reservation is not None else None

    # -- helpers used only by the verifier ---------------------------------
    def stock_snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self._stock)

    def reservation_snapshot(self) -> dict[str, dict]:
        with self._lock:
            return {key: dict(value) for key, value in self._reservations.items()}

    def applied_event_ids(self) -> set[str]:
        with self._lock:
            return set(self._applied_events)


class BarrierStore(VerifierStore):
    """Store that holds every reserve call at a barrier to force overlap.

    The barrier has a timeout so a handler that never reaches the store (or
    reaches it with the wrong number of threads) cannot hang the test.
    """

    def __init__(self, initial_stock: dict[str, int], parties: int, timeout: float = 5.0) -> None:
        super().__init__(initial_stock)
        self._barrier = threading.Barrier(parties, timeout=timeout)
        self._arrivals = 0
        self._arrivals_lock = threading.Lock()

    def reserve(self, event_id: str, reservation_id: str, sku: str, quantity: int) -> str:
        with self._arrivals_lock:
            self._arrivals += 1
        self._barrier.wait()
        return super().reserve(event_id, reservation_id, sku, quantity)

    @property
    def arrivals(self) -> int:
        with self._arrivals_lock:
            return self._arrivals


class FailingStore(VerifierStore):
    """Store whose reserve/release raises for selected event ids."""

    def __init__(
        self,
        initial_stock: dict[str, int] | None = None,
        failing_event_ids: Iterable[str] = (),
    ) -> None:
        super().__init__(initial_stock)
        self._failing_event_ids = set(failing_event_ids)

    def reserve(self, event_id: str, reservation_id: str, sku: str, quantity: int) -> str:
        if event_id in self._failing_event_ids:
            raise RuntimeError("simulated temporary store outage")
        return super().reserve(event_id, reservation_id, sku, quantity)

    def release(self, event_id: str, reservation_id: str) -> str:
        if event_id in self._failing_event_ids:
            raise RuntimeError("simulated temporary store outage")
        return super().release(event_id, reservation_id)


class InventoryOracle:
    """Independent model of the documented inventory rules.

    It is intentionally written as a plain state machine so randomized batches
    can be checked without trusting any code from the target implementation.
    """

    def __init__(self, initial_stock: dict[str, int] | None = None) -> None:
        self.stock: dict[str, int] = dict(initial_stock or {})
        self.reservations: dict[str, dict] = {}
        self.applied_events: set[str] = set()

    def reserve(self, event_id: str, reservation_id: str, sku: str, quantity: int) -> str:
        if event_id in self.applied_events:
            return "duplicate"
        if reservation_id in self.reservations:
            return "conflict"
        if sku not in self.stock:
            return "unknown_sku"
        if self.stock[sku] < quantity:
            return "insufficient_stock"
        self.applied_events.add(event_id)
        self.stock[sku] -= quantity
        self.reservations[reservation_id] = {
            "sku": sku,
            "quantity": quantity,
            "status": "active",
        }
        return "reserved"

    def release(self, event_id: str, reservation_id: str) -> str:
        if event_id in self.applied_events:
            return "duplicate"
        reservation = self.reservations.get(reservation_id)
        if reservation is None:
            return "not_found"
        if reservation["status"] == "released":
            return "already_released"
        self.applied_events.add(event_id)
        reservation["status"] = "released"
        self.stock[reservation["sku"]] += reservation["quantity"]
        return "released"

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
        processed = duplicates = failed = 0
        failures: list[dict] = []
        failed_ids: set[str] = set()
        touched: list[str] = []
        touched_set: set[str] = set()

        for record in records:
            message_id = record.get("messageId") if isinstance(record, dict) else None
            has_message_id = isinstance(message_id, str) and bool(message_id.strip())

            def fail() -> None:
                nonlocal failed
                failed += 1
                if has_message_id and message_id not in failed_ids:
                    failed_ids.add(message_id)
                    failures.append({"itemIdentifier": message_id})

            if not isinstance(record, dict) or not has_message_id:
                fail()
                continue
            decoded = self._decode(record.get("body"))
            if decoded is None:
                fail()
                continue
            event_id, reservation_id, action, sku, quantity = decoded
            if action == "reserve":
                status = self.reserve(event_id, reservation_id, sku, quantity)
            else:
                status = self.release(event_id, reservation_id)
            if status == "duplicate":
                duplicates += 1
            elif status in ("reserved", "released"):
                processed += 1
            else:
                fail()
                continue
            if reservation_id not in touched_set:
                touched_set.add(reservation_id)
                touched.append(reservation_id)

        output_reservations: dict[str, dict] = {}
        output_stock: dict[str, int] = {}
        for reservation_id in touched:
            snapshot = self.reservations.get(reservation_id)
            if snapshot is None:
                continue
            output_reservations[reservation_id] = dict(snapshot)
            sku = snapshot["sku"]
            if sku in self.stock:
                output_stock[sku] = self.stock[sku]

        return {
            "processed": processed,
            "duplicates": duplicates,
            "failed": failed,
            "reservations": output_reservations,
            "stock": output_stock,
            "batchItemFailures": failures,
        }


def oracle(records: list[Any], initial_stock: dict[str, int] | None = None) -> dict:
    """Expected result for a single invocation against a fresh store."""
    return InventoryOracle(initial_stock).run(records)


def make_record(message_id: Any, body: Any) -> dict:
    record: dict[str, Any] = {}
    if message_id is not None:
        record["messageId"] = message_id
    record["body"] = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    return record


def reserve_body(
    event_id: str,
    reservation_id: str,
    sku: str,
    quantity: Any,
    **extra: Any,
) -> dict:
    body = {
        "event_id": event_id,
        "reservation_id": reservation_id,
        "sku": sku,
        "quantity": quantity,
        "action": "reserve",
    }
    body.update(extra)
    return body


def release_body(event_id: str, reservation_id: str, **extra: Any) -> dict:
    body = {"event_id": event_id, "reservation_id": reservation_id, "action": "release"}
    body.update(extra)
    return body
