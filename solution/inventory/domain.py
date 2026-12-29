"""Batch orchestration for the inventory reservation handler.

Per-record failures never abort the batch.  All writes happen first; snapshots
are read only after every record has been processed, so the handler never does
a check-then-act on stock outside the store.
"""

from __future__ import annotations

from typing import Any

from .rules import (
    OUTCOME_DUPLICATE,
    OUTCOME_FAILED,
    OUTCOME_PROCESSED,
    classify_status,
)
from .store import InventoryStore
from .validation import ReleaseCommand, ReserveCommand, ValidationError, parse_body


def _message_id(record: Any) -> str | None:
    if isinstance(record, dict):
        value = record.get("messageId")
        if isinstance(value, str) and value.strip():
            return value
    return None


def _call_store(store: InventoryStore, command: ReserveCommand | ReleaseCommand) -> str:
    if isinstance(command, ReserveCommand):
        return store.reserve(
            command.event_id,
            command.reservation_id,
            command.sku,
            command.quantity,
        )
    return store.release(command.event_id, command.reservation_id)


def process_batch(records: list[Any], store: InventoryStore) -> dict:
    processed = 0
    duplicates = 0
    failed = 0
    failures: list[dict] = []
    failed_message_ids: set[str] = set()
    touched_reservations: list[str] = []
    touched_set: set[str] = set()

    for record in records:
        message_id = _message_id(record)

        def record_failure() -> None:
            nonlocal failed
            failed += 1
            if message_id is not None and message_id not in failed_message_ids:
                failed_message_ids.add(message_id)
                failures.append({"itemIdentifier": message_id})

        if not isinstance(record, dict) or message_id is None:
            record_failure()
            continue
        try:
            command = parse_body(record.get("body"))
        except ValidationError:
            record_failure()
            continue

        try:
            status = _call_store(store, command)
        except Exception:
            record_failure()
            continue

        outcome = classify_status(status)
        if outcome == OUTCOME_FAILED:
            record_failure()
            continue
        if outcome == OUTCOME_PROCESSED:
            processed += 1
        elif outcome == OUTCOME_DUPLICATE:
            duplicates += 1

        if command.reservation_id not in touched_set:
            touched_set.add(command.reservation_id)
            touched_reservations.append(command.reservation_id)

    # All store writes are finished; only now read the snapshots for the output.
    reservations: dict[str, dict] = {}
    skus: list[str] = []
    seen_skus: set[str] = set()
    for reservation_id in touched_reservations:
        snapshot = store.get_reservation(reservation_id)
        if snapshot is None:
            continue
        reservations[reservation_id] = snapshot
        sku = snapshot.get("sku")
        if isinstance(sku, str) and sku not in seen_skus:
            seen_skus.add(sku)
            skus.append(sku)

    stock: dict[str, int] = {}
    for sku in skus:
        quantity = store.get_stock(sku)
        if quantity is not None:
            stock[sku] = quantity

    return {
        "processed": processed,
        "duplicates": duplicates,
        "failed": failed,
        "reservations": reservations,
        "stock": stock,
        "batchItemFailures": failures,
    }
