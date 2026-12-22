"""TEST-only migration rehearsal. Never reads real user or production state."""
from __future__ import annotations

import copy
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import storage_migration as migration  # noqa: E402


class StorageMigrationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")

    def tearDown(self):
        self.db.close()

    @staticmethod
    def snapshot():
        return {
            "passports": {
                "101": {"passport_id": "CC-000101", "name": "Тест А", "username": "a",
                         "xp": 125, "status": "GUEST", "xp_log": [
                             {"ts": "2026-01-01T10:00:00", "action": "BTN_FOOD", "amount": 2},
                             {"ts": "2026-01-02T10:00:00", "action": "PLACE_ACCEPTED", "amount": 100,
                              "meta": {"entity_id": "LOC-1"}},
                         ]},
                "202": {"passport_id": "CC-000202", "name": "Тест Б", "xp": 10, "xp_log": []},
            },
            "referrals": {"202": {"referrer": 101, "date": "2026-01-02T10:00:00", "bonus_given": False}},
            "future_key": {"retained": True},
        }

    def test_migrations_and_import_are_repeatable(self):
        snapshot = self.snapshot()
        result = migration.import_legacy_snapshot(self.db, snapshot)
        self.assertEqual((result["users"], result["referrals"], result["legacy_xp_events"]), (2, 1, 2))
        migration.import_legacy_snapshot(self.db, snapshot)
        self.assertEqual(self.db.execute("SELECT count(*) FROM users").fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM xp_events").fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM referrals").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT sum(xp) FROM passports").fetchone()[0], 135)
        self.assertEqual(self.db.execute("SELECT count(*) FROM migration_versions").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT provenance FROM xp_events LIMIT 1").fetchone()[0], "legacy_snapshot")
        self.assertIn('"future_key"', self.db.execute("SELECT payload_json FROM legacy_snapshots").fetchone()[0])

    def test_source_snapshot_is_not_mutated(self):
        source = self.snapshot()
        before = copy.deepcopy(source)
        migration.import_legacy_snapshot(self.db, source)
        self.assertEqual(source, before)

    def test_invalid_or_duplicate_identity_fails_before_any_write(self):
        bad = self.snapshot()
        bad["passports"]["202"]["passport_id"] = "CC-000101"
        with self.assertRaises(migration.SnapshotMigrationError):
            migration.import_legacy_snapshot(self.db, bad)
        self.assertEqual(self.db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0], 0)

    def test_missing_referrer_fails_instead_of_dropping_attribution(self):
        bad = self.snapshot()
        bad["referrals"]["202"]["referrer"] = 999
        with self.assertRaises(migration.SnapshotMigrationError):
            migration.import_legacy_snapshot(self.db, bad)
        self.assertEqual(self.db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0], 0)

    def test_bad_snapshot_is_rejected(self):
        for value in ([], None, {"passports": []}):
            with self.subTest(value=value), self.assertRaises(migration.SnapshotMigrationError):
                migration.import_legacy_snapshot(self.db, value)


if __name__ == "__main__":
    unittest.main(verbosity=2)
