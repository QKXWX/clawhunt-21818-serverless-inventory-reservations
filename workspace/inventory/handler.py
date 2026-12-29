"""Legacy inventory reservation handler.

This implementation was written for a quick launch and mixes JSON parsing,
validation, stock bookkeeping and response building in one function.  It keeps
stock and reservations in module-level dictionaries, ignores ``context.store``,
does not deduplicate redelivered events, lets a single bad record abort the
whole batch, and has no explicit result for releasing an unknown or
already-released reservation.

Your job is to refactor/migrate it according to task.md without changing the
public input/output contract.
"""

from __future__ import annotations

import json

# Legacy handlers keep their own copy of the stock table instead of using
# inventory.store.  The values mirror DEFAULT_INITIAL_STOCK for local demos.
_LEGACY_STOCK: dict[str, int] = {
    "SKU-001": 10,
    "SKU-002": 5,
    "SKU-003": 2,
    "SKU-004": 10,
}
_LEGACY_RESERVATIONS: dict[str, dict] = {}


def handler(event: dict, context: object | None = None) -> dict:
    records = event.get("Records", [])
    processed = 0
    touched_reservations: list[str] = []
    touched_skus: list[str] = []

    for record in records:
        body = json.loads(record["body"])
        event_id = body["event_id"]  # parsed but never used for deduplication
        reservation_id = body["reservation_id"]
        action = body["action"]

        if action == "reserve":
            sku = body["sku"]
            quantity = body["quantity"]
            available = _LEGACY_STOCK.get(sku, 0)
            if available < quantity:
                raise ValueError(f"insufficient stock for {sku}")
            _LEGACY_STOCK[sku] = available - quantity
            _LEGACY_RESERVATIONS[reservation_id] = {
                "sku": sku,
                "quantity": quantity,
                "status": "active",
            }
            if reservation_id not in touched_reservations:
                touched_reservations.append(reservation_id)
            if sku not in touched_skus:
                touched_skus.append(sku)
            processed += 1
        elif action == "release":
            reservation = _LEGACY_RESERVATIONS[reservation_id]
            # No check for "already released": stock is restored once per release.
            _LEGACY_STOCK[reservation["sku"]] += reservation["quantity"]
            reservation["status"] = "released"
            if reservation_id not in touched_reservations:
                touched_reservations.append(reservation_id)
            if reservation["sku"] not in touched_skus:
                touched_skus.append(reservation["sku"])
            processed += 1
        else:
            raise ValueError(f"unsupported action: {action}")

    reservations: dict[str, dict] = {}
    for reservation_id in touched_reservations:
        if reservation_id in _LEGACY_RESERVATIONS:
            reservations[reservation_id] = dict(_LEGACY_RESERVATIONS[reservation_id])

    stock: dict[str, int] = {}
    for sku in touched_skus:
        if sku in _LEGACY_STOCK:
            stock[sku] = _LEGACY_STOCK[sku]

    return {
        "processed": processed,
        "duplicates": 0,
        "failed": 0,
        "reservations": reservations,
        "stock": stock,
        "batchItemFailures": [],
    }
