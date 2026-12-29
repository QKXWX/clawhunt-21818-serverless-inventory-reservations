"""Basic regression tests for the initial inventory workspace.

These tests only exercise behaviour the legacy handler already provides.  They
must keep passing after the refactor/migration.  Advanced behaviour (idempotency,
partial failures, concurrency, store injection) is checked by the independent
verifier in the repository root.

Each test uses a distinct SKU from the default catalogue so that the module-wide
default store does not make the tests order-dependent.
"""

from __future__ import annotations

import json
import unittest

from inventory import handler


def record(message_id: str, **body: object) -> dict:
    return {"messageId": message_id, "body": json.dumps(body)}


def reserve_body(event_id: str, reservation_id: str, sku: str, quantity: int) -> dict:
    return {
        "event_id": event_id,
        "reservation_id": reservation_id,
        "sku": sku,
        "quantity": quantity,
        "action": "reserve",
    }


def release_body(event_id: str, reservation_id: str) -> dict:
    return {"event_id": event_id, "reservation_id": reservation_id, "action": "release"}


class BasicHandlerTests(unittest.TestCase):
    def test_empty_batch_returns_zeroes(self) -> None:
        result = handler({"Records": []})
        self.assertEqual(
            result,
            {
                "processed": 0,
                "duplicates": 0,
                "failed": 0,
                "reservations": {},
                "stock": {},
                "batchItemFailures": [],
            },
        )

    def test_single_reserve(self) -> None:
        event = {
            "Records": [
                record("msg-basic-1", **reserve_body("evt-basic-1", "res-basic-1", "SKU-001", 2))
            ]
        }
        result = handler(event)
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["duplicates"], 0)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(
            result["reservations"],
            {"res-basic-1": {"sku": "SKU-001", "quantity": 2, "status": "active"}},
        )
        self.assertEqual(result["stock"], {"SKU-001": 8})
        self.assertEqual(result["batchItemFailures"], [])

    def test_reserve_then_release(self) -> None:
        event = {
            "Records": [
                record("msg-basic-2", **reserve_body("evt-basic-2", "res-basic-2", "SKU-002", 3)),
                record("msg-basic-3", **release_body("evt-basic-3", "res-basic-2")),
            ]
        }
        result = handler(event)
        self.assertEqual(result["processed"], 2)
        self.assertEqual(
            result["reservations"],
            {"res-basic-2": {"sku": "SKU-002", "quantity": 3, "status": "released"}},
        )
        self.assertEqual(result["stock"], {"SKU-002": 5})
        self.assertEqual(result["batchItemFailures"], [])

    def test_multi_sku_isolation(self) -> None:
        event = {
            "Records": [
                record("msg-basic-4", **reserve_body("evt-basic-4", "res-basic-3", "SKU-003", 1)),
                record("msg-basic-5", **reserve_body("evt-basic-5", "res-basic-4", "SKU-004", 2)),
            ]
        }
        result = handler(event)
        self.assertEqual(result["processed"], 2)
        self.assertEqual(
            result["reservations"],
            {
                "res-basic-3": {"sku": "SKU-003", "quantity": 1, "status": "active"},
                "res-basic-4": {"sku": "SKU-004", "quantity": 2, "status": "active"},
            },
        )
        self.assertEqual(result["stock"], {"SKU-003": 1, "SKU-004": 8})
        self.assertEqual(result["batchItemFailures"], [])


if __name__ == "__main__":
    unittest.main()
