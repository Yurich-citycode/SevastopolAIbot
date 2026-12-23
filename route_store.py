# -*- coding: utf-8
"""Durable SQLite data layer for Sevastopol AI City Routes 2.0.

Sheets remain the editorial source of truth for routes/points. User-generated
records (check-ins, progress, XP, QR credentials and moderation) belong here,
not in the in-memory catalogue or Google Sheets. The module is synchronous by
design: call it via ``asyncio.to_thread`` from aiogram handlers.
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 2
CONTRIBUTION_TYPES = {"photo", "note", "condition", "correction"}
MODERATION_STATES = {"pending", "approved", "rejected"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS route_checkins (
  checkin_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, user_id TEXT NOT NULL,
  username TEXT NOT NULL DEFAULT '', route_id TEXT NOT NULL, point_id TEXT NOT NULL,
  method TEXT NOT NULL CHECK(method IN ('gps','qr')),
  latitude REAL, longitude REAL, distance_m REAL, verified INTEGER NOT NULL,
  xp_awarded INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL CHECK(status IN ('accepted','rejected')),
  reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS checkins_user_route ON route_checkins(user_id, route_id);
CREATE TABLE IF NOT EXISTS route_progress (
  user_id TEXT NOT NULL, route_id TEXT NOT NULL, started_at TEXT NOT NULL,
  completed_at TEXT, points_total INTEGER NOT NULL DEFAULT 0,
  points_visited INTEGER NOT NULL DEFAULT 0, progress_percent INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'in_progress', xp_total INTEGER NOT NULL DEFAULT 0,
  visited_point_ids TEXT NOT NULL DEFAULT '[]', PRIMARY KEY(user_id, route_id)
);
CREATE TABLE IF NOT EXISTS xp_log (
  xp_event_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, route_id TEXT NOT NULL DEFAULT '',
  point_id TEXT NOT NULL DEFAULT '', event_type TEXT NOT NULL, xp INTEGER NOT NULL,
  created_at TEXT NOT NULL, source_id TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS xp_user_date ON xp_log(user_id, created_at);
CREATE TABLE IF NOT EXISTS route_contributions (
  contribution_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, user_id TEXT NOT NULL,
  username TEXT NOT NULL DEFAULT '', route_id TEXT NOT NULL, point_id TEXT NOT NULL DEFAULT '',
  type TEXT NOT NULL CHECK(type IN ('photo','note','condition','correction')),
  text TEXT NOT NULL DEFAULT '', telegram_file_id TEXT NOT NULL DEFAULT '', photo_url TEXT NOT NULL DEFAULT '',
  moderation_status TEXT NOT NULL DEFAULT 'pending'
    CHECK(moderation_status IN ('pending','approved','rejected')),
  moderator_id TEXT, moderated_at TEXT, public INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS contribution_queue ON route_contributions(moderation_status, created_at);
CREATE TABLE IF NOT EXISTS route_qr (
  qr_code_id TEXT PRIMARY KEY, route_id TEXT NOT NULL, point_id TEXT NOT NULL,
  deep_link TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'active'
    CHECK(status IN ('active','revoked')), created_at TEXT NOT NULL, installed_at TEXT,
  expires_at TEXT
);
CREATE TABLE IF NOT EXISTS analytics (
  event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, user_id TEXT NOT NULL,
  route_id TEXT NOT NULL DEFAULT '', point_id TEXT NOT NULL DEFAULT '',
  timestamp TEXT NOT NULL, method TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '',
  details TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS analytics_type_time ON analytics(event_type, timestamp);
"""


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class RouteStore:
    """SQLite repository. Connections are short-lived and safe across threads."""
    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()
        if os.name == "posix":
            os.chmod(self.path, 0o600)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        try:
            yield db
        finally:
            db.close()

    def _initialize(self) -> None:
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.executescript(SCHEMA)
            row = db.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
            if row is None:
                db.execute("INSERT INTO schema_meta(version) VALUES (?)", (SCHEMA_VERSION,))
            elif row["version"] > SCHEMA_VERSION:
                raise RuntimeError("RouteStore schema is newer than this application")
            elif row["version"] == 1:
                columns={r[1] for r in db.execute("PRAGMA table_info(route_qr)")}
                if "expires_at" not in columns:
                    db.execute("ALTER TABLE route_qr ADD COLUMN expires_at TEXT")
                db.execute("UPDATE schema_meta SET version=?",(SCHEMA_VERSION,))
            elif row["version"] < SCHEMA_VERSION:
                raise RuntimeError("RouteStore migration is required")

    @staticmethod
    def _event(db: sqlite3.Connection, kind: str, user_id: str, route_id: str = "",
               point_id: str = "", method: str = "", result: str = "", details=None) -> None:
        db.execute("INSERT INTO analytics VALUES (?,?,?,?,?,?,?,?,?)", (
            _id("ana"), kind, str(user_id), route_id, point_id, _now(), method,
            result, json.dumps(details or {}, ensure_ascii=False, separators=(",", ":"))))

    def record_checkin(self, *, user_id, username, route_id, point_id, method,
                       verified, distance_m=None, latitude=None, longitude=None,
                       reason="", xp=0, points_total=0, points_visited=0,
                       mandatory_point_ids=None) -> dict:
        """Persist attempt, progress and XP together. Duplicate success earns zero XP."""
        if method not in ("gps", "qr"):
            raise ValueError("method must be gps or qr")
        accepted = bool(verified)
        now = _now()
        status = "accepted" if accepted else "rejected"
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT checkin_id FROM route_checkins WHERE user_id=? AND route_id=? AND point_id=? AND status='accepted'",
                                  (str(user_id), route_id, point_id)).fetchone()
            if accepted and existing:
                xp = 0
                db.execute("INSERT INTO route_checkins VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    _id("ci"), now, str(user_id), username or "", route_id, point_id,
                    method, latitude, longitude, distance_m, 1, 0, "accepted", "duplicate"))
                self._event(db, "ROUTE_CHECKIN_ATTEMPT", str(user_id), route_id, point_id,
                            method, "accepted", {"distance_m": distance_m, "duplicate": True})
                self._event(db, "ROUTE_CHECKIN_SUCCESS", str(user_id), route_id, point_id,
                            method, "accepted", {"distance_m": distance_m, "duplicate": True})
                db.commit()
                return {"accepted": True, "duplicate": True, "xp": 0,
                        "checkin_id": existing["checkin_id"]}
            checkin_id = _id("ci")
            db.execute("INSERT INTO route_checkins VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                checkin_id, now, str(user_id), username or "", route_id, point_id,
                method, latitude, longitude, distance_m, int(accepted), int(xp if accepted else 0), status, reason))
            if accepted:
                row = db.execute("SELECT * FROM route_progress WHERE user_id=? AND route_id=?",
                                 (str(user_id), route_id)).fetchone()
                visited = set(json.loads(row["visited_point_ids"])) if row else set()
                visited.add(point_id)
                total = max(0, int(points_total))
                mandatory = set(mandatory_point_ids or [])
                done = len(visited & mandatory) if mandatory else min(total, len(visited))
                percent = int(round(done * 100 / total)) if total else 0
                progress_status = "completed" if total and done >= total else "in_progress"
                started = row["started_at"] if row else now
                completed = (row["completed_at"] if row else None)
                if progress_status == "completed":
                    completed = completed or now
                prior_xp = int(row["xp_total"] or 0) if row else 0
                db.execute("INSERT INTO route_progress VALUES (?,?,?,?,?,?,?,?,?,?) "
                           "ON CONFLICT(user_id,route_id) DO UPDATE SET started_at=excluded.started_at, "
                           "completed_at=COALESCE(route_progress.completed_at,excluded.completed_at), "
                           "points_total=excluded.points_total, points_visited=excluded.points_visited, "
                           "progress_percent=excluded.progress_percent,status=excluded.status, "
                           "visited_point_ids=excluded.visited_point_ids", (
                    str(user_id), route_id, started, completed, total, done, percent,
                    progress_status, prior_xp, json.dumps(sorted(visited))))
                if xp > 0:
                    source = f"checkin:{checkin_id}"
                    db.execute("INSERT INTO xp_log VALUES (?,?,?,?,?,?,?,?)", (
                        _id("xp"), str(user_id), route_id, point_id, "point_checkin",
                        int(xp), now, source))
                    db.execute("UPDATE route_progress SET xp_total=xp_total+? WHERE user_id=? AND route_id=?",
                               (int(xp), str(user_id), route_id))
            self._event(db, "ROUTE_CHECKIN_ATTEMPT", str(user_id), route_id, point_id,
                        method, status, {"distance_m": distance_m})
            self._event(db, "ROUTE_CHECKIN_SUCCESS" if accepted else "ROUTE_CHECKIN_REJECTED",
                        str(user_id), route_id, point_id, method, status,
                        {"distance_m": distance_m, "reason": reason})
            db.commit()
        return {"accepted": accepted, "duplicate": False, "xp": int(xp if accepted else 0),
                "checkin_id": checkin_id}

    def finalize_xp(self, *, source_id: str, user_id, route_id="", point_id="", event_type: str, xp: int) -> None:
        """Append an immutable XP ledger entry after the source event is durable."""
        amount = max(0, int(xp))
        if amount == 0:
            return
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO xp_log VALUES (?,?,?,?,?,?,?,?)",
                       (_id("xp"), str(user_id), route_id, point_id, event_type,
                        amount, _now(), source_id))
            if db.execute("SELECT changes()").fetchone()[0]:
                if source_id.startswith("checkin:"):
                    db.execute("UPDATE route_checkins SET xp_awarded=xp_awarded+? WHERE checkin_id=?",
                               (amount, source_id.split(":", 1)[1]))
                if route_id:
                    db.execute("UPDATE route_progress SET xp_total=xp_total+? WHERE user_id=? AND route_id=?",
                               (amount, str(user_id), route_id))
            db.commit()

    def get_progress(self, user_id, route_id: str) -> dict | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM route_progress WHERE user_id=? AND route_id=?",
                             (str(user_id), route_id)).fetchone()
            return dict(row) if row else None

    def get_visited_points(self, user_id, route_id: str) -> list[str]:
        with self._connection() as db:
            rows = db.execute("SELECT point_id FROM route_checkins WHERE user_id=? AND route_id=? AND status='accepted' ORDER BY created_at",
                              (str(user_id), route_id)).fetchall()
            return list(dict.fromkeys(r["point_id"] for r in rows))

    def user_checkins(self, user_id, limit=100) -> list[dict]:
        """Return a privacy-safe history; never expose stored GPS coordinates."""
        with self._connection() as db:
            rows=db.execute("SELECT created_at,route_id,point_id,method,status,reason,distance_m FROM route_checkins WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
                            (str(user_id),max(1,min(500,int(limit))))).fetchall()
            return [dict(row) for row in rows]

    def create_contribution(self, *, user_id, username, route_id, point_id="", kind,
                            text="", telegram_file_id="", photo_url="") -> str:
        if kind not in CONTRIBUTION_TYPES:
            raise ValueError("unsupported contribution type")
        if not text.strip() and not telegram_file_id and not photo_url:
            raise ValueError("contribution must contain text or a photo")
        cid = _id("contrib")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO route_contributions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                cid, _now(), str(user_id), username or "", route_id, point_id, kind,
                text.strip(), telegram_file_id, photo_url, "pending", None, None, 0))
            self._event(db, "ROUTE_PHOTO_SUBMITTED" if kind == "photo" else "ROUTE_NOTE_SUBMITTED",
                        str(user_id), route_id, point_id, result="pending")
            db.commit()
        return cid

    def moderate(self, contribution_id: str, *, moderator_id, approve: bool) -> dict | None:
        state = "approved" if approve else "rejected"
        now = _now()
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM route_contributions WHERE contribution_id=? AND moderation_status='pending'",
                             (contribution_id,)).fetchone()
            if not row:
                db.rollback()
                return None
            db.execute("UPDATE route_contributions SET moderation_status=?,moderator_id=?,moderated_at=?,public=? WHERE contribution_id=?",
                       (state, str(moderator_id), now, int(approve), contribution_id))
            self._event(db, "ROUTE_CONTRIBUTION_APPROVED" if approve else "ROUTE_CONTRIBUTION_REJECTED",
                        row["user_id"], row["route_id"], row["point_id"], result=state,
                        details={"contribution_id": contribution_id, "moderator_id": str(moderator_id)})
            db.commit()
            return dict(row) | {"moderation_status": state, "moderator_id": str(moderator_id), "moderated_at": now, "public": bool(approve)}

    def pending_contributions(self, limit=20) -> list[dict]:
        with self._connection() as db:
            return [dict(r) for r in db.execute("SELECT * FROM route_contributions WHERE moderation_status='pending' ORDER BY created_at LIMIT ?", (max(1,min(100,int(limit))),))]

    def public_contributions(self, route_id: str, point_id: str = "", limit=20) -> list[dict]:
        with self._connection() as db:
            return [dict(r) for r in db.execute("SELECT * FROM route_contributions WHERE public=1 AND moderation_status='approved' AND route_id=? AND (?='' OR point_id=?) ORDER BY moderated_at DESC LIMIT ?",
                (route_id, point_id, point_id, max(1,min(100,int(limit)))))]

    def issue_qr(self, *, route_id: str, point_id: str, bot_username: str = "",
                 ttl_seconds: int | None = None) -> tuple[str, str, str]:
        token = secrets.token_urlsafe(32)
        qr_id = _id("qr")
        expires_at=None
        if ttl_seconds is not None:
            ttl=int(ttl_seconds)
            if ttl<60 or ttl>86400:
                raise ValueError("QR TTL must be between 60 and 86400 seconds")
            expires_at=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime(time.time()+ttl))
        link = f"https://t.me/{bot_username}?start=qr_{token}" if bot_username else f"qr_{token}"
        import hashlib
        with self._connection() as db:
            db.execute("INSERT INTO route_qr(qr_code_id,route_id,point_id,deep_link,token_hash,status,created_at,installed_at,expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
                       (qr_id, route_id, point_id, link, hashlib.sha256(token.encode()).hexdigest(), "active", _now(), None, expires_at))
        return qr_id, token, link

    def resolve_qr(self, token: str) -> dict | None:
        import hashlib
        digest = hashlib.sha256(token.encode()).hexdigest()
        now=_now()
        with self._connection() as db:
            row = db.execute("SELECT qr_code_id,route_id,point_id,status,expires_at FROM route_qr WHERE token_hash=? AND status='active'", (digest,)).fetchone()
            if not row:
                return None
            if row["expires_at"] and row["expires_at"]<=now:
                db.execute("UPDATE route_qr SET status='revoked' WHERE qr_code_id=?",(row["qr_code_id"],))
                return None
            return dict(row)

    def revoke_qr(self, qr_code_id: str) -> bool:
        with self._connection() as db:
            cur = db.execute("UPDATE route_qr SET status='revoked' WHERE qr_code_id=? AND status='active'", (qr_code_id,))
            return cur.rowcount == 1

    def mark_qr_installed(self, qr_code_id: str) -> bool:
        with self._connection() as db:
            cur = db.execute("UPDATE route_qr SET installed_at=? WHERE qr_code_id=? AND status='active'",
                             (_now(), qr_code_id))
            return cur.rowcount == 1

    def active_qr_id(self, route_id: str, point_id: str) -> str | None:
        now=_now()
        with self._connection() as db:
            row=db.execute("SELECT qr_code_id FROM route_qr WHERE route_id=? AND point_id=? AND status='active' AND (expires_at IS NULL OR expires_at>?) ORDER BY created_at DESC LIMIT 1",
                           (route_id,point_id,now)).fetchone()
            return row["qr_code_id"] if row else None

    def has_active_qr(self, route_id: str, point_id: str) -> bool:
        return self.active_qr_id(route_id,point_id) is not None

    def log_event(self, event_type: str, *, user_id, route_id="", point_id="", method="", result="", details=None) -> None:
        with self._connection() as db:
            self._event(db, event_type, str(user_id), route_id, point_id, method, result, details)

    def export_user_data(self, user_id) -> dict:
        """Return the requesting user's route history and progress."""
        uid=str(user_id)
        with self._connection() as db:
            checkins=[dict(row) for row in db.execute(
                "SELECT checkin_id,created_at,route_id,point_id,method,latitude,longitude,"
                "distance_m,verified,xp_awarded,status,reason FROM route_checkins "
                "WHERE user_id=? ORDER BY created_at",(uid,)
            )]
            progress=[dict(row) for row in db.execute(
                "SELECT route_id,started_at,completed_at,points_total,points_visited,"
                "progress_percent,status,xp_total,visited_point_ids FROM route_progress "
                "WHERE user_id=? ORDER BY started_at",(uid,)
            )]
            xp=[dict(row) for row in db.execute(
                "SELECT xp_event_id,route_id,point_id,event_type,xp,created_at,source_id "
                "FROM xp_log WHERE user_id=? ORDER BY created_at",(uid,)
            )]
            contributions=[dict(row) for row in db.execute(
                "SELECT contribution_id,created_at,route_id,point_id,type AS kind,text,moderation_status "
                "FROM route_contributions WHERE user_id=? ORDER BY created_at",(uid,)
            )]
            analytics=[dict(row) for row in db.execute(
                "SELECT timestamp,event_type,route_id,point_id,method,result,details AS details_json "
                "FROM analytics WHERE user_id=? ORDER BY timestamp",(uid,)
            )]
            return {"checkins":checkins,"progress":progress,"xp_log":xp,
                    "contributions":contributions,"analytics":analytics}

    def forget_user(self, user_id) -> int:
        """Delete route-related personal data per request/retention policy."""
        uid = str(user_id)
        tables = ("route_checkins", "route_progress", "xp_log", "route_contributions", "analytics")
        deleted = 0
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for table in tables:
                cursor = db.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
                deleted += cursor.rowcount
            db.commit()
        return deleted

    def backup_to(self, destination: str | os.PathLike[str]) -> None:
        """Consistent SQLite online backup (includes committed WAL pages)."""
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as source:
            backup = sqlite3.connect(target)
            try:
                source.backup(backup)
            finally:
                backup.close()

    def integrity_check(self) -> str:
        with self._connection() as db:
            return db.execute("PRAGMA integrity_check").fetchone()[0]
