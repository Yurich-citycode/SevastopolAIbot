"""Unit tests for durable route user-data repository."""
import tempfile
import unittest
from pathlib import Path

from route_store import RouteStore


class RouteStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = RouteStore(Path(self.tmp.name) / "routes.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_checkin_is_atomic_and_idempotent(self):
        first = self.store.record_checkin(user_id=42, username="u", route_id="R1", point_id="P1",
            method="gps", verified=True, distance_m=12, latitude=44.6, longitude=33.5,
            xp=20, points_total=2, points_visited=1)
        second = self.store.record_checkin(user_id=42, username="u", route_id="R1", point_id="P1",
            method="gps", verified=True, distance_m=10, xp=20, points_total=2)
        self.assertTrue(first["accepted"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["xp"], 0)
        with self.store._connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM xp_log").fetchone()[0], 1)
            row = db.execute("SELECT points_visited,progress_percent FROM route_progress").fetchone()
            self.assertEqual(tuple(row), (1, 50))

    def test_rejected_attempt_recorded_without_xp(self):
        result = self.store.record_checkin(user_id=1, username="", route_id="R", point_id="P",
            method="gps", verified=False, reason="out_of_radius", xp=99)
        self.assertFalse(result["accepted"])
        with self.store._connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM xp_log").fetchone()[0], 0)
            row = db.execute("SELECT status,reason,xp_awarded FROM route_checkins").fetchone()
            self.assertEqual(tuple(row), ("rejected", "out_of_radius", 0))

    def test_contribution_private_until_approved_and_moderation_once(self):
        cid = self.store.create_contribution(user_id=3, username="", route_id="R", point_id="P",
            kind="note", text="Покрытие скользкое")
        self.assertEqual(self.store.public_contributions("R"), [])
        self.assertEqual(len(self.store.pending_contributions()), 1)
        approved = self.store.moderate(cid, moderator_id=9, approve=True)
        self.assertEqual(approved["moderation_status"], "approved")
        self.assertEqual(len(self.store.public_contributions("R")), 1)
        self.assertIsNone(self.store.moderate(cid, moderator_id=9, approve=False))

    def test_qr_secret_is_hashed_revocable_and_unpredictable(self):
        qr_id, token, link = self.store.issue_qr(route_id="R", point_id="P", bot_username="ExampleBot")
        self.assertIn("qr_" + token, link)
        self.assertEqual(self.store.resolve_qr(token)["point_id"], "P")
        self.assertIsNone(self.store.resolve_qr("wrong"))
        self.assertTrue(self.store.mark_qr_installed(qr_id))
        with self.store._connection() as db:
            self.assertTrue(db.execute("SELECT installed_at FROM route_qr").fetchone()[0])
        self.assertTrue(self.store.revoke_qr(qr_id))
        self.assertIsNone(self.store.resolve_qr(token))
        with self.store._connection() as db:
            stored = db.execute("SELECT token_hash FROM route_qr").fetchone()[0]
            self.assertNotEqual(stored, token)

    def test_integrity(self):
        self.assertEqual(self.store.integrity_check(), "ok")

    def test_online_backup_and_user_erasure(self):
        self.store.record_checkin(user_id=7, username="private", route_id="R", point_id="P",
            method="gps", verified=True, xp=0, points_total=1, mandatory_point_ids=["P"])
        backup_path = Path(self.tmp.name) / "backup.sqlite3"
        self.store.backup_to(backup_path)
        restored = RouteStore(backup_path)
        self.assertEqual(restored.integrity_check(), "ok")
        self.assertEqual(restored.get_visited_points(7, "R"), ["P"])
        self.assertGreater(self.store.forget_user(7), 0)
        self.assertEqual(self.store.get_visited_points(7, "R"), [])
        with self.store._connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM route_checkins WHERE user_id='7'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
