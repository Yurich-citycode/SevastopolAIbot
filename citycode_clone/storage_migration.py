"""TEST-only, reversible rehearsal for importing legacy JSON into SQLite.

This module is intentionally not imported by the Telegram bot. It does not read
files, call network APIs, or switch the application's source of truth. The
caller must explicitly provide a decoded snapshot and a disposable SQLite
connection. Legacy XP entries are preserved as ``legacy_snapshot`` provenance;
they are not claimed to be a complete financial ledger.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
_SCHEMA_PATH = Path(__file__).resolve().parent / "storage_migrations" / "001_foundation.sql"


class SnapshotMigrationError(ValueError):
    """Snapshot cannot be imported without losing identity or consistency."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _int_id(value: Any) -> int | None:
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if result > 0 else None


def apply_migrations(connection: sqlite3.Connection) -> None:
    """Apply known migrations in order; safe to call repeatedly."""
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS migration_versions "
        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied = {int(row[0]) for row in connection.execute("SELECT version FROM migration_versions")}
    if SCHEMA_VERSION in applied:
        return
    if applied - {SCHEMA_VERSION}:
        raise SnapshotMigrationError(f"Unknown migration versions present: {sorted(applied)}")
    sql = _SCHEMA_PATH.read_text(encoding="utf-8")
    statements: list[str] = []
    pending = ""
    for line in sql.splitlines():
        pending += line + "\n"
        if sqlite3.complete_statement(pending):
            if pending.strip():
                statements.append(pending.strip())
            pending = ""
    if pending.strip():
        raise SnapshotMigrationError("incomplete SQL in migration file")
    # Execute each statement via execute (not executescript, which commits early)
    # so schema and migration marker are atomic in SQLite.
    with connection:
        for statement in statements:
            connection.execute(statement)
        connection.execute(
            "INSERT OR IGNORE INTO migration_versions(version, applied_at) VALUES (?, ?)",
            (SCHEMA_VERSION, _now()),
        )


def import_legacy_snapshot(connection: sqlite3.Connection, snapshot: dict) -> dict[str, int | str]:
    """Idempotently import users/passports/referrals/XP-log from one JSON snapshot.

    The full source payload is retained losslessly in legacy_snapshots. Unknown,
    malformed, or duplicate identities fail before writes; no source dict is
    mutated. The importer must only be used with TEST data until parity and
    rollback acceptance are complete.
    """
    if not isinstance(snapshot, dict):
        raise SnapshotMigrationError("legacy snapshot must be a JSON object")
    passports = snapshot.get("passports", {})
    referrals = snapshot.get("referrals", {})
    passports = {} if passports is None else passports
    referrals = {} if referrals is None else referrals
    if not isinstance(passports, dict) or not isinstance(referrals, dict):
        raise SnapshotMigrationError("passports/referrals must be objects")

    users: dict[int, dict] = {}
    passport_ids: dict[str, int] = {}
    for raw_uid, raw_passport in passports.items():
        uid = _int_id(raw_uid)
        if uid is None or not isinstance(raw_passport, dict):
            raise SnapshotMigrationError(f"invalid passport identity: {raw_uid!r}")
        passport_id = str(raw_passport.get("passport_id") or "").strip()
        if not passport_id:
            raise SnapshotMigrationError(f"passport {uid} has no passport_id")
        previous = passport_ids.get(passport_id)
        if previous is not None and previous != uid:
            raise SnapshotMigrationError(f"duplicate passport_id {passport_id!r}: {previous}, {uid}")
        passport_ids[passport_id] = uid
        try:
            xp = int(raw_passport.get("xp") or 0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise SnapshotMigrationError(f"invalid XP for {uid}") from exc
        if xp < 0:
            raise SnapshotMigrationError(f"negative XP for {uid}")
        users[uid] = raw_passport

    normalized_refs: list[tuple[int, int, dict]] = []
    for raw_invitee, raw_referral in referrals.items():
        invitee = _int_id(raw_invitee)
        if invitee is None or invitee not in users or not isinstance(raw_referral, dict):
            raise SnapshotMigrationError(f"invalid referral identity: {raw_invitee!r}")
        inviter = _int_id(raw_referral.get("referrer"))
        if inviter is None:
            raise SnapshotMigrationError(f"invalid inviter for {invitee}")
        normalized_refs.append((invitee, inviter, raw_referral))

    payload_text = _json(snapshot)
    digest = hashlib.sha256(payload_text.encode("utf-8")).hexdigest()
    now = _now()
    xp_rows: list[tuple] = []
    for uid, passport in users.items():
        history = passport.get("xp_log") or []
        if not isinstance(history, list):
            raise SnapshotMigrationError(f"xp_log for {uid} must be a list")
        for position, event in enumerate(history):
            if not isinstance(event, dict):
                continue
            try:
                amount = int(event.get("amount") or 0)
            except (TypeError, ValueError, OverflowError) as exc:
                raise SnapshotMigrationError(f"invalid XP event for {uid} at {position}") from exc
            raw_event = _json(event)
            event_id = hashlib.sha256(f"legacy:{uid}:{position}:{raw_event}".encode()).hexdigest()
            key = f"legacy:{uid}:{position}:{event_id}"
            meta = event.get("meta") if isinstance(event.get("meta"), dict) else {}
            xp_rows.append((event_id, uid, str(event.get("action") or "legacy_unknown"), amount,
                            str(event.get("ts") or "") or None,
                            str(meta.get("entity_id") or meta.get("event_id") or "") or None,
                            key, "legacy_snapshot"))

    # Validate foreign keys before writing; legacy refs may point at old passports
    # that were pruned. Keep the raw snapshot and fail instead of silently losing them.
    missing_inviter = sorted({inviter for _, inviter, _ in normalized_refs if inviter not in users})
    if missing_inviter:
        raise SnapshotMigrationError(f"referrers missing from passports: {missing_inviter}")

    apply_migrations(connection)
    with connection:
        connection.execute(
            "INSERT INTO legacy_snapshots(snapshot_key,payload_json,sha256,imported_at) VALUES('bot_state',?,?,?) "
            "ON CONFLICT(snapshot_key) DO UPDATE SET payload_json=excluded.payload_json,sha256=excluded.sha256,imported_at=excluded.imported_at",
            (payload_text, digest, now),
        )
        for uid, passport in users.items():
            username = str(passport.get("username") or "")
            name = str(passport.get("name") or "")
            created = str(passport.get("created_at") or "") or None
            connection.execute(
                "INSERT INTO users(telegram_id,username,name,created_at,updated_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(telegram_id) DO UPDATE SET username=excluded.username,name=excluded.name,created_at=excluded.created_at,updated_at=excluded.updated_at",
                (uid, username, name, created, now),
            )
            connection.execute(
                "INSERT INTO passports(telegram_id,passport_id,xp,status,member_until,payload_json,imported_at) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(telegram_id) DO UPDATE SET passport_id=excluded.passport_id,xp=excluded.xp,status=excluded.status,member_until=excluded.member_until,payload_json=excluded.payload_json,imported_at=excluded.imported_at",
                (uid, str(passport["passport_id"]), int(passport.get("xp") or 0),
                 str(passport.get("status") or "GUEST"), passport.get("member_until"), _json(passport), now),
            )
        for invitee, inviter, referral in normalized_refs:
            connection.execute(
                "INSERT INTO referrals(invitee_id,inviter_id,created_at,status,payload_json) VALUES(?,?,?,?,?) "
                "ON CONFLICT(invitee_id) DO UPDATE SET inviter_id=excluded.inviter_id,created_at=excluded.created_at,status=excluded.status,payload_json=excluded.payload_json",
                (invitee, inviter, str(referral.get("date") or "") or None,
                 "legacy_unverified", _json(referral)),
            )
        connection.executemany(
            "INSERT OR IGNORE INTO xp_events(source_event_id,telegram_id,event_type,amount,occurred_at,entity_id,idempotency_key,provenance) "
            "VALUES(?,?,?,?,?,?,?,?)",
            xp_rows,
        )
    return {"users": len(users), "referrals": len(normalized_refs),
            "legacy_xp_events": len(xp_rows), "snapshot_sha256": digest}
