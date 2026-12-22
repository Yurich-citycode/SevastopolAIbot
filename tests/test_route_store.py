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
        self.assertTrue(self.store.has_active_qr("R", "P"))
        self.assertFalse(self.store.has_active_qr("R", "other"))
        self.assertIsNone(self.store.resolve_qr("wrong"))
        self.assertTrue(self.store.mark_qr_installed(qr_id))
        with self.store._connection() as db:
            self.assertTrue(db.execute("SELECT installed_at FROM route_qr").fetchone()[0])
        self.assertTrue(self.store.revoke_qr(qr_id))
        self.assertIsNone(self.store.resolve_qr(token))
        with self.store._connection() as db:
            stored = db.execute("SELECT token_hash FROM route_qr").fetchone()[0]
            self.assertNotEqual(stored, token)

    def test_activity_history_never_returns_raw_coordinates(self):
        self.store.record_checkin(user_id=42, username="user", route_id="R", point_id="P", method="gps",
            verified=True, latitude=44.6, longitude=33.5, distance_m=12, xp=0)
        rows=self.store.user_checkins(42)
        self.assertEqual(rows[0]["route_id"],"R")
        self.assertEqual(rows[0]["point_id"],"P")
        self.assertNotIn("latitude",rows[0])
        self.assertNotIn("longitude",rows[0])

    def test_qr_ttl_expires_and_is_hidden_from_active_lookup(self):
        qr_id,token,_=self.store.issue_qr(route_id="R",point_id="P",ttl_seconds=600)
        with self.store._connection() as db:
            row=db.execute("SELECT expires_at FROM route_qr WHERE qr_code_id=?",(qr_id,)).fetchone()
            self.assertTrue(row["expires_at"])
            db.execute("UPDATE route_qr SET expires_at='2000-01-01T00:00:00Z' WHERE qr_code_id=?",(qr_id,))
        self.assertIsNone(self.store.resolve_qr(token))
        self.assertIsNone(self.store.active_qr_id("R","P"))

    def test_schema_v1_migrates_route_qr_expiration_column(self):
        path=Path(self.tmp.name)/"v1.sqlite3"
        import sqlite3
        with sqlite3.connect(path) as db:
            db.executescript("""
            CREATE TABLE schema_meta(version INTEGER NOT NULL);
            INSERT INTO schema_meta VALUES(1);
            CREATE TABLE route_qr(qr_code_id TEXT PRIMARY KEY,route_id TEXT NOT NULL,point_id TEXT NOT NULL,
              deep_link TEXT NOT NULL,token_hash TEXT NOT NULL UNIQUE,status TEXT NOT NULL DEFAULT 'active',
              created_at TEXT NOT NULL,installed_at TEXT);
            """)
        migrated=RouteStore(path)
        with migrated._connection() as db:
            self.assertIn("expires_at",{r[1] for r in db.execute("PRAGMA table_info(route_qr)")})
            self.assertEqual(db.execute("SELECT version FROM schema_meta").fetchone()[0],2)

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
