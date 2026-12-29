"""Independent behaviour tests for the inventory refactoring task."""

from __future__ import annotations

import random
import threading
import unittest
from types import SimpleNamespace
from typing import Any

from support import (
    BarrierStore,
    DEFAULT_CATALOG,
    FailingStore,
    InventoryOracle,
    VerifierStore,
    handler,
    make_record,
    oracle,
    release_body,
    reserve_body,
)


def context_for(store: VerifierStore) -> SimpleNamespace:
    return SimpleNamespace(store=store)


def run_threads(store: VerifierStore, batches: list[list[dict]]) -> list[Any]:
    """Run one handler invocation per batch concurrently and collect the results.

    Exceptions are returned instead of raised so the test can report them; the
    join timeout and the store barrier timeout guarantee the test cannot wait
    forever.
    """
    results: list[Any] = [None] * len(batches)

    def worker(index: int, batch: list[dict]) -> None:
        try:
            results[index] = handler({"Records": batch}, context_for(store))
        except BaseException as exc:  # surfaced by an assertion in the test
            results[index] = exc

    threads: list[threading.Thread] = []
    for index, batch in enumerate(batches):
        thread = threading.Thread(
            target=worker,
            args=(index, batch),
            name=f"inventory-worker-{index}",
            daemon=True,
        )
        threads.append(thread)
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    alive = [thread.name for thread in threads if thread.is_alive()]
    if alive:
        raise AssertionError(f"handler threads did not finish: {alive}")
    return results


def build_random_records(rng: random.Random, count: int = 120) -> list[Any]:
    """Build a deterministic mixed batch for the oracle comparison test."""
    skus = ["SKU-R1", "SKU-R2", "SKU-R3"]
    records: list[Any] = []
    event_ids: list[str] = []
    reservation_ids: list[str] = []

    for index in range(count):
        message_id: Any = f"msg-rand-{index:03d}"
        if index > 0 and rng.random() < 0.06:
            message_id = f"msg-rand-{rng.randrange(index):03d}"
        roll = rng.random()

        if roll < 0.10:
            records.append(
                make_record(message_id, rng.choice(["{not json", "", "not-json", "{'single': 1}"]))
            )
            continue
        if roll < 0.16:
            records.append(make_record(message_id, rng.choice(["[]", "123", "\"text\"", "null", "true"])))
            continue
        if roll < 0.22:
            records.append(
                make_record(
                    message_id,
                    {
                        "event_id": f"evt-bad-{index}",
                        "reservation_id": f"res-bad-{index}",
                        "action": "reserve",
                        "sku": rng.choice(skus),
                    },
                )
            )
            continue
        if roll < 0.28:
            body = reserve_body(f"evt-bad-{index}", f"res-bad-{index}", rng.choice(skus), 1)
            body["quantity"] = rng.choice([0, -1, 1.5, True, False, "2", None])
            records.append(make_record(message_id, body))
            continue
        if roll < 0.34:
            body = reserve_body(
                f"evt-bad-{index}", f"res-bad-{index}", rng.choice(skus), rng.randint(1, 3)
            )
            body["action"] = rng.choice(["RESERVE", "cancel", "", None, 1])
            records.append(make_record(message_id, body))
            continue
        if roll < 0.39:
            records.append(
                make_record(message_id, rng.choice([{"event_id": f"evt-{index}"}, None, 7, ["x"]]))
            )
            continue
        if roll < 0.44:
            records.append(
                make_record(
                    rng.choice([None, "", "   ", 42]),
                    reserve_body(
                        f"evt-bad-msg-{index}", f"res-bad-msg-{index}", rng.choice(skus), 1
                    ),
                )
            )
            continue
        if roll < 0.48:
            records.append(rng.choice(["not-a-record", 17, None]))
            continue

        event_id = f"evt-rand-{index:03d}"
        reservation_id = f"res-rand-{index:03d}"
        if event_ids and rng.random() < 0.22:
            event_id = rng.choice(event_ids)
        if rng.random() < 0.12:
            event_id = f" {event_id} "

        if rng.random() < 0.45:
            if reservation_ids and rng.random() < 0.8:
                reservation_id = rng.choice(reservation_ids)
            else:
                reservation_id = f"res-missing-{index:03d}"
            if rng.random() < 0.12:
                reservation_id = f" {reservation_id} "
            extra: dict[str, Any] = {}
            if rng.random() < 0.25:
                extra = {"sku": "SKU-IGNORED", "quantity": 999}
            records.append(make_record(message_id, release_body(event_id, reservation_id, **extra)))
        else:
            if reservation_ids and rng.random() < 0.18:
                reservation_id = rng.choice(reservation_ids)
            if rng.random() < 0.12:
                reservation_id = f" {reservation_id} "
            sku = rng.choice(skus)
            if rng.random() < 0.10:
                sku = "SKU-MISSING"
            if rng.random() < 0.10:
                sku = f" {sku} "
            quantity = rng.randint(1, 4)
            records.append(
                make_record(message_id, reserve_body(event_id, reservation_id, sku, quantity))
            )
        event_ids.append(event_id.strip())
        reservation_ids.append(reservation_id.strip())

    return records


class VerifierTests(unittest.TestCase):
    def test_empty_and_missing_records_return_zeroes(self) -> None:
        store = VerifierStore({"SKU-A": 5})
        expected = {
            "processed": 0,
            "duplicates": 0,
            "failed": 0,
            "reservations": {},
            "stock": {},
            "batchItemFailures": [],
        }
        self.assertEqual(handler({"Records": []}, context_for(store)), expected)
        self.assertEqual(handler({}, context_for(store)), expected)

    def test_basic_reserve_release_and_snapshots(self) -> None:
        initial = {"SKU-A": 10, "SKU-B": 4}
        store = VerifierStore(initial)
        records = [
            make_record("msg-1", reserve_body("evt-1", "res-1", "SKU-A", 3)),
            make_record("msg-2", release_body("evt-2", "res-1")),
            make_record("msg-3", reserve_body("evt-3", "res-2", "SKU-B", 2)),
            make_record("msg-4", reserve_body("evt-4", "res-3", "SKU-A", 1)),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(
            result,
            {
                "processed": 4,
                "duplicates": 0,
                "failed": 0,
                "reservations": {
                    "res-1": {"sku": "SKU-A", "quantity": 3, "status": "released"},
                    "res-2": {"sku": "SKU-B", "quantity": 2, "status": "active"},
                    "res-3": {"sku": "SKU-A", "quantity": 1, "status": "active"},
                },
                "stock": {"SKU-A": 9, "SKU-B": 2},
                "batchItemFailures": [],
            },
        )
        self.assertEqual(result, oracle(records, initial))
        self.assertEqual(store.get_stock("SKU-A"), 9)
        self.assertEqual(store.get_stock("SKU-B"), 2)
        self.assertIsNone(store.get_stock("SKU-UNKNOWN"))
        self.assertEqual(
            store.get_reservation("res-1"),
            {"sku": "SKU-A", "quantity": 3, "status": "released"},
        )

    def test_multi_sku_isolation_and_only_touched_stock_is_returned(self) -> None:
        store = VerifierStore({"SKU-A": 5, "SKU-B": 1, "SKU-C": 4, "SKU-IDLE": 9})
        records = [
            make_record("msg-a", reserve_body("evt-a", "res-a", "SKU-A", 2)),
            make_record("msg-b", reserve_body("evt-b", "res-b", "SKU-B", 2)),
            make_record("msg-c", reserve_body("evt-c", "res-c", "SKU-C", 4)),
            make_record("msg-a2", reserve_body("evt-a2", "res-a2", "SKU-A", 3)),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(result["processed"], 3)
        self.assertEqual(result["duplicates"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["batchItemFailures"], [{"itemIdentifier": "msg-b"}])
        self.assertEqual(
            result["reservations"],
            {
                "res-a": {"sku": "SKU-A", "quantity": 2, "status": "active"},
                "res-c": {"sku": "SKU-C", "quantity": 4, "status": "active"},
                "res-a2": {"sku": "SKU-A", "quantity": 3, "status": "active"},
            },
        )
        self.assertEqual(result["stock"], {"SKU-A": 0, "SKU-C": 0})
        self.assertEqual(
            store.stock_snapshot(),
            {"SKU-A": 0, "SKU-B": 1, "SKU-C": 0, "SKU-IDLE": 9},
        )
        self.assertIsNone(store.get_reservation("res-b"))

    def test_duplicate_event_id_in_same_batch_is_idempotent(self) -> None:
        store = VerifierStore({"SKU-A": 5, "SKU-B": 5})
        records = [
            make_record("msg-1", reserve_body("evt-dup", "res-first", "SKU-A", 2)),
            make_record("msg-2", reserve_body("evt-dup", "res-second", "SKU-B", 3)),
            make_record("msg-3", reserve_body("evt-other", "res-third", "SKU-A", 1)),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(result["processed"], 2)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(
            result["reservations"],
            {
                "res-first": {"sku": "SKU-A", "quantity": 2, "status": "active"},
                "res-third": {"sku": "SKU-A", "quantity": 1, "status": "active"},
            },
        )
        self.assertEqual(result["stock"], {"SKU-A": 2})
        self.assertEqual(result["batchItemFailures"], [])
        self.assertEqual(store.stock_snapshot(), {"SKU-A": 2, "SKU-B": 5})
        self.assertIsNone(store.get_reservation("res-second"))

    def test_event_id_is_global_across_actions(self) -> None:
        store = VerifierStore({"SKU-A": 3})
        records = [
            make_record("msg-1", reserve_body("evt-shared", "res-1", "SKU-A", 2)),
            make_record("msg-2", release_body("evt-shared", "res-1")),
            make_record("msg-3", release_body("evt-release", "res-1")),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(result["processed"], 2)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(
            result["reservations"],
            {"res-1": {"sku": "SKU-A", "quantity": 2, "status": "released"}},
        )
        self.assertEqual(result["stock"], {"SKU-A": 3})
        self.assertEqual(result["batchItemFailures"], [])

    def test_idempotency_across_invocations_and_new_store_isolation(self) -> None:
        initial = {"SKU-A": 5}
        store = VerifierStore(initial)
        batch = [make_record("msg-1", reserve_body("evt-1", "res-1", "SKU-A", 2))]

        first = handler({"Records": batch}, context_for(store))
        self.assertEqual(first["processed"], 1)
        self.assertEqual(first["stock"], {"SKU-A": 3})

        retry = handler({"Records": batch}, context_for(store))
        self.assertEqual(
            retry,
            {
                "processed": 0,
                "duplicates": 1,
                "failed": 0,
                "reservations": {
                    "res-1": {"sku": "SKU-A", "quantity": 2, "status": "active"}
                },
                "stock": {"SKU-A": 3},
                "batchItemFailures": [],
            },
        )

        other = VerifierStore(initial)
        isolated = handler({"Records": batch}, context_for(other))
        self.assertEqual(isolated["processed"], 1)
        self.assertEqual(isolated["duplicates"], 0)
        self.assertEqual(isolated["stock"], {"SKU-A": 3})
        self.assertEqual(other.get_stock("SKU-A"), 3)
        self.assertEqual(store.get_stock("SKU-A"), 3)

    def test_failed_attempts_do_not_consume_event_id(self) -> None:
        initial = {"SKU-A": 1, "SKU-B": 2}
        store = VerifierStore(initial)
        records = [
            # insufficient stock, then the same event id succeeds with a smaller quantity
            make_record("msg-big", reserve_body("evt-retry-1", "res-big", "SKU-A", 2)),
            make_record("msg-small", reserve_body("evt-retry-1", "res-small", "SKU-A", 1)),
            # unknown sku failure, then the same event id succeeds on a known sku
            make_record("msg-unknown", reserve_body("evt-retry-2", "res-unknown", "SKU-UNKNOWN", 1)),
            make_record("msg-known", reserve_body("evt-retry-2", "res-known", "SKU-B", 1)),
            # conflict on an existing reservation, then the same event id succeeds elsewhere
            make_record("msg-conflict", reserve_body("evt-retry-3", "res-small", "SKU-B", 1)),
            make_record(
                "msg-conflict-ok",
                reserve_body("evt-retry-3", "res-conflict-ok", "SKU-B", 1),
            ),
            # successful release, failed already_released, then reuse of the failed event id
            make_record("msg-release", release_body("evt-retry-4", "res-known")),
            make_record("msg-already", release_body("evt-retry-5", "res-known")),
            make_record("msg-reuse", reserve_body("evt-retry-5", "res-reuse", "SKU-B", 1)),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(
            result,
            {
                "processed": 5,
                "duplicates": 0,
                "failed": 4,
                "reservations": {
                    "res-small": {"sku": "SKU-A", "quantity": 1, "status": "active"},
                    "res-known": {"sku": "SKU-B", "quantity": 1, "status": "released"},
                    "res-conflict-ok": {"sku": "SKU-B", "quantity": 1, "status": "active"},
                    "res-reuse": {"sku": "SKU-B", "quantity": 1, "status": "active"},
                },
                "stock": {"SKU-A": 0, "SKU-B": 0},
                "batchItemFailures": [
                    {"itemIdentifier": "msg-big"},
                    {"itemIdentifier": "msg-unknown"},
                    {"itemIdentifier": "msg-conflict"},
                    {"itemIdentifier": "msg-already"},
                ],
            },
        )
        self.assertEqual(result, oracle(records, initial))
        self.assertIsNone(store.get_reservation("res-big"))
        self.assertIsNone(store.get_reservation("res-unknown"))
        self.assertEqual(
            store.applied_event_ids(),
            {"evt-retry-1", "evt-retry-2", "evt-retry-3", "evt-retry-4", "evt-retry-5"},
        )

    def test_release_semantics_duplicate_already_released_not_found(self) -> None:
        store = VerifierStore({"SKU-A": 4})
        first_records = [
            make_record("msg-reserve", reserve_body("evt-reserve", "res-1", "SKU-A", 3)),
            # sku/quantity are extra fields on a release and must be ignored
            make_record(
                "msg-release",
                release_body("evt-release", "res-1", sku="SKU-IGNORED", quantity=999),
            ),
        ]
        first = handler({"Records": first_records}, context_for(store))
        self.assertEqual(first["processed"], 2)
        self.assertEqual(first["stock"], {"SKU-A": 4})
        self.assertEqual(
            first["reservations"],
            {"res-1": {"sku": "SKU-A", "quantity": 3, "status": "released"}},
        )
        self.assertEqual(first["batchItemFailures"], [])

        second_records = [
            make_record("msg-already", release_body("evt-already", "res-1")),
            make_record("msg-missing", release_body("evt-missing", "res-missing")),
        ]
        second = handler({"Records": second_records}, context_for(store))
        self.assertEqual(
            second,
            {
                "processed": 0,
                "duplicates": 0,
                "failed": 2,
                "reservations": {},
                "stock": {},
                "batchItemFailures": [
                    {"itemIdentifier": "msg-already"},
                    {"itemIdentifier": "msg-missing"},
                ],
            },
        )
        self.assertEqual(store.get_stock("SKU-A"), 4)

        third = handler(
            {"Records": [make_record("msg-dup", release_body("evt-release", "res-1"))]},
            context_for(store),
        )
        self.assertEqual(third["processed"], 0)
        self.assertEqual(third["duplicates"], 1)
        self.assertEqual(third["failed"], 0)
        self.assertEqual(
            third["reservations"],
            {"res-1": {"sku": "SKU-A", "quantity": 3, "status": "released"}},
        )
        self.assertEqual(third["stock"], {"SKU-A": 4})
        self.assertEqual(third["batchItemFailures"], [])

    def test_reserve_conflict_on_existing_reservation_id(self) -> None:
        store = VerifierStore({"SKU-A": 5})
        records = [
            make_record("msg-1", reserve_body("evt-1", "res-1", "SKU-A", 2)),
            make_record("msg-2", reserve_body("evt-2", "res-1", "SKU-A", 1)),
            make_record("msg-3", release_body("evt-3", "res-1")),
            make_record("msg-4", reserve_body("evt-4", "res-1", "SKU-A", 1)),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(
            result,
            {
                "processed": 2,
                "duplicates": 0,
                "failed": 2,
                "reservations": {
                    "res-1": {"sku": "SKU-A", "quantity": 2, "status": "released"}
                },
                "stock": {"SKU-A": 5},
                "batchItemFailures": [
                    {"itemIdentifier": "msg-2"},
                    {"itemIdentifier": "msg-4"},
                ],
            },
        )
        self.assertEqual(result, oracle(records, {"SKU-A": 5}))

    def test_partial_failures_are_isolated_and_ordered(self) -> None:
        initial = {"SKU-A": 10}
        store = VerifierStore(initial)
        records: list[Any] = [
            make_record("msg-good-1", reserve_body("evt-good-1", "res-good-1", "SKU-A", 2)),
            make_record("msg-bad-json", "{not valid json"),
            make_record("msg-json-array", "[]"),
            make_record(
                "msg-missing-action",
                {
                    "event_id": "evt-missing-action",
                    "reservation_id": "res-missing-action",
                    "sku": "SKU-A",
                    "quantity": 1,
                },
            ),
            make_record(
                "msg-missing-event",
                {
                    "reservation_id": "res-missing-event",
                    "action": "reserve",
                    "sku": "SKU-A",
                    "quantity": 1,
                },
            ),
            make_record("msg-empty-reservation", reserve_body("evt-empty-res", "   ", "SKU-A", 1)),
            make_record(
                "msg-bad-action",
                reserve_body("evt-bad-action", "res-bad-action", "SKU-A", 1, action="cancel"),
            ),
            make_record("msg-zero", reserve_body("evt-zero", "res-zero", "SKU-A", 0)),
            make_record("msg-negative", reserve_body("evt-negative", "res-negative", "SKU-A", -2)),
            make_record("msg-float", reserve_body("evt-float", "res-float", "SKU-A", 1.5)),
            make_record("msg-bool", reserve_body("evt-bool", "res-bool", "SKU-A", True)),
            make_record("msg-string-qty", reserve_body("evt-string-qty", "res-string-qty", "SKU-A", "2")),
            make_record("msg-bad-sku", reserve_body("evt-bad-sku", "res-bad-sku", "   ", 1)),
            {
                "messageId": "msg-body-dict",
                "body": {
                    "event_id": "evt-body-dict",
                    "reservation_id": "res-body-dict",
                    "sku": "SKU-A",
                    "quantity": 1,
                    "action": "reserve",
                },
            },
            make_record(None, "{bad"),
            make_record("   ", reserve_body("evt-bad-message-id", "res-bad-message-id", "SKU-A", 1)),
            "not-a-record",
            make_record("msg-good-2", release_body("evt-good-2", "res-good-1")),
            make_record("msg-good-3", reserve_body("evt-good-3", "res-good-2", "SKU-A", 3)),
        ]
        result = handler({"Records": records}, context_for(store))
        expected_failures = [
            "msg-bad-json",
            "msg-json-array",
            "msg-missing-action",
            "msg-missing-event",
            "msg-empty-reservation",
            "msg-bad-action",
            "msg-zero",
            "msg-negative",
            "msg-float",
            "msg-bool",
            "msg-string-qty",
            "msg-bad-sku",
            "msg-body-dict",
        ]
        self.assertEqual(
            result,
            {
                "processed": 3,
                "duplicates": 0,
                "failed": 16,
                "reservations": {
                    "res-good-1": {"sku": "SKU-A", "quantity": 2, "status": "released"},
                    "res-good-2": {"sku": "SKU-A", "quantity": 3, "status": "active"},
                },
                "stock": {"SKU-A": 7},
                "batchItemFailures": [
                    {"itemIdentifier": message_id} for message_id in expected_failures
                ],
            },
        )
        self.assertEqual(result, oracle(records, initial))

    def test_invalid_record_does_not_consume_event_id(self) -> None:
        store = VerifierStore({"SKU-A": 2})
        invalid = reserve_body("evt-shared", "res-bad", "SKU-A", 1)
        invalid["action"] = "cancel"
        records = [
            make_record("msg-invalid", invalid),
            make_record("msg-valid", reserve_body("evt-shared", "res-valid", "SKU-A", 1)),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["duplicates"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["batchItemFailures"], [{"itemIdentifier": "msg-invalid"}])
        self.assertEqual(
            result["reservations"],
            {"res-valid": {"sku": "SKU-A", "quantity": 1, "status": "active"}},
        )
        self.assertEqual(result["stock"], {"SKU-A": 1})
        self.assertIsNone(store.get_reservation("res-bad"))

    def test_store_failure_is_isolated(self) -> None:
        store = FailingStore(
            {"SKU-A": 10},
            failing_event_ids={"evt-boom", "evt-boom-release"},
        )
        records = [
            make_record("msg-before", reserve_body("evt-before", "res-before", "SKU-A", 2)),
            make_record("msg-boom", reserve_body("evt-boom", "res-boom", "SKU-A", 3)),
            make_record("msg-boom-release", release_body("evt-boom-release", "res-before")),
            make_record("msg-after", reserve_body("evt-after", "res-after", "SKU-A", 1)),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(
            result,
            {
                "processed": 2,
                "duplicates": 0,
                "failed": 2,
                "reservations": {
                    "res-before": {"sku": "SKU-A", "quantity": 2, "status": "active"},
                    "res-after": {"sku": "SKU-A", "quantity": 1, "status": "active"},
                },
                "stock": {"SKU-A": 7},
                "batchItemFailures": [
                    {"itemIdentifier": "msg-boom"},
                    {"itemIdentifier": "msg-boom-release"},
                ],
            },
        )
        self.assertIsNone(store.get_reservation("res-boom"))
        self.assertEqual(store.get_reservation("res-before")["status"], "active")
        self.assertEqual(store.applied_event_ids(), {"evt-before", "evt-after"})

    def test_failed_message_ids_are_deduplicated(self) -> None:
        store = VerifierStore({"SKU-A": 5})
        records = [
            make_record("msg-dup-fail", "{bad"),
            make_record("msg-dup-fail", {"event_id": "missing-fields"}),
            make_record("msg-good", reserve_body("evt-good", "res-good", "SKU-A", 1)),
            make_record("msg-dup-fail", release_body("evt-missing", "res-missing")),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["duplicates"], 0)
        self.assertEqual(result["failed"], 3)
        self.assertEqual(result["batchItemFailures"], [{"itemIdentifier": "msg-dup-fail"}])
        self.assertEqual(result["stock"], {"SKU-A": 4})

    def test_non_list_records_and_non_dict_event_raise_value_error(self) -> None:
        store = VerifierStore({"SKU-A": 5})
        for event in (
            "not-a-dict",
            {"Records": "not-a-list"},
            {"Records": None},
            {"Records": {"messageId": "msg-1"}},
        ):
            with self.subTest(event=event):
                with self.assertRaises(ValueError):
                    handler(event, context_for(store))
        self.assertEqual(store.call_log, [])

    def test_default_store_persists_when_context_is_absent(self) -> None:
        batch = {
            "Records": [
                make_record(
                    "msg-default-21818",
                    reserve_body("evt-default-21818", "res-default-21818", "SKU-002", 1),
                )
            ]
        }
        first = handler(batch)
        self.assertEqual(first["processed"], 1)
        self.assertEqual(first["duplicates"], 0)
        self.assertEqual(first["failed"], 0)
        self.assertEqual(
            first["reservations"],
            {"res-default-21818": {"sku": "SKU-002", "quantity": 1, "status": "active"}},
        )
        self.assertEqual(first["stock"], {"SKU-002": DEFAULT_CATALOG["SKU-002"] - 1})
        self.assertEqual(first["batchItemFailures"], [])

        retry = handler(batch)
        self.assertEqual(retry["processed"], 0)
        self.assertEqual(retry["duplicates"], 1)
        self.assertEqual(retry["failed"], 0)
        self.assertEqual(retry["stock"], {"SKU-002": DEFAULT_CATALOG["SKU-002"] - 1})
        self.assertEqual(
            retry["reservations"],
            {"res-default-21818": {"sku": "SKU-002", "quantity": 1, "status": "active"}},
        )

    def test_whitespace_identifiers_are_trimmed(self) -> None:
        store = VerifierStore({"SKU-A": 5})
        records = [
            make_record("msg-1", reserve_body("  evt-ws-1  ", "  res-ws-1  ", "  SKU-A  ", 2)),
            make_record("msg-2", release_body(" evt-ws-2 ", " res-ws-1 ")),
        ]
        result = handler({"Records": records}, context_for(store))
        self.assertEqual(result["processed"], 2)
        self.assertEqual(
            result["reservations"],
            {"res-ws-1": {"sku": "SKU-A", "quantity": 2, "status": "released"}},
        )
        self.assertEqual(result["stock"], {"SKU-A": 5})
        reserve_calls = [call for call in store.call_log if call[0] == "reserve"]
        release_calls = [call for call in store.call_log if call[0] == "release"]
        self.assertEqual(reserve_calls, [("reserve", "evt-ws-1", "res-ws-1", "SKU-A", 2)])
        self.assertEqual(release_calls, [("release", "evt-ws-2", "res-ws-1")])

        retry = handler(
            {
                "Records": [
                    make_record(
                        "msg-3", reserve_body("evt-ws-1", "res-ws-1", "SKU-A", 2)
                    )
                ]
            },
            context_for(store),
        )
        self.assertEqual(retry["duplicates"], 1)
        self.assertEqual(retry["failed"], 0)
        self.assertEqual(retry["stock"], {"SKU-A": 5})

    def test_handler_does_not_precheck_stock_outside_store(self) -> None:
        store = VerifierStore({"SKU-A": 1})
        records = [
            make_record("msg-1", reserve_body("evt-1", "res-1", "SKU-A", 1)),
            make_record("msg-2", reserve_body("evt-2", "res-2", "SKU-A", 1)),
        ]
        result = handler({"Records": records}, context_for(store))
        calls = list(store.call_log)

        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["duplicates"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["batchItemFailures"], [{"itemIdentifier": "msg-2"}])
        self.assertEqual(result["stock"], {"SKU-A": 0})
        self.assertEqual(
            result["reservations"],
            {"res-1": {"sku": "SKU-A", "quantity": 1, "status": "active"}},
        )

        writes = [index for index, call in enumerate(calls) if call[0] in ("reserve", "release")]
        reads = [
            index
            for index, call in enumerate(calls)
            if call[0] in ("get_stock", "get_reservation")
        ]
        self.assertEqual([calls[index][0] for index in writes], ["reserve", "reserve"])
        self.assertEqual([calls[index][1] for index in writes], ["evt-1", "evt-2"])
        self.assertTrue(reads, f"expected snapshot reads after processing, got {calls}")
        self.assertLess(
            max(writes),
            min(reads),
            f"handler must finish all writes before reading snapshots, got {calls}",
        )

    def test_randomized_batches_match_independent_oracle(self) -> None:
        rng = random.Random(20261229)
        initial_stock = {"SKU-R1": 5, "SKU-R2": 3, "SKU-R3": 0}
        records = build_random_records(rng, 120)
        store = VerifierStore(initial_stock)
        model = InventoryOracle(initial_stock)
        batches = [records[:40], records[40:80], records[80:], records[:40]]
        for batch in batches:
            result = handler({"Records": batch}, context_for(store))
            expected = model.run(batch)
            self.assertEqual(result, expected)
            self.assertEqual(store.stock_snapshot(), model.stock)
            self.assertEqual(store.reservation_snapshot(), model.reservations)
            self.assertEqual(store.applied_event_ids(), model.applied_events)

    def test_concurrent_reservations_never_oversell_last_unit(self) -> None:
        store = BarrierStore({"SKU-LAST": 1}, parties=2, timeout=5.0)
        batches = [
            [make_record("msg-race-a", reserve_body("evt-race-a", "res-race-a", "SKU-LAST", 1))],
            [make_record("msg-race-b", reserve_body("evt-race-b", "res-race-b", "SKU-LAST", 1))],
        ]
        results = run_threads(store, batches)
        for item in results:
            self.assertNotIsInstance(item, BaseException, f"handler thread raised: {item!r}")
        first, second = results

        self.assertEqual(store.arrivals, 2)
        self.assertEqual(store.get_stock("SKU-LAST"), 0)
        self.assertEqual(sorted([first["processed"], second["processed"]]), [0, 1])
        self.assertEqual(sorted([first["duplicates"], second["duplicates"]]), [0, 0])
        self.assertEqual(sorted([first["failed"], second["failed"]]), [0, 1])
        for index, (batch, result) in enumerate(zip(batches, results)):
            message_id = batch[0]["messageId"]
            reservation_id = "res-race-a" if index == 0 else "res-race-b"
            if result["processed"] == 1:
                self.assertEqual(result["failed"], 0)
                self.assertEqual(result["batchItemFailures"], [])
                self.assertEqual(
                    result["reservations"],
                    {
                        reservation_id: {
                            "sku": "SKU-LAST",
                            "quantity": 1,
                            "status": "active",
                        }
                    },
                )
                self.assertEqual(result["stock"], {"SKU-LAST": 0})
            else:
                self.assertEqual(result["failed"], 1)
                self.assertEqual(result["reservations"], {})
                self.assertEqual(result["stock"], {})
                self.assertEqual(
                    result["batchItemFailures"], [{"itemIdentifier": message_id}]
                )
        snapshot = store.reservation_snapshot()
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(next(iter(snapshot.values()))["status"], "active")
        self.assertEqual(len(store.applied_event_ids()), 1)

    def test_concurrent_reservations_for_two_units_never_oversell(self) -> None:
        store = BarrierStore({"SKU-LIMITED": 2}, parties=4, timeout=5.0)
        batches = [
            [
                make_record(
                    f"msg-multi-{index}",
                    reserve_body(
                        f"evt-multi-{index}", f"res-multi-{index}", "SKU-LIMITED", 1
                    ),
                )
            ]
            for index in range(4)
        ]
        results = run_threads(store, batches)
        for item in results:
            self.assertNotIsInstance(item, BaseException, f"handler thread raised: {item!r}")

        self.assertEqual(store.arrivals, 4)
        self.assertEqual(store.get_stock("SKU-LIMITED"), 0)
        self.assertEqual(sorted(result["processed"] for result in results), [0, 0, 1, 1])
        self.assertEqual(sorted(result["duplicates"] for result in results), [0, 0, 0, 0])
        self.assertEqual(sorted(result["failed"] for result in results), [0, 0, 1, 1])
        for index, result in enumerate(results):
            if result["processed"] == 1:
                self.assertEqual(result["failed"], 0)
                self.assertEqual(result["batchItemFailures"], [])
                self.assertEqual(
                    result["reservations"],
                    {
                        f"res-multi-{index}": {
                            "sku": "SKU-LIMITED",
                            "quantity": 1,
                            "status": "active",
                        }
                    },
                )
                self.assertEqual(set(result["stock"]), {"SKU-LIMITED"})
                self.assertIn(result["stock"]["SKU-LIMITED"], (0, 1))
            else:
                self.assertEqual(result["failed"], 1)
                self.assertEqual(result["reservations"], {})
                self.assertEqual(result["stock"], {})
                self.assertEqual(
                    result["batchItemFailures"],
                    [{"itemIdentifier": f"msg-multi-{index}"}],
                )
        snapshot = store.reservation_snapshot()
        self.assertEqual(len(snapshot), 2)
        self.assertEqual({value["status"] for value in snapshot.values()}, {"active"})
        self.assertEqual(len(store.applied_event_ids()), 2)
        self.assertEqual(store.stock_snapshot(), {"SKU-LIMITED": 0})


if __name__ == "__main__":
    unittest.main()
