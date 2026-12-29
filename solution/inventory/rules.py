"""Inventory domain rules: action names, store statuses and outcome mapping."""

from __future__ import annotations

ACTION_RESERVE = "reserve"
ACTION_RELEASE = "release"

# Successful store statuses.
STATUS_RESERVED = "reserved"
STATUS_RELEASED = "released"
STATUS_DUPLICATE = "duplicate"

# Business-rule failure statuses (the store must not consume event_id for these).
STATUS_CONFLICT = "conflict"
STATUS_UNKNOWN_SKU = "unknown_sku"
STATUS_INSUFFICIENT_STOCK = "insufficient_stock"
STATUS_NOT_FOUND = "not_found"
STATUS_ALREADY_RELEASED = "already_released"

OUTCOME_PROCESSED = "processed"
OUTCOME_DUPLICATE = "duplicate"
OUTCOME_FAILED = "failed"


def classify_status(status: object) -> str:
    """Map a value returned by store.reserve/release onto a batch outcome.

    Anything that is not one of the documented success/duplicate statuses is
    treated as a failure so a misbehaving store cannot corrupt the counters.
    """
    if status == STATUS_RESERVED or status == STATUS_RELEASED:
        return OUTCOME_PROCESSED
    if status == STATUS_DUPLICATE:
        return OUTCOME_DUPLICATE
    return OUTCOME_FAILED
