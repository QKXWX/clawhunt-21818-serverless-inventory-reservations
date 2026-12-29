"""Validation and normalization for one inventory-event body."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .rules import ACTION_RELEASE, ACTION_RESERVE


class ValidationError(ValueError):
    """Raised when a record or event body violates the public contract."""


@dataclass(frozen=True)
class ReserveCommand:
    event_id: str
    reservation_id: str
    sku: str
    quantity: int


@dataclass(frozen=True)
class ReleaseCommand:
    event_id: str
    reservation_id: str


Command = ReserveCommand | ReleaseCommand


def _required_text(document: dict[str, Any], field: str) -> str:
    value = document.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} must be a non-empty string")
    return value.strip()


def parse_body(body: Any) -> Command:
    if not isinstance(body, str):
        raise ValidationError("body must be a JSON string")
    try:
        document = json.loads(body)
    except (TypeError, ValueError) as exc:
        raise ValidationError("body must be valid JSON") from exc
    if not isinstance(document, dict):
        raise ValidationError("body must be a JSON object")

    event_id = _required_text(document, "event_id")
    reservation_id = _required_text(document, "reservation_id")
    action = document.get("action")

    if action == ACTION_RESERVE:
        sku = _required_text(document, "sku")
        quantity = document.get("quantity")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValidationError("quantity must be a positive integer")
        return ReserveCommand(
            event_id=event_id,
            reservation_id=reservation_id,
            sku=sku,
            quantity=quantity,
        )
    if action == ACTION_RELEASE:
        # A release only needs the event id and the reservation id; any sku or
        # quantity fields are extra fields and are ignored.
        return ReleaseCommand(event_id=event_id, reservation_id=reservation_id)
    raise ValidationError("action must be 'reserve' or 'release'")
