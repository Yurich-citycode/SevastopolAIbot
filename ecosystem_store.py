# -*- coding: utf-8 -*-
"""Transactional auxiliary workflow store for the main bot Mini App.

The bot's existing JSON passport remains canonical for identity, XP, rank,
membership, profile, and consent. SQLite stores ecosystem workflow entities
plus a refreshed projection of those fields; it is not a source-of-truth cutover.
All writes use SQLite transactions and append-only ledgers/audit events.
"""
from __future__ import annotations

import hashlib
import json
import math
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 3
BASE_SCHEMA_VERSION = 2
ROLES = {"user", "contributor", "verified_creator", "campaign_partner",
         "organizer", "venue_manager", "partner_manager", "moderator", "admin", "owner"}
PERMISSIONS = {"view", "create", "edit", "publish", "archive", "moderate", "export",
               "issue_reward", "manage_roles", "manage_qr", "manage_registrations",
               "manual_checkin", "manage_privileges"}
ENTITY_TYPES = {"venue_branch", "location", "route", "route_point", "event"}
CHECKIN_METHODS = {"gps", "qr", "organizer_confirm", "employee_confirm"}
CONTRIBUTION_TYPES = {"photo", "note", "condition", "correction", "place_suggestion", "route_suggestion"}

SCHEMA_PATH = Path(__file__).resolve().parent / "storage_migrations" / "002_ecosystem.sql"
SCHEMA = SCHEMA_PATH.read_text(encoding="utf-8")
ROLE_UNIQUENESS_MIGRATION_PATH = Path(__file__).resolve().parent / "storage_migrations" / "003_role_uniqueness.sql"
ROLE_UNIQUENESS_MIGRATION = ROLE_UNIQUENESS_MIGRATION_PATH.read_text(encoding="utf-8").strip().rstrip(";")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _utc_timestamp(value: str) -> str:
    try:
        parsed=datetime.fromisoformat(str(value).replace("Z","+00:00"))
    except (TypeError,ValueError) as exc:
        raise ValueError("timestamp must be valid ISO 8601") from exc
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json(value) -> str:
    return json.dumps(value or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class EcosystemStore:
    """Transaction-safe auxiliary workflow store; core passport data stays in the bot."""
    def __init__(self, path: str | Path, *, bootstrap_token: str | None = None):
        self.path = Path(path)
        self.bootstrap_token = bootstrap_token
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            existing={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            allowed_tables={"schema_migrations","users","passports","roles","audit_log","xp_ledger","catalog_entities","geo_entities","qr_tokens","checkins","contributions","campaigns","referral_attributions","events","event_registrations","creator_applications","venues","venue_branches","privileges","privilege_redemptions","analytics_events"}
            if existing and not {"users","passports"}<=existing:
                raise RuntimeError("non-empty SQLite database is not an ecosystem database; it requires its own fresh database file")
            if existing-allowed_tables:
                raise RuntimeError(f"unexpected tables in ecosystem database: {sorted(existing-allowed_tables)}")
            if {"users","passports"} & existing:
                required={"users":{"telegram_id","username","display_name","created_at","updated_at","is_active"},
                          "passports":{"passport_id","telegram_id","xp_balance","citycode_status","member_until","public_profile","consent_geo_at","consent_public_content_at","profile_json","created_at","updated_at"}}
                for table,columns in required.items():
                    actual={r[1] for r in db.execute(f"PRAGMA table_info({table})")} if table in existing else set()
                    if not columns<=actual:
                        raise RuntimeError(f"incompatible existing {table} table; ecosystem service requires its own fresh database")
            db.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            versions={int(r[0]) for r in db.execute("SELECT version FROM schema_migrations")}
            supported_versions={BASE_SCHEMA_VERSION,SCHEMA_VERSION}
            if versions and not versions.issubset(supported_versions):
                raise RuntimeError(f"unsupported ecosystem schema version(s): {sorted(versions)}")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (?,?)", (BASE_SCHEMA_VERSION, _now()))
            versions={int(r[0]) for r in db.execute("SELECT version FROM schema_migrations")}
            if SCHEMA_VERSION not in versions:
                db.execute("BEGIN IMMEDIATE")
                try:
                    self._repair_duplicate_base_roles(db)
                    db.execute(ROLE_UNIQUENESS_MIGRATION)
                    db.execute("INSERT INTO schema_migrations VALUES (?,?)", (SCHEMA_VERSION, _now()))
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
            else:
                db.execute(ROLE_UNIQUENESS_MIGRATION)

    def _repair_duplicate_base_roles(self, db: sqlite3.Connection) -> None:
        """Retire repeated system-created global user grants while preserving their audit history."""
        rows = db.execute(
            "SELECT * FROM roles WHERE role='user' AND scope_type='global' AND scope_id='' "
            "AND revoked_at IS NULL ORDER BY telegram_id,granted_at,grant_id"
        ).fetchall()
        seen = set()
        now = _now()
        reason = "Duplicate base role retired during startup"
        for row in rows:
            telegram_id = int(row["telegram_id"])
            if telegram_id not in seen:
                seen.add(telegram_id)
                continue
            before = dict(row)
            db.execute(
                "UPDATE roles SET revoked_at=?,revoked_by=0,revoke_reason=? "
                "WHERE grant_id=? AND revoked_at IS NULL",
                (now, reason, row["grant_id"]),
            )
            self._audit(
                db, 0, "role.duplicate_retired", "role", row["grant_id"],
                before, {"revoked_at": now, "revoked_by": 0}, reason,
            )

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=20000")
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _audit(db, actor, action, entity_type, entity_id, before=None, after=None, reason="", request_id=""):
        db.execute("INSERT INTO audit_log VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (_id("audit"), str(actor), action, entity_type, entity_id,
                    _json(before), _json(after), reason, request_id, _now()))

    @staticmethod
    def _has_permission(db, subject_id: int, permission: str, entity_type="global", entity_id="") -> bool:
        now=_now()
        branch_venue_id=None
        if entity_type=="venue_branch":
            branch=db.execute("SELECT venue_id FROM venue_branches WHERE branch_id=?",(str(entity_id),)).fetchone()
            branch_venue_id=str(branch["venue_id"]) if branch else None
        rows=db.execute("SELECT scope_type,scope_id,permissions_json FROM roles WHERE telegram_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",(int(subject_id),now)).fetchall()
        for row in rows:
            scope_ok=(row["scope_type"]=="global"
                or (row["scope_type"]==entity_type and row["scope_id"]==str(entity_id))
                or (entity_type=="venue_branch" and branch_venue_id is not None
                    and row["scope_type"]=="venue" and row["scope_id"]==branch_venue_id))
            if scope_ok and permission in json.loads(row["permissions_json"]): return True
        return False

    @staticmethod
    def _has_role(db, subject_id: int, roles, scope_type="global", scope_id="") -> bool:
        now=_now(); role_set=set(roles)
        rows=db.execute("SELECT role,scope_type,scope_id FROM roles WHERE telegram_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",(int(subject_id),now)).fetchall()
        return any(r["role"] in role_set and (r["scope_type"]=="global" or
                   (r["scope_type"]==scope_type and r["scope_id"]==str(scope_id))) for r in rows)

    @staticmethod
    def _analytics(db, actor, action, entity_type="", entity_id="", source="", campaign_id=None,
                   result="", method="", metadata=None):
        db.execute("INSERT INTO analytics_events VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (_id("evt"), _now(), str(actor), action, entity_type, entity_id,
                    source, campaign_id, result, method, _json(metadata)))

    def ensure_user(self, telegram_id: int, username="", display_name="") -> dict:
        if int(telegram_id) <= 0:
            raise ValueError("telegram_id must be positive")
        now = _now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO users(telegram_id,username,display_name,created_at,updated_at) VALUES(?,?,?,?,?) "
                       "ON CONFLICT(telegram_id) DO UPDATE SET username=excluded.username,display_name=excluded.display_name,updated_at=excluded.updated_at,is_active=1",
                       (int(telegram_id), username or "", display_name or "", now, now))
            db.execute("INSERT OR IGNORE INTO passports(passport_id,telegram_id,created_at,updated_at) VALUES(?,?,?,?)",
                       (_id("CC"), int(telegram_id), now, now))
            base_role = db.execute(
                "SELECT 1 FROM roles WHERE telegram_id=? AND role='user' AND scope_type='global' "
                "AND scope_id='' AND revoked_at IS NULL LIMIT 1",
                (int(telegram_id),),
            ).fetchone()
            if base_role is None:
                db.execute("INSERT INTO roles(grant_id,telegram_id,role,scope_type,scope_id,permissions_json,granted_by,reason,granted_at) VALUES(?,?,?,?,?,?,?,?,?)",
                           (_id("role"), int(telegram_id), "user", "global", "", _json(["view","create"]),
                            0, "system registration", now))
            db.commit()
        return self.get_passport(telegram_id)

    def get_passport(self, telegram_id: int, *, viewer_id: int | None = None) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT u.telegram_id,u.username,u.display_name,u.created_at,u.is_active, "
                             "p.passport_id,p.xp_balance,p.citycode_status,p.citycode_plan,p.member_until, "
                             "p.public_profile,p.consent_geo_at,p.consent_public_content_at,p.consent_notifications_at,p.profile_json,p.updated_at FROM users u JOIN passports p USING(telegram_id) WHERE u.telegram_id=?",
                             (int(telegram_id),)).fetchone()
            if not row:
                return None
            if (viewer_id is None or int(viewer_id) != int(telegram_id)) and not row["public_profile"]:
                # Unknown caller is not treated as the profile owner.
                return {"passport_id": row["passport_id"], "public_profile": False}
            data = dict(row)
            profile=json.loads(data.pop("profile_json"))
            if viewer_id is not None and int(viewer_id)==int(telegram_id):
                data["profile"]=profile
                return data
            # Public profiles are opt-in and intentionally omit internal IDs,
            # balances, membership state, username, and unconsented avatar/badges.
            return {"passport_id":row["passport_id"],"public_profile":True,
                    "display_name":row["display_name"],
                    "profile":{k:profile[k] for k in ("bio","city","topics") if k in profile}}

    def update_privacy(self, telegram_id: int, *, public_profile=None, consent_geo=None,
                       consent_public_content=None, consent_notifications=None, actor_id):
        if int(actor_id)!=int(telegram_id): raise PermissionError("users may change only their own privacy settings")
        fields = {}
        for name, val in (("public_profile", public_profile),):
            if val is not None: fields[name] = int(bool(val))
        now = _now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            before = db.execute("SELECT public_profile,consent_geo_at,consent_public_content_at,consent_notifications_at FROM passports WHERE telegram_id=?", (int(telegram_id),)).fetchone()
            if not before: raise KeyError("passport not found")
            for col, val in (("public_profile", public_profile), ("consent_geo_at", consent_geo),
                             ("consent_public_content_at", consent_public_content), ("consent_notifications_at", consent_notifications)):
                if val is not None:
                    stored = (now if val else None) if col != "public_profile" else int(bool(val))
                    db.execute(f"UPDATE passports SET {col}=?,updated_at=? WHERE telegram_id=?", (stored, now, int(telegram_id)))
            after = db.execute("SELECT public_profile,consent_geo_at,consent_public_content_at,consent_notifications_at FROM passports WHERE telegram_id=?", (int(telegram_id),)).fetchone()
            self._audit(db, actor_id or telegram_id, "privacy.update", "passport", str(telegram_id), dict(before), dict(after))
            db.commit()

    def set_profile_fields(self, telegram_id: int, updates: dict, *, actor_id):
        allowed = {"avatar_file_id", "bio", "city", "topics", "badge_preferences"}
        if int(actor_id)!=int(telegram_id): raise PermissionError("users may edit only their own profile")
        if set(updates) - allowed: raise ValueError("unsupported profile fields")
        now = _now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT profile_json FROM passports WHERE telegram_id=?", (int(telegram_id),)).fetchone()
            if not row: raise KeyError("passport not found")
            before = json.loads(row[0]); after = dict(before); after.update(updates)
            db.execute("UPDATE passports SET profile_json=?,updated_at=? WHERE telegram_id=?", (_json(after), now, int(telegram_id)))
            self._audit(db, actor_id or telegram_id, "passport.profile_update", "passport", str(telegram_id), before, after)
            db.commit()

    def bootstrap_owner(self, telegram_id: int, token: str, *, username="", display_name="") -> str:
        """Create the first owner only with a deployment-provided one-time secret."""
        if not self.bootstrap_token or len(self.bootstrap_token) < 32 or not secrets.compare_digest(str(token), self.bootstrap_token):
            raise PermissionError("owner bootstrap token rejected")
        now=_now(); grant=_id("role")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM roles WHERE role='owner' AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",(now,)).fetchone():
                db.rollback(); raise PermissionError("owner already configured")
            db.execute("INSERT INTO users(telegram_id,username,display_name,created_at,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(telegram_id) DO NOTHING",
                       (int(telegram_id),username,display_name,now,now))
            db.execute("INSERT OR IGNORE INTO passports(passport_id,telegram_id,created_at,updated_at) VALUES(?,?,?,?)",
                       (_id("CC"),int(telegram_id),now,now))
            grant=self.grant_role_in_transaction(db,int(telegram_id),"owner",int(telegram_id),sorted(PERMISSIONS),"global","",None,"one-time owner bootstrap")
            self._audit(db,int(telegram_id),"owner.bootstrap","user",str(telegram_id),{}, {"role":"owner"},"one-time bootstrap")
            db.commit()
        return grant

    def grant_role(self, subject_id: int, role: str, *, granted_by: int, permissions,
                   scope_type="global", scope_id="", expires_at=None, reason="") -> str:
        if role not in ROLES: raise ValueError("unknown role")
        perms = sorted(set(permissions))
        if not perms or set(perms) - PERMISSIONS: raise ValueError("invalid permissions")
        if not reason.strip(): raise ValueError("role grant requires reason")
        now = _now(); grant = _id("role")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            owner=self._has_role(db,int(granted_by),{"owner"})
            if not self._has_permission(db,int(granted_by),"manage_roles",scope_type,str(scope_id)):
                db.rollback(); raise PermissionError("manage_roles permission required for requested scope")
            if (role in {"owner","admin"} or scope_type=="global") and not owner:
                db.rollback(); raise PermissionError("only an owner may grant global or privileged roles")
            if not owner:
                delegations=db.execute("SELECT scope_type,scope_id,permissions_json FROM roles WHERE telegram_id=? AND revoked_at IS NULL AND role!='owner' AND (expires_at IS NULL OR expires_at>?)",(int(granted_by),now)).fetchall()
                can_delegate=any(r["scope_type"]==scope_type and r["scope_id"]==str(scope_id) and "manage_roles" in json.loads(r["permissions_json"]) and set(perms)<=set(json.loads(r["permissions_json"])) for r in delegations)
                if not can_delegate:
                    db.rollback(); raise PermissionError("role grant exceeds delegator scope or permissions")
            if not db.execute("SELECT 1 FROM users WHERE telegram_id=?", (int(subject_id),)).fetchone(): raise KeyError("user not found")
            db.execute("INSERT INTO roles VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
                       (grant, int(subject_id), role, scope_type, str(scope_id), _json(perms),
                        int(granted_by), reason.strip(), now, expires_at))
            self._audit(db, granted_by, "role.grant", "role", grant, {},
                        {"subject_id": subject_id, "role": role, "scope_type": scope_type,
                         "scope_id": str(scope_id), "permissions": perms, "expires_at": expires_at}, reason)
            db.commit()
        return grant

    def revoke_role(self, grant_id: str, *, revoked_by: int, reason: str) -> bool:
        if not reason.strip(): raise ValueError("role revocation requires reason")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM roles WHERE grant_id=? AND revoked_at IS NULL", (grant_id,)).fetchone()
            if not row: db.rollback(); return False
            owner=self._has_role(db,int(revoked_by),{"owner"})
            if not self._has_permission(db,int(revoked_by),"manage_roles",row["scope_type"],row["scope_id"]):
                db.rollback(); raise PermissionError("manage_roles permission required for target role scope")
            if row["role"] in {"owner","admin"} and not owner:
                db.rollback(); raise PermissionError("only an owner may revoke privileged roles")
            if row["role"]=="owner" and int(row["telegram_id"])==int(revoked_by):
                db.rollback(); raise PermissionError("an owner cannot revoke their own owner grant")
            if row["scope_type"]=="global" and not owner:
                db.rollback(); raise PermissionError("only an owner may revoke global roles")
            before = dict(row); now = _now()
            db.execute("UPDATE roles SET revoked_at=?,revoked_by=?,revoke_reason=? WHERE grant_id=?",
                       (now, int(revoked_by), reason.strip(), grant_id))
            self._audit(db, revoked_by, "role.revoke", "role", grant_id, before,
                        {"revoked_at": now, "revoked_by": revoked_by}, reason)
            db.commit(); return True

    def authorize(self, subject_id: int, permission: str, *, entity_type="global", entity_id="") -> bool:
        if permission not in PERMISSIONS: return False
        now = _now()
        with self._db() as db:
            rows = db.execute("SELECT role,scope_type,scope_id,permissions_json,expires_at FROM roles "
                "WHERE telegram_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",
                (int(subject_id), now)).fetchall()
            for row in rows:
                scope_ok = (row["scope_type"] == "global" or
                    (row["scope_type"] == entity_type and row["scope_id"] == str(entity_id)))
                if scope_ok and permission in json.loads(row["permissions_json"]): return True
        return False

    def add_catalog_entity(self, entity_type: str, entity_id: str, title: str, *, actor_id: int,
                           status="draft", payload=None, reason=""):
        if entity_type not in ENTITY_TYPES or not entity_id.strip(): raise ValueError("invalid stable entity identity")
        if status not in {"draft","published","archived","cancelled","full","completed"}: raise ValueError("invalid catalog status")
        now = _now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            required="publish" if status=="published" else "edit"
            if not self._has_permission(db,int(actor_id),required,entity_type,entity_id):
                db.rollback(); raise PermissionError(f"{required} permission required for entity")
            old=db.execute("SELECT * FROM catalog_entities WHERE entity_type=? AND entity_id=?",(entity_type,entity_id)).fetchone()
            before=dict(old) if old else {}
            db.execute("INSERT INTO catalog_entities VALUES (?,?,?,?,?,?,?) ON CONFLICT(entity_type,entity_id) DO UPDATE SET status=excluded.status,title=excluded.title,payload_json=excluded.payload_json,updated_at=excluded.updated_at",
                       (entity_type, entity_id, status, title, _json(payload), now, now))
            self._audit(db,actor_id,"catalog.upsert",entity_type,entity_id,before,{"status":status,"title":title},reason)
            db.commit()

    def set_geo_entity(self, entity_type: str, entity_id: str, lat: float, lon: float, *, actor_id: int,
                       radius_m=100, accuracy_policy_m=100, repeat_after_seconds=0, xp_reward=0, active=True):
        if entity_type not in ENTITY_TYPES: raise ValueError("unsupported geo entity type")
        lat, lon, radius_m = float(lat), float(lon), float(radius_m)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180): raise ValueError("coordinates out of range")
        if not (1 <= radius_m <= 5000): raise ValueError("radius out of range")
        now = _now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._has_permission(db,int(actor_id),"edit",entity_type,entity_id):
                db.rollback(); raise PermissionError("edit permission required for geofence")
            entity=db.execute("SELECT status FROM catalog_entities WHERE entity_type=? AND entity_id=?",(entity_type,entity_id)).fetchone()
            if not entity or entity["status"]!="published":
                db.rollback(); raise ValueError("only published catalog entities can be geofenced")
            db.execute("INSERT INTO geo_entities VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(entity_type,entity_id) DO UPDATE SET latitude=excluded.latitude,longitude=excluded.longitude,radius_m=excluded.radius_m,active=excluded.active,accuracy_policy_m=excluded.accuracy_policy_m,repeat_after_seconds=excluded.repeat_after_seconds,xp_reward=excluded.xp_reward,updated_at=excluded.updated_at",
                       (entity_type, entity_id, lat, lon, radius_m, int(active), None,
                        float(accuracy_policy_m), max(0,int(repeat_after_seconds)), max(0,int(xp_reward)), now))
            self._audit(db,actor_id,"geo.update",entity_type,entity_id,{}, {"lat":lat,"lon":lon,"radius_m":radius_m,"active":bool(active)})
            db.commit()

    def issue_qr(self, entity_type: str, entity_id: str, *, created_by: int, expires_at=None):
        if entity_type not in ENTITY_TYPES: raise ValueError("unsupported entity type")
        if expires_at is not None:
            expires_at=_utc_timestamp(expires_at)
            if expires_at<=_now(): raise ValueError("QR expiry must be in the future")
        token = secrets.token_urlsafe(32); qr_id = _id("qr")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._has_permission(db,int(created_by),"manage_qr",entity_type,entity_id):
                db.rollback(); raise PermissionError("manage_qr permission required")
            if not db.execute("SELECT 1 FROM geo_entities WHERE entity_type=? AND entity_id=? AND active=1",(entity_type,entity_id)).fetchone():
                db.rollback(); raise ValueError("active geofence required")
            db.execute("INSERT INTO qr_tokens VALUES (?,?,?,?,?,?,?,NULL,'active')",
                       (qr_id, entity_type, entity_id, digest, int(created_by), _now(), expires_at))
            self._audit(db,created_by,"qr.issue",entity_type,entity_id,{}, {"qr_id":qr_id,"expires_at":expires_at})
            db.commit()
        return {"qr_id": qr_id, "token": token}

    def revoke_qr(self, qr_id: str, *, actor_id: int, reason: str) -> bool:
        if not reason.strip(): raise ValueError("QR revocation requires reason")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM qr_tokens WHERE qr_id=? AND status='active'",(qr_id,)).fetchone()
            if not row: db.rollback(); return False
            if not self._has_permission(db,int(actor_id),"manage_qr",row["entity_type"],row["entity_id"]):
                db.rollback(); raise PermissionError("manage_qr permission required")
            db.execute("UPDATE qr_tokens SET status='revoked' WHERE qr_id=?",(qr_id,))
            self._audit(db,actor_id,"qr.revoke",row["entity_type"],row["entity_id"],dict(row),{"status":"revoked"},reason)
            db.commit(); return True

    @staticmethod
    def _distance_m(lat1, lon1, lat2, lon2):
        r=6371000.0; p1=math.radians(lat1); p2=math.radians(lat2)
        a=math.sin((p2-p1)/2)**2+math.cos(p1)*math.cos(p2)*math.sin(math.radians(lon2-lon1)/2)**2
        return 2*r*math.asin(math.sqrt(a))

    def record_checkin(self, telegram_id: int, entity_type: str, entity_id: str, *, method: str,
                       idempotency_key: str, lat=None, lon=None, accuracy_m=None, qr_token=None,
                       actor_id=None, requester_id: int, xp_reward=None) -> dict:
        if method not in CHECKIN_METHODS: raise ValueError("invalid check-in method")
        if method in {"gps","qr"} and int(requester_id)!=int(telegram_id): raise PermissionError("check-ins must be user initiated")
        now = _now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users WHERE telegram_id=? AND is_active=1", (int(telegram_id),)).fetchone():
                raise KeyError("active user not found")
            replay=db.execute("SELECT checkin_id,telegram_id,status,reason,distance_m FROM checkins WHERE idempotency_key=?",(idempotency_key,)).fetchone()
            if replay:
                if int(replay["telegram_id"])!=int(telegram_id): db.rollback(); raise PermissionError("idempotency key belongs to another user")
                db.rollback(); return {"checkin_id":replay["checkin_id"],"accepted":replay["status"]=="accepted","reason":replay["reason"],"distance_m":replay["distance_m"],"xp":0,"duplicate":True}
            geo = db.execute("SELECT * FROM geo_entities WHERE entity_type=? AND entity_id=?", (entity_type, entity_id)).fetchone()
            catalog=db.execute("SELECT status FROM catalog_entities WHERE entity_type=? AND entity_id=?",(entity_type,entity_id)).fetchone()
            event_registration=None
            if entity_type=="event":
                event_registration=db.execute("SELECT status FROM event_registrations WHERE event_id=? AND telegram_id=?",(entity_id,int(telegram_id))).fetchone()
            accepted, reason, distance = False, "entity_not_geofenced", None
            source_ref = ""
            coordinates_consented=False
            if not catalog or catalog["status"]!="published":
                reason="entity_not_published"
            elif entity_type=="event" and (not event_registration or event_registration["status"]!="registered"):
                reason="event_registration_required"
            elif not geo or not geo["active"]:
                reason = "entity_inactive_or_missing"
            elif method == "gps":
                consent=db.execute("SELECT consent_geo_at FROM passports WHERE telegram_id=?",(int(telegram_id),)).fetchone()
                if not consent or not consent["consent_geo_at"]:
                    reason="gps_consent_required"
                elif lat is None or lon is None:
                    reason="location_required"
                else:
                    coordinates_consented=True
                    try:
                        user_lat,user_lon=float(lat),float(lon)
                        if not (-90<=user_lat<=90 and -180<=user_lon<=180):
                            reason="invalid_coordinates"
                        elif accuracy_m is not None and float(accuracy_m)>geo["accuracy_policy_m"]:
                            reason="gps_accuracy_low"
                        else:
                            distance=self._distance_m(user_lat,user_lon,geo["latitude"],geo["longitude"])
                            accepted=distance<=geo["radius_m"]
                            reason="accepted" if accepted else "out_of_radius"
                    except (TypeError,ValueError,OverflowError):
                        coordinates_consented=False
                        reason="invalid_coordinates"
            elif method == "qr":
                if not qr_token: reason = "qr_token_required"
                else:
                    digest=hashlib.sha256(qr_token.encode()).hexdigest()
                    qr=db.execute("SELECT * FROM qr_tokens WHERE token_hash=? AND status='active' AND entity_type=? AND entity_id=?",
                                  (digest,entity_type,entity_id)).fetchone()
                    if not qr: reason = "invalid_or_revoked_qr"
                    elif qr["expires_at"] and qr["expires_at"] <= now: reason = "qr_expired"
                    else:
                        accepted=True; reason="accepted"; source_ref=qr["qr_id"]
                        db.execute("UPDATE qr_tokens SET installed_at=COALESCE(installed_at,?) WHERE qr_id=?",(now,qr["qr_id"]))
            else:
                required="manual_checkin"
                if actor_id is None or int(requester_id)!=int(actor_id): reason = "actor_required"
                elif not self._has_permission(db,int(actor_id),required,entity_type,entity_id):
                    reason="actor_not_authorized"
                else: accepted=True; reason="accepted_manual"; source_ref=str(actor_id)
            previous = db.execute("SELECT occurred_at FROM checkins WHERE telegram_id=? AND entity_type=? AND entity_id=? AND status='accepted' ORDER BY occurred_at DESC LIMIT 1",
                                  (int(telegram_id),entity_type,entity_id)).fetchone()
            if accepted and previous and int(geo["repeat_after_seconds"]) == 0:
                accepted=False; reason="already_checked_in"
            elif accepted and previous:
                try:
                    from datetime import datetime
                    old=datetime.strptime(previous["occurred_at"],"%Y-%m-%dT%H:%M:%SZ").timestamp()
                    if time.time()-old < int(geo["repeat_after_seconds"]): accepted=False; reason="repeat_window_active"
                except Exception: pass
            checkin_id=_id("ci"); status="accepted" if accepted else "rejected"
            db.execute("INSERT INTO checkins VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (checkin_id,int(telegram_id),entity_type,entity_id,method,
                 float(lat) if lat is not None and coordinates_consented else None,float(lon) if lon is not None and coordinates_consented else None,
                 round(distance,1) if distance is not None else None,
                 float(accuracy_m) if accuracy_m is not None and coordinates_consented else None,
                 int(actor_id) if actor_id is not None else None,status,reason,now,idempotency_key,source_ref))
            self._analytics(db,telegram_id,"GEO_CHECKIN_ATTEMPT",entity_type,entity_id,result=status,method=method,
                            metadata={"distance_m":round(distance,1) if distance is not None else None,"accuracy_m":accuracy_m,"reason":reason})
            if accepted:
                self._analytics(db,telegram_id,"GEO_CHECKIN_SUCCESS",entity_type,entity_id,result="accepted",method=method)
                if entity_type=="event":
                    db.execute("UPDATE event_registrations SET status='attended',updated_at=?,checkin_id=? WHERE event_id=? AND telegram_id=? AND status='registered'",
                               (now,checkin_id,entity_id,int(telegram_id)))
                    self._qualify_referral_in_transaction(
                        db,int(telegram_id),qualified_event_id=checkin_id,event_type="event_attended",
                        entity_type=entity_type,entity_id=entity_id
                    )
                else:
                    parent_scope_type="";parent_scope_id=""
                    if entity_type=="venue_branch":
                        venue=db.execute("SELECT venue_id FROM venue_branches WHERE branch_id=?",(entity_id,)).fetchone()
                        if venue:
                            parent_scope_type="venue";parent_scope_id=str(venue["venue_id"])
                    self._qualify_referral_in_transaction(
                        db,int(telegram_id),qualified_event_id=checkin_id,event_type="geo_checkin",
                        entity_type=entity_type,entity_id=entity_id,
                        parent_scope_type=parent_scope_type,parent_scope_id=parent_scope_id
                    )
                amount=int(geo["xp_reward"] if xp_reward is None else xp_reward)
                self._award_xp(db,int(telegram_id),source_event_id=f"checkin:{checkin_id}",
                    idempotency_key=f"checkin:{checkin_id}",event_type="geo_checkin",entity_type=entity_type,
                    entity_id=entity_id,amount=amount,metadata={"method":method,"distance_m":distance})
            else:
                self._analytics(db,telegram_id,"GEO_CHECKIN_REJECTED",entity_type,entity_id,result=reason,method=method)
            db.commit()
            return {"checkin_id":checkin_id,"accepted":accepted,"reason":reason,"distance_m":round(distance,1) if distance is not None else None,"xp":int(geo["xp_reward"] if accepted and xp_reward is None else xp_reward or 0) if accepted else 0}

    @staticmethod
    def _award_xp(db, uid, *, source_event_id, idempotency_key, event_type, entity_type="", entity_id="", amount, metadata=None):
        if not amount: return False
        ledger_id=_id("xp")
        cur=db.execute("INSERT OR IGNORE INTO xp_ledger VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
            (ledger_id,source_event_id,idempotency_key,int(uid),event_type,entity_type,entity_id,int(amount),"issued",_now(),_json(metadata)))
        if cur.rowcount:
            db.execute("UPDATE passports SET xp_balance=xp_balance+?,updated_at=? WHERE telegram_id=?",
                       (int(amount),_now(),int(uid)))
            db.execute("INSERT INTO analytics_events VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (_id("evt"),_now(),str(uid),"XP_ISSUED",entity_type,entity_id,"",None,"issued","",_json({"amount":amount,"source_event_id":source_event_id})))
            return True
        return False

    def adjust_xp(self, telegram_id: int, amount: int, *, source_event_id: str, idempotency_key: str,
                  actor_id: int, reason: str, event_type="admin_adjustment", reverses_ledger_id=None) -> bool:
        if not reason.strip(): raise ValueError("XP adjustment requires a reason")
        if int(amount)<0 and not reverses_ledger_id: raise ValueError("negative XP corrections must reference the source ledger entry")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._has_permission(db,int(actor_id),"issue_reward"):
                db.rollback(); raise PermissionError("issue_reward permission required")
            before=db.execute("SELECT xp_balance FROM passports WHERE telegram_id=?",(int(telegram_id),)).fetchone()
            if not before: raise KeyError("passport not found")
            if int(before[0])+int(amount)<0: raise ValueError("XP balance cannot become negative")
            if int(amount)<0:
                source=db.execute("SELECT telegram_id,amount,status FROM xp_ledger WHERE ledger_id=?",(reverses_ledger_id,)).fetchone()
                already=db.execute("SELECT COALESCE(sum(-amount),0) FROM xp_ledger WHERE reverses_ledger_id=? AND status='issued'",(reverses_ledger_id,)).fetchone()[0]
                if not source or int(source["telegram_id"])!=int(telegram_id) or source["status"]!="issued" or source["amount"]<=0 or int(already)+abs(int(amount))>int(source["amount"]):
                    db.rollback(); raise ValueError("invalid or overdrawn source ledger entry")
            issued=self._award_xp(db,int(telegram_id),source_event_id=source_event_id,idempotency_key=idempotency_key,
                event_type=event_type,amount=int(amount),metadata={"actor_id":actor_id,"reason":reason})
            if int(amount)<0 and issued:
                db.execute("UPDATE xp_ledger SET reverses_ledger_id=? WHERE source_event_id=?",(reverses_ledger_id,source_event_id))
            if issued: self._audit(db,actor_id,"xp.adjust","passport",str(telegram_id),{"xp_balance":before[0]},
                                   {"delta":int(amount)},reason)
            db.commit(); return issued

    def _qualify_referral_in_transaction(self, db, invitee_id: int, *, qualified_event_id: str,
                                          event_type: str, entity_type: str, entity_id: str,
                                          parent_scope_type="", parent_scope_id="") -> bool:
        row=db.execute("SELECT a.*,c.qualification_event,c.inviter_xp,c.invitee_xp,c.campaign_id,c.scope_type,c.scope_id FROM referral_attributions a JOIN campaigns c USING(campaign_id) WHERE a.invitee_id=?",(int(invitee_id),)).fetchone()
        if not row or row["status"] in {"qualified","reward_pending","reward_issued","rejected"} or row["qualification_event"]!=event_type:
            return False
        scope_type=str(row["scope_type"]);scope_id=str(row["scope_id"])
        matches=(scope_type=="global"
            or (scope_type==str(entity_type) and scope_id==str(entity_id))
            or (parent_scope_type and scope_type==str(parent_scope_type) and scope_id==str(parent_scope_id)))
        if not matches:
            return False
        src=f"referral:{row['campaign_id']}:{invitee_id}:{qualified_event_id}"
        # XP stays canonical in the main Telegram Passport JSON. Store only
        # the evidence and a pending reward; the main-bot bridge applies both
        # sides with per-beneficiary idempotency before marking this issued.
        final_status = "reward_pending" if int(row["inviter_xp"]) or int(row["invitee_xp"]) else "qualified"
        db.execute("UPDATE referral_attributions SET status=?,qualified_event_id=?,qualified_at=?,inviter_reward_source=?,invitee_reward_source=? WHERE invitee_id=?",
                   (final_status,qualified_event_id,_now(),src+":inviter",src+":invitee",int(invitee_id)))
        self._analytics(db,invitee_id,"REFERRAL_QUALIFIED",row["scope_type"],row["scope_id"],campaign_id=row["campaign_id"],result=final_status,metadata={"qualified_event_id":qualified_event_id})
        return True

    def create_contribution(self, telegram_id: int, entity_type: str, entity_id: str, kind: str, *,
                            text="", telegram_file_id="", photo_url="", consent_public=False):
        if kind not in CONTRIBUTION_TYPES: raise ValueError("unsupported contribution type")
        if entity_type not in ENTITY_TYPES or not str(entity_id).strip(): raise ValueError("invalid contribution scope")
        if not (text.strip() or telegram_file_id or photo_url): raise ValueError("empty contribution")
        cid=_id("contrib"); now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if kind not in {"place_suggestion","route_suggestion"}:
                entity=db.execute("SELECT status FROM catalog_entities WHERE entity_type=? AND entity_id=?",(entity_type,entity_id)).fetchone()
                if not entity or entity["status"]!="published":
                    db.rollback(); raise ValueError("contribution target must be a published entity")
            if not db.execute("SELECT 1 FROM users WHERE telegram_id=? AND is_active=1",(int(telegram_id),)).fetchone():
                db.rollback(); raise KeyError("active user not found")
            if consent_public:
                consent=db.execute("SELECT consent_public_content_at FROM passports WHERE telegram_id=?",(int(telegram_id),)).fetchone()
                if not consent or not consent["consent_public_content_at"]:
                    db.rollback(); raise PermissionError("explicit public-content consent required")
            db.execute("INSERT INTO contributions VALUES (?,?,?,?,?,?,?,?,?,'pending',?,NULL,NULL,'',0)",
                (cid,int(telegram_id),entity_type,entity_id,kind,text.strip(),telegram_file_id,photo_url,int(bool(consent_public)),now))
            self._analytics(db,telegram_id,"CONTRIBUTION_SUBMITTED",entity_type,entity_id,result="pending",metadata={"type":kind,"consent_public":bool(consent_public)})
            db.commit()
        return cid

    def moderate_contribution(self, contribution_id: str, *, moderator_id: int, approve: bool,
                              reason="", xp_reward=0):
        if int(xp_reward)<0: raise ValueError("moderation reward cannot be negative")
        now=_now(); state="approved" if approve else "rejected"
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM contributions WHERE contribution_id=? AND moderation_status='pending'",(contribution_id,)).fetchone()
            if not row: db.rollback(); return None
            if not self._has_permission(db,int(moderator_id),"moderate",row["entity_type"],row["entity_id"]):
                db.rollback(); raise PermissionError("moderate permission required for this entity")
            if approve and int(xp_reward)>0 and not self._has_permission(db,int(moderator_id),"issue_reward"):
                db.rollback(); raise PermissionError("issue_reward permission required for moderation XP")
            before=dict(row); public=int(bool(approve and row["consent_public"]))
            db.execute("UPDATE contributions SET moderation_status=?,moderator_id=?,moderated_at=?,moderation_reason=?,public=? WHERE contribution_id=?",
                (state,int(moderator_id),now,reason.strip(),public,contribution_id))
            self._analytics(db,moderator_id,"CONTRIBUTION_"+state.upper(),row["entity_type"],row["entity_id"],result=state,metadata={"contribution_id":contribution_id,"author_id":row["telegram_id"]})
            self._audit(db,moderator_id,"contribution.moderate","contribution",contribution_id,before,
                        {"moderation_status":state,"public":bool(public)},reason)
            if approve and int(xp_reward):
                self._award_xp(db,row["telegram_id"],source_event_id=f"contribution:{contribution_id}",
                    idempotency_key=f"contribution:{contribution_id}",event_type="approved_contribution",
                    entity_type=row["entity_type"],entity_id=row["entity_id"],amount=int(xp_reward),
                    metadata={"moderator_id":moderator_id,"type":row["contribution_type"]})
            if approve:
                parent_scope_type="";parent_scope_id=""
                if row["entity_type"]=="venue_branch":
                    venue=db.execute("SELECT venue_id FROM venue_branches WHERE branch_id=?",(row["entity_id"],)).fetchone()
                    if venue:
                        parent_scope_type="venue";parent_scope_id=str(venue["venue_id"])
                self._qualify_referral_in_transaction(
                    db,int(row["telegram_id"]),qualified_event_id=contribution_id,
                    event_type="approved_contribution",entity_type=row["entity_type"],
                    entity_id=row["entity_id"],parent_scope_type=parent_scope_type,
                    parent_scope_id=parent_scope_id
                )
            db.commit()
            return dict(row)|{"moderation_status":state,"public":bool(public),"moderator_id":int(moderator_id),"moderated_at":now}

    def list_contributions(self, *, viewer_id:int, status="pending", entity_type=None, entity_id=None, limit=50):
        if bool(entity_type)!=bool(entity_id): raise ValueError("both entity_type and entity_id are required for scoped moderation")
        sql="SELECT * FROM contributions WHERE moderation_status=?"; args=[status]
        if entity_type: sql+=" AND entity_type=?"; args.append(entity_type)
        if entity_id: sql+=" AND entity_id=?"; args.append(entity_id)
        sql+=" ORDER BY created_at LIMIT ?"; args.append(max(1,min(200,int(limit))))
        with self._db() as db:
            if entity_type:
                permitted=self._has_permission(db,int(viewer_id),"moderate",entity_type,entity_id)
            else:
                permitted=self._has_permission(db,int(viewer_id),"moderate")
            if not permitted: raise PermissionError("moderate permission required for requested list scope")
            return [dict(r) for r in db.execute(sql,args)]

    def public_contributions(self, entity_type, entity_id, limit=20):
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT contribution_id,contribution_type,text_content,telegram_file_id,photo_url,created_at FROM contributions WHERE entity_type=? AND entity_id=? AND public=1 AND moderation_status='approved' ORDER BY moderated_at DESC LIMIT ?",
                (entity_type,entity_id,max(1,min(100,int(limit)))))]

    def create_campaign(self, *, owner_id: int, kind: str, scope_type: str, scope_id="",
                        code: str, starts_at: str, ends_at: str, qualification_event: str,
                        inviter_xp=0, invitee_xp=0, max_uses=None, rules=None):
        starts_at=_utc_timestamp(starts_at);ends_at=_utc_timestamp(ends_at)
        if starts_at >= ends_at: raise ValueError("campaign end must follow start")
        if not code.strip() or len(code)>128: raise ValueError("campaign code is required and must be <=128 characters")
        if int(inviter_xp)<0 or int(invitee_xp)<0: raise ValueError("referral XP cannot be negative")
        if max_uses is not None and int(max_uses)<1: raise ValueError("campaign max_uses must be positive")
        if kind not in {"general","event","creator","partner"}: raise ValueError("invalid campaign type")
        if qualification_event not in {"geo_checkin","event_attended","approved_contribution"}: raise ValueError("unsupported referral qualification event")
        cid=_id("camp")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            required_role={"creator":{"verified_creator","campaign_partner"},"partner":{"partner_manager","venue_manager"},"event":{"organizer","admin","owner"},"general":{"admin","owner"}}[kind]
            if not self._has_role(db,int(owner_id),required_role,scope_type,scope_id) and not self._has_permission(db,int(owner_id),"manage_roles"):
                db.rollback(); raise PermissionError("campaign owner role/scope required")
            if (int(inviter_xp) > 0 or int(invitee_xp) > 0) and not self._has_permission(
                db, int(owner_id), "issue_reward", scope_type, str(scope_id)
            ):
                db.rollback(); raise PermissionError("issue_reward permission required for XP-bearing campaigns")
            values=(cid,int(owner_id),kind,scope_type,str(scope_id),code,starts_at,ends_at,max_uses,
                    qualification_event,int(inviter_xp),int(invitee_xp),"active",_json(rules),_now())
            db.execute("INSERT INTO campaigns VALUES (?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?)",values)
            self._audit(db,owner_id,"campaign.create","campaign",cid,{},
                        {"kind":kind,"scope_type":scope_type,"scope_id":str(scope_id),"code":code,
                         "qualification_event":qualification_event,"inviter_xp":int(inviter_xp),"invitee_xp":int(invitee_xp)})
            db.commit()
        return cid

    def attribute_referral(self, invitee_id: int, inviter_id: int, code: str, *, actor_id: int):
        now=_now()
        if int(actor_id)!=int(invitee_id): raise PermissionError("invitee identity must come from validated user auth")
        if int(invitee_id)==int(inviter_id): raise ValueError("self-referral is prohibited")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            campaign=db.execute("SELECT * FROM campaigns WHERE code=? AND status='active' AND starts_at<=? AND ends_at>?",(code,now,now)).fetchone()
            if not campaign: db.rollback(); return False
            if int(campaign["owner_id"])!=int(inviter_id): db.rollback(); raise PermissionError("inviter must own the campaign code")
            if not db.execute("SELECT 1 FROM users WHERE telegram_id=?",(int(invitee_id),)).fetchone() or not db.execute("SELECT 1 FROM users WHERE telegram_id=?",(int(inviter_id),)).fetchone(): raise KeyError("both users must be registered")
            existing=db.execute("SELECT 1 FROM referral_attributions WHERE invitee_id=?",(int(invitee_id),)).fetchone()
            if existing: db.rollback(); return False
            if campaign["max_uses"] is not None and campaign["uses"]>=campaign["max_uses"]: db.rollback(); return False
            db.execute("INSERT INTO referral_attributions(invitee_id,inviter_id,campaign_id,first_touch_at,status) VALUES(?,?,?,?,'bot_started')",
                       (int(invitee_id),int(inviter_id),campaign["campaign_id"],now))
            db.execute("UPDATE campaigns SET uses=uses+1 WHERE campaign_id=?",(campaign["campaign_id"],))
            self._analytics(db,invitee_id,"REFERRAL_ATTRIBUTED",campaign["scope_type"],campaign["scope_id"],source=code,campaign_id=campaign["campaign_id"],result="bot_started",metadata={"inviter_id":inviter_id})
            db.commit(); return True

    def attribute_referral_by_code(self, invitee_id: int, code: str, *, actor_id: int) -> bool:
        """Bind a validated Telegram user to an active campaign without awarding XP."""
        normalized = str(code or "").strip()
        if not normalized or len(normalized) > 128:
            return False
        if int(actor_id) != int(invitee_id):
            raise PermissionError("invitee identity must come from validated user auth")
        now = _now()
        with self._db() as db:
            campaign = db.execute(
                "SELECT owner_id FROM campaigns WHERE code=? AND status='active' AND starts_at<=? AND ends_at>?",
                (normalized, now, now),
            ).fetchone()
        if not campaign:
            return False
        return self.attribute_referral(
            int(invitee_id), int(campaign["owner_id"]), normalized, actor_id=int(actor_id)
        )

    def qualify_referral(self, invitee_id: int, *, qualified_event_id: str, event_type: str):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            evidence=db.execute("SELECT entity_type,entity_id,source_ref FROM checkins WHERE checkin_id=? AND telegram_id=? AND status='accepted'",
                                (qualified_event_id,int(invitee_id))).fetchone()
            contribution=db.execute("SELECT entity_type,entity_id FROM contributions WHERE contribution_id=? AND telegram_id=? AND moderation_status='approved'",
                                     (qualified_event_id,int(invitee_id))).fetchone()
            expected=("approved_contribution" if contribution else
                      ("event_attended" if evidence and evidence["entity_type"]=="event" else "geo_checkin"))
            if (not evidence and not contribution) or event_type!=expected:
                db.rollback(); return False
            evidence_entity_type=(evidence["entity_type"] if evidence else contribution["entity_type"])
            evidence_entity_id=(evidence["entity_id"] if evidence else contribution["entity_id"])
            parent_scope_type="";parent_scope_id=""
            if evidence and evidence["entity_type"]=="route_point":
                parent_scope_type="route";parent_scope_id=str(evidence["source_ref"] or "")
            elif evidence_entity_type=="venue_branch":
                venue=db.execute("SELECT venue_id FROM venue_branches WHERE branch_id=?",(evidence_entity_id,)).fetchone()
                if venue:
                    parent_scope_type="venue";parent_scope_id=str(venue["venue_id"])
            qualified=self._qualify_referral_in_transaction(
                db,int(invitee_id),qualified_event_id=qualified_event_id,event_type=event_type,
                entity_type=evidence_entity_type,entity_id=evidence_entity_id,
                parent_scope_type=parent_scope_type,parent_scope_id=parent_scope_id
            )
            db.commit(); return qualified

    def record_route_evidence(self, telegram_id:int, route_id:str, point_id:str, *,
                              source_checkin_id:str, actor_id:int) -> dict:
        """Mirror an accepted route-store visit for scoped referral evidence.

        Route XP remains canonical in the main bot/route store. This mirror only
        records accepted, coordinate-free evidence and never issues XP.
        """
        if not source_checkin_id or not route_id or not point_id:
            raise ValueError("route, point and source check-in IDs are required")
        key="route-store:"+str(source_checkin_id)
        now=_now(); checkin_id=_id("ci")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users WHERE telegram_id=? AND is_active=1",(int(telegram_id),)).fetchone():
                db.rollback(); raise KeyError("active user not found")
            prior=db.execute("SELECT checkin_id FROM checkins WHERE idempotency_key=?",(key,)).fetchone()
            if prior:
                db.rollback(); return {"checkin_id":prior["checkin_id"],"duplicate":True,"qualified":False}
            db.execute("INSERT INTO checkins VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (checkin_id,int(telegram_id),"route_point",str(point_id),"gps",
                 None,None,None,None,None,"accepted","accepted",now,key,str(route_id)))
            self._analytics(db,telegram_id,"GEO_CHECKIN_SUCCESS","route_point",str(point_id),
                source="main_route_store",result="accepted",method="gps",
                metadata={"route_id":str(route_id),"source_checkin_id":str(source_checkin_id)})
            qualified=self._qualify_referral_in_transaction(
                db,int(telegram_id),qualified_event_id=checkin_id,event_type="geo_checkin",
                entity_type="route_point",entity_id=str(point_id),
                parent_scope_type="route",parent_scope_id=str(route_id)
            )
            self._audit(db,actor_id,"route.checkin_mirror","route_point",str(point_id),{},
                {"route_id":str(route_id),"telegram_id":telegram_id,
                 "source_checkin_id":str(source_checkin_id),"referral_qualified":bool(qualified)})
            db.commit()
            return {"checkin_id":checkin_id,"duplicate":False,"qualified":bool(qualified)}

    def create_event(self, *, event_id: str, organizer_id: int, type: str, title: str,
                     starts_at: str, ends_at: str, capacity=None, status="draft", **fields):
        if not event_id.strip() or not type.strip() or not title.strip(): raise ValueError("event ID, type and title are required")
        starts_at=_utc_timestamp(starts_at);ends_at=_utc_timestamp(ends_at)
        if starts_at>=ends_at: raise ValueError("event end must follow start")
        if capacity is not None and int(capacity)<1: raise ValueError("capacity must be positive")
        allowed={"description","timezone","venue_entity_type","venue_entity_id","address","latitude","longitude","registration_mode","registration_deadline","checkin_mode","xp_participant","xp_referrer","payload_json"}
        extra=set(fields)-allowed
        if extra: raise ValueError(f"unsupported event fields: {sorted(extra)}")
        registration_mode=fields.get("registration_mode","open")
        if registration_mode not in {"open","request","request_only","closed"}: raise ValueError("invalid registration mode")
        checkin_mode=fields.get("checkin_mode","none")
        if checkin_mode not in {"none","gps","qr","manual","gps_or_qr"}: raise ValueError("invalid check-in mode")
        if int(fields.get("xp_participant",0))<0 or int(fields.get("xp_referrer",0))<0: raise ValueError("event XP cannot be negative")
        if (fields.get("latitude") is None)!=(fields.get("longitude") is None): raise ValueError("event coordinates must be paired")
        if fields.get("latitude") is not None and not (-90<=float(fields["latitude"])<=90 and -180<=float(fields["longitude"])<=180): raise ValueError("event coordinates out of range")
        if fields.get("registration_deadline"): fields["registration_deadline"]=_utc_timestamp(fields["registration_deadline"])
        now=_now(); fields["payload_json"]=_json(fields.get("payload_json"))
        columns=["event_id","type","title","description","starts_at","ends_at","timezone","venue_entity_type","venue_entity_id","address","latitude","longitude","organizer_id","capacity","registration_mode","registration_deadline","checkin_mode","xp_participant","xp_referrer","status","payload_json","created_at","updated_at"]
        defaults={"description":"","timezone":"Europe/Moscow","venue_entity_type":"","venue_entity_id":"","address":"","latitude":None,"longitude":None,"registration_mode":"open","registration_deadline":None,"checkin_mode":"none","xp_participant":0,"xp_referrer":0}
        if status not in {"draft","published","full","cancelled","completed","archived"}: raise ValueError("invalid event status")
        values={"event_id":event_id,"type":type,"title":title,"starts_at":starts_at,"ends_at":ends_at,"organizer_id":int(organizer_id),"capacity":capacity,"status":status,"payload_json":fields.pop("payload_json"),"created_at":now,"updated_at":now}|defaults|fields
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            global_organizer=self._has_role(db,int(organizer_id),{"organizer"},"global","")
            scoped_organizer=self._has_role(db,int(organizer_id),{"organizer"},"event",event_id)
            if not (global_organizer or scoped_organizer or self._has_permission(db,int(organizer_id),"manage_roles")):
                db.rollback(); raise PermissionError("global or event-scoped organizer role required")
            if status=="published" and not self._has_permission(db,int(organizer_id),"publish","event",event_id):
                db.rollback(); raise PermissionError("publish permission required")
            db.execute(f"INSERT INTO events({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",tuple(values[c] for c in columns))
            db.execute("INSERT INTO catalog_entities VALUES ('event',?,?,?, ?,?,?)",(event_id,status,title,_json({"type":type}),now,now))
            if not self._has_permission(db,int(organizer_id),"manage_roles"):
                self.grant_role_in_transaction(
                    db,int(organizer_id),"organizer",int(organizer_id),
                    ["view","edit","publish","manage_registrations","manage_qr","manual_checkin"],
                    "event",event_id,None,"owner of created event"
                )
            self._audit(db,organizer_id,"event.create","event",event_id,{},values)
            db.commit()
        return event_id

    def publish_event(self,event_id: str, *, actor_id: int, status="published", reason=""):
        if status not in {"published","cancelled","archived","completed"}: raise ValueError("invalid event status")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM events WHERE event_id=?",(event_id,)).fetchone()
            if not row: db.rollback(); return False
            if not self._has_permission(db,int(actor_id),"publish","event",event_id) and not self._has_permission(db,int(actor_id),"edit","event",event_id):
                db.rollback(); raise PermissionError("event publish/edit permission required")
            before=dict(row); now=_now()
            db.execute("UPDATE events SET status=?,updated_at=? WHERE event_id=?",(status,now,event_id))
            db.execute("UPDATE catalog_entities SET status=?,updated_at=? WHERE entity_type='event' AND entity_id=?",(status,now,event_id))
            self._audit(db,actor_id,"event.status","event",event_id,before,{"status":status},reason)
            db.commit(); return True

    def register_event(self,event_id: str,telegram_id: int, *, actor_id: int, action="register"):
        if action not in {"register","cancel"}: raise ValueError("invalid registration action")
        now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users WHERE telegram_id=? AND is_active=1",(int(telegram_id),)).fetchone():
                db.rollback(); raise KeyError("active user not found")
            if int(actor_id)!=int(telegram_id) and not self._has_permission(db,int(actor_id),"manage_registrations","event",event_id):
                db.rollback(); raise PermissionError("cannot register or modify another user")
            ev=db.execute("SELECT * FROM events WHERE event_id=?",(event_id,)).fetchone()
            if not ev or ev["status"]!="published": db.rollback(); return {"ok":False,"reason":"event_unavailable"}
            old=db.execute("SELECT status FROM event_registrations WHERE event_id=? AND telegram_id=?",(event_id,int(telegram_id))).fetchone()
            if action=="cancel":
                if not old or old["status"] not in {"registered","requested"}: db.rollback(); return {"ok":False,"reason":"not_registered"}
                db.execute("UPDATE event_registrations SET status='cancelled',updated_at=? WHERE event_id=? AND telegram_id=?",(now,event_id,int(telegram_id)))
                self._audit(db,actor_id,"event.registration_cancel","event",event_id,{"user_id":telegram_id,"status":old["status"]},{"status":"cancelled"})
                db.commit(); return {"ok":True,"status":"cancelled"}
            if old and old["status"] in {"registered","requested","attended"}: db.rollback(); return {"ok":True,"status":old["status"],"duplicate":True}
            if ev["registration_mode"]=="closed": db.rollback(); return {"ok":False,"reason":"registration_closed"}
            if ev["registration_deadline"] and ev["registration_deadline"]<=now: db.rollback(); return {"ok":False,"reason":"registration_closed"}
            count=db.execute("SELECT count(*) FROM event_registrations WHERE event_id=? AND status='registered'",(event_id,)).fetchone()[0]
            if ev["capacity"] is not None and count>=ev["capacity"]: db.rollback(); return {"ok":False,"reason":"event_full"}
            registration_status="requested" if ev["registration_mode"] in {"request","request_only"} else "registered"
            db.execute("INSERT INTO event_registrations VALUES (?,?,?,?,?,NULL) ON CONFLICT(event_id,telegram_id) DO UPDATE SET status=excluded.status,registered_at=excluded.registered_at,updated_at=excluded.updated_at,checkin_id=NULL",
                       (event_id,int(telegram_id),registration_status,now,now))
            self._analytics(db,actor_id,"EVENT_REGISTERED","event",event_id,result=registration_status)
            self._audit(db,actor_id,"event.registration","event",event_id,dict(old) if old else {},
                        {"user_id":telegram_id,"status":registration_status})
            db.commit(); return {"ok":True,"status":registration_status,"duplicate":False}

    def decide_event_registration(self,event_id:str,telegram_id:int,*,actor_id:int,approve:bool,reason=""):
        now=_now(); target="registered" if approve else "cancelled"
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._has_permission(db,int(actor_id),"manage_registrations","event",event_id):
                db.rollback(); raise PermissionError("event registration management permission required")
            if approve:
                event=db.execute("SELECT capacity FROM events WHERE event_id=?",(event_id,)).fetchone()
                count=db.execute("SELECT count(*) FROM event_registrations WHERE event_id=? AND status='registered'",(event_id,)).fetchone()[0]
                if event and event["capacity"] is not None and count>=event["capacity"]:
                    db.rollback(); return False
            cur=db.execute("UPDATE event_registrations SET status=?,updated_at=? WHERE event_id=? AND telegram_id=? AND status='requested'",
                           (target,now,event_id,int(telegram_id)))
            if cur.rowcount: self._audit(db,actor_id,"event.registration_decide","event",event_id,{}, {"user_id":telegram_id,"status":target},reason)
            db.commit(); return cur.rowcount==1

    def mark_no_show(self,event_id: str,telegram_id:int,*,actor_id:int,reason=""):
        now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._has_permission(db,int(actor_id),"manage_registrations","event",event_id):
                db.rollback(); raise PermissionError("event registration management permission required")
            cur=db.execute("UPDATE event_registrations SET status='no_show',updated_at=? WHERE event_id=? AND telegram_id=? AND status='registered'",(now,event_id,int(telegram_id)))
            if cur.rowcount: self._audit(db,actor_id,"event.no_show","event",event_id,{}, {"user_id":telegram_id,"status":"no_show"},reason)
            db.commit(); return cur.rowcount==1

    def event_registrations(self,event_id:str,*,viewer_id:int,status="requested",limit=100):
        if status not in {"requested","registered","attended","no_show","cancelled"}:
            raise ValueError("invalid event registration status")
        with self._db() as db:
            if not self._has_permission(db,int(viewer_id),"manage_registrations","event",event_id):
                raise PermissionError("event registration management permission required")
            size=max(1,min(200,int(limit)))
            return [dict(row) for row in db.execute(
                "SELECT r.event_id,r.telegram_id,r.status,r.registered_at,r.updated_at,r.checkin_id,"
                "u.username,u.display_name FROM event_registrations r JOIN users u USING(telegram_id) "
                "WHERE r.event_id=? AND r.status=? ORDER BY r.registered_at LIMIT ?",
                (event_id,status,size)
            )]

    def manual_event_attendance(self,event_id:str,telegram_id:int,*,actor_id:int,reason:str):
        if not str(reason).strip():
            raise ValueError("manual attendance requires an audit reason")
        now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._has_permission(db,int(actor_id),"manual_checkin","event",event_id):
                db.rollback(); raise PermissionError("manual event attendance permission required")
            event=db.execute("SELECT status FROM events WHERE event_id=?",(event_id,)).fetchone()
            if not event or event["status"]!="published":
                db.rollback(); raise KeyError("published event not found")
            registration=db.execute(
                "SELECT status FROM event_registrations WHERE event_id=? AND telegram_id=?",
                (event_id,int(telegram_id))
            ).fetchone()
            if not registration or registration["status"]!="registered":
                db.rollback(); return False
            now_id=_id("attend")
            db.execute("INSERT INTO checkins VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (now_id,int(telegram_id),"event",event_id,"organizer_confirm",
                 None,None,None,None,int(actor_id),"accepted","organizer_confirmed",now,
                 f"manual-event:{event_id}:{int(telegram_id)}",str(actor_id)))
            self._analytics(db,int(telegram_id),"GEO_CHECKIN_SUCCESS","event",event_id,
                result="accepted",method="organizer_confirm",
                metadata={"actor_id":int(actor_id),"reason":reason[:300]})
            db.execute(
                "UPDATE event_registrations SET status='attended',updated_at=?,checkin_id=? "
                "WHERE event_id=? AND telegram_id=? AND status='registered'",
                (now,now_id,event_id,int(telegram_id))
            )
            self._qualify_referral_in_transaction(
                db,int(telegram_id),qualified_event_id=now_id,event_type="event_attended",
                entity_type="event",entity_id=event_id
            )
            self._audit(db,actor_id,"event.attendance_manual","event",event_id,
                        {"telegram_id":telegram_id,"status":"registered"},
                        {"telegram_id":telegram_id,"status":"attended","checkin_id":now_id},reason)
            self._analytics(db,telegram_id,"EVENT_ATTENDED", "event",event_id,
                            result="attended",method="organizer_confirm",
                            metadata={"actor_id":actor_id,"reason":reason[:300]})
            db.commit(); return True

    def pending_referral_rewards(self, invitee_id:int|None=None, limit=500):
        with self._db() as db:
            size=max(1,min(2000,int(limit)))
            sql=(
                "SELECT a.invitee_id,a.inviter_id,a.campaign_id,a.qualified_event_id,"
                "a.inviter_reward_source,a.invitee_reward_source,c.inviter_xp,c.invitee_xp,"
                "c.scope_type,c.scope_id FROM referral_attributions a "
                "JOIN campaigns c USING(campaign_id) WHERE a.status='reward_pending'"
            )
            params=()
            if invitee_id is not None:
                sql+=" AND a.invitee_id=?"
                params=(int(invitee_id),)
            sql+=" ORDER BY a.qualified_at LIMIT ?"
            params=params+(size,)
            return [dict(row) for row in db.execute(sql,params)]

    def mark_referral_rewards_issued(self, invitee_id:int, qualified_event_id:str, *, actor_id:int):
        now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute(
                "SELECT a.campaign_id,c.scope_type,c.scope_id,a.status "
                "FROM referral_attributions a JOIN campaigns c USING(campaign_id) "
                "WHERE a.invitee_id=? AND a.qualified_event_id=?",
                (int(invitee_id),str(qualified_event_id))
            ).fetchone()
            if not row or row["status"]=="reward_issued":
                db.rollback(); return False
            if row["status"]!="reward_pending":
                db.rollback(); return False
            db.execute(
                "UPDATE referral_attributions SET status='reward_issued' WHERE invitee_id=? AND qualified_event_id=?",
                (int(invitee_id),str(qualified_event_id))
            )
            self._analytics(db,int(invitee_id),"REFERRAL_REWARD_ISSUED",row["scope_type"],row["scope_id"],
                            campaign_id=row["campaign_id"],result="reward_issued",
                            metadata={"qualified_event_id":str(qualified_event_id)})
            self._audit(db,actor_id,"referral.reward_issued","referral",str(invitee_id),
                        {"status":"reward_pending"},{"status":"reward_issued"},
                        "Canonical Passport XP rewards persisted")
            db.commit(); return True

    def create_creator_application(self,telegram_id:int,*,brand_name="",links=(),topics=(),city="",contact="",consent=False):
        if not consent: raise ValueError("creator application requires privacy consent")
        links=list(links);topics=list(topics)
        if len(links)>10 or len(topics)>20 or len(str(contact))>120: raise ValueError("creator application field limit exceeded")
        app=_id("creator");now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users WHERE telegram_id=? AND is_active=1",(int(telegram_id),)).fetchone():
                db.rollback(); raise KeyError("active user not found")
            if db.execute("SELECT 1 FROM creator_applications WHERE telegram_id=? AND status='applicant'",(int(telegram_id),)).fetchone():
                db.rollback(); raise ValueError("an application is already pending")
            db.execute("INSERT INTO creator_applications VALUES (?,?,?,?,?,?,?,?,'applicant',?,NULL,NULL,'')",
                (app,int(telegram_id),brand_name,_json(list(links)),_json(list(topics)),city,contact,1,now))
            self._audit(db,telegram_id,"creator.application_submit","creator_application",app,{},
                        {"brand_name":brand_name,"city":city,"topics":list(topics),"consent":True})
            db.commit()
        return app

    def list_creator_applications(self,*,viewer_id:int,status="applicant",limit=50):
        with self._db() as db:
            if not self._has_permission(db,int(viewer_id),"moderate"):
                raise PermissionError("moderate permission required")
            return [dict(r) for r in db.execute("SELECT application_id,telegram_id,brand_name,links_json,topics_json,city,contact,consent,created_at,status FROM creator_applications WHERE status=? ORDER BY created_at LIMIT ?",
                (status,max(1,min(100,int(limit))))) ]

    def review_creator_application(self,application_id:str,*,reviewer_id:int,status:str,reason=""):
        if status not in {"verified_creator","campaign_partner","suspended","rejected"}: raise ValueError("invalid creator status")
        now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._has_permission(db,int(reviewer_id),"moderate"):
                db.rollback(); raise PermissionError("moderate permission required")
            row=db.execute("SELECT * FROM creator_applications WHERE application_id=? AND status='applicant'",(application_id,)).fetchone()
            if not row: db.rollback(); return None
            before=dict(row)
            db.execute("UPDATE creator_applications SET status=?,reviewer_id=?,reviewed_at=?,review_reason=? WHERE application_id=?",
                       (status,int(reviewer_id),now,reason.strip(),application_id))
            if status in {"verified_creator","campaign_partner"}:
                perms=["view","create"]
                self.grant_role_in_transaction(db,row["telegram_id"],status,reviewer_id,perms,"global","",None,reason or "creator application approved")
            self._audit(db,reviewer_id,"creator.application_review","creator_application",application_id,before,{"status":status},reason)
            db.commit(); return dict(row)|{"status":status,"reviewer_id":reviewer_id,"reviewed_at":now}

    @staticmethod
    def grant_role_in_transaction(db,subject,role,granted_by,permissions,scope_type,scope_id,expires_at,reason):
        grant=_id("role")
        db.execute("INSERT INTO roles VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
            (grant,int(subject),role,scope_type,str(scope_id),_json(sorted(set(permissions))),int(granted_by),reason,_now(),expires_at))
        return grant

    def create_venue(self,venue_id:str,brand_id:str,owner_id:int,title:str,*,actor_id:int,verified=False,status="draft"):
        if status not in {"draft","published","archived"}: raise ValueError("invalid venue status")
        if verified and not self.authorize(actor_id,"publish"): raise PermissionError("only a publisher may verify a venue")
        now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users WHERE telegram_id=?",(int(owner_id),)).fetchone(): db.rollback(); raise KeyError("venue owner is not registered")
            if int(actor_id)!=int(owner_id) and not self._has_permission(db,int(actor_id),"create"):
                db.rollback(); raise PermissionError("venue create permission required")
            if status=="published" and not self._has_permission(db,int(actor_id),"publish","venue",venue_id): db.rollback(); raise PermissionError("venue publish permission required")
            values=(venue_id,brand_id,int(owner_id),title,int(verified),status,now,now)
            db.execute("INSERT INTO venues VALUES (?,?,?,?,?,?,?,?)",values)
            # A user who submits a venue draft receives management rights only
            # over that newly-created venue. Publishing/verification remains a
            # separate permission and is deliberately not included.
            grant_id=self.grant_role_in_transaction(
                db,int(owner_id),"venue_manager",int(actor_id),
                ["view","create","edit","manage_privileges","manage_qr"],
                "venue",venue_id,None,"owner workspace for submitted venue"
            )
            self._audit(db,actor_id,"role.grant","role",grant_id,{},
                        {"subject_id":owner_id,"role":"venue_manager","scope_type":"venue","scope_id":venue_id})
            self._audit(db,actor_id,"venue.create","venue",venue_id,{},
                        {"brand_id":brand_id,"owner_id":owner_id,"title":title,"verified":bool(verified),"status":status})
            db.commit()

    def create_branch(self,branch_id:str,venue_id:str,title:str,*,actor_id:int,address="",lat=None,lon=None,hours=None,contacts=None,status="draft"):
        if (lat is None)!=(lon is None): raise ValueError("latitude and longitude must be provided together")
        if lat is not None and not (-90<=float(lat)<=90 and -180<=float(lon)<=180): raise ValueError("coordinates out of range")
        if status not in {"draft","published","archived"}: raise ValueError("invalid branch status")
        now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            venue=db.execute("SELECT owner_id FROM venues WHERE venue_id=?",(venue_id,)).fetchone()
            if not venue: db.rollback(); raise KeyError("venue not found")
            if int(actor_id)!=int(venue["owner_id"]) and not self._has_permission(db,int(actor_id),"edit","venue",venue_id):
                db.rollback(); raise PermissionError("branch is outside caller scope")
            if status=="published" and not self._has_permission(db,int(actor_id),"publish","venue",venue_id):
                db.rollback(); raise PermissionError("publish permission required for branch")
            db.execute("INSERT INTO venue_branches VALUES (?,?,?,?,?,?,?,?,?,?,?)",(branch_id,venue_id,title,address,lat,lon,_json(hours),_json(contacts),status,now,now))
            self._audit(db,actor_id,"venue.branch_create","venue",venue_id,{},
                        {"branch_id":branch_id,"title":title,"status":status})
            db.commit()

    def set_venue_status(self, venue_id:str, *, actor_id:int, status:str, verified:bool, reason=""):
        if status not in {"draft","published","archived"}: raise ValueError("invalid venue status")
        if verified and status!="published": raise ValueError("verified venue must be published")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM venues WHERE venue_id=?",(venue_id,)).fetchone()
            if not row: db.rollback(); raise KeyError("venue not found")
            if not self._has_permission(db,int(actor_id),"publish","venue",venue_id):
                db.rollback(); raise PermissionError("venue publish permission required")
            before=dict(row)
            db.execute("UPDATE venues SET status=?,verified=?,updated_at=? WHERE venue_id=?",
                       (status,int(bool(verified)),_now(),venue_id))
            self._audit(db,actor_id,"venue.review","venue",venue_id,before,
                        {"status":status,"verified":bool(verified)},reason)
            db.commit()
        return {"venue_id":venue_id,"status":status,"verified":bool(verified)}

    def set_branch_status(self, branch_id:str, *, actor_id:int, status:str, reason=""):
        if status not in {"draft","published","archived"}: raise ValueError("invalid branch status")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM venue_branches WHERE branch_id=?",(branch_id,)).fetchone()
            if not row: db.rollback(); raise KeyError("branch not found")
            venue_id=str(row["venue_id"])
            if not self._has_permission(db,int(actor_id),"publish","venue",venue_id):
                db.rollback(); raise PermissionError("venue publish permission required for branch")
            before=dict(row)
            db.execute("UPDATE venue_branches SET status=?,updated_at=? WHERE branch_id=?",
                       (status,_now(),branch_id))
            self._audit(db,actor_id,"venue.branch_review","venue",venue_id,before,
                        {"branch_id":branch_id,"status":status},reason)
            db.commit()
        return {"branch_id":branch_id,"status":status}

    def create_privilege(self,privilege_id:str,partner_id:str,title:str,benefit_type:str,benefit_value:str,*,actor_id:int,starts_at:str,ends_at:str,branch_ids=(),weekdays=(),exclusions=(),max_uses=None):
        starts_at=_utc_timestamp(starts_at);ends_at=_utc_timestamp(ends_at)
        if starts_at>=ends_at: raise ValueError("privilege end must follow start")
        if benefit_type not in {"percent","fixed","offer","other"}: raise ValueError("invalid benefit type")
        try: normalized_weekdays=sorted({int(day) for day in weekdays})
        except (TypeError,ValueError) as exc: raise ValueError("weekdays must be integers 0..6") from exc
        if any(day<0 or day>6 for day in normalized_weekdays): raise ValueError("weekdays must be integers 0..6")
        normalized_exclusions=[]
        for day in exclusions:
            try: normalized_exclusions.append(datetime.fromisoformat(str(day)).date().isoformat())
            except ValueError as exc: raise ValueError("exclusions must be ISO date strings") from exc
        if max_uses is not None and int(max_uses)<1: raise ValueError("max_uses must be positive")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._has_permission(db,int(actor_id),"manage_privileges","venue",partner_id):
                db.rollback(); raise PermissionError("partner privilege management permission required")
            values=(privilege_id,partner_id,title,benefit_type,str(benefit_value),starts_at,ends_at,_json(normalized_weekdays),_json(normalized_exclusions),_json(list(branch_ids)),max_uses,_now())
            db.execute("INSERT INTO privileges VALUES (?,?,?,?,?,?,?,?,?,?,?,0,'active',?)",values)
            self._audit(db,actor_id,"privilege.create","venue",partner_id,{},
                        {"privilege_id":privilege_id,"title":title,"benefit_type":benefit_type,"max_uses":max_uses})
            db.commit()

    def redeem_privilege(self,privilege_id:str,branch_id:str,telegram_id:int,*,method:str,idempotency_key:str,actor_id=None):
        now=_now()
        if method!="employee_confirm": raise ValueError("privilege redemption requires an authenticated employee confirmation")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users WHERE telegram_id=? AND is_active=1",(int(telegram_id),)).fetchone(): db.rollback(); raise KeyError("active user not found")
            prior=db.execute("SELECT redemption_id,telegram_id,privilege_id,branch_id FROM privilege_redemptions WHERE idempotency_key=?",(idempotency_key,)).fetchone()
            if prior:
                if int(prior["telegram_id"])!=int(telegram_id): db.rollback(); raise PermissionError("idempotency key belongs to another user")
                if prior["privilege_id"]!=privilege_id or prior["branch_id"]!=branch_id: db.rollback(); raise ValueError("idempotency key reused for a different redemption")
                db.rollback(); return {"ok":True,"duplicate":True,"redemption_id":prior["redemption_id"]}
            passport=db.execute("SELECT citycode_status,member_until FROM passports WHERE telegram_id=?",(int(telegram_id),)).fetchone()
            if not passport or passport["citycode_status"]!="MEMBER" or not passport["member_until"] or passport["member_until"]<=now:
                db.rollback(); return {"ok":False,"reason":"active_membership_required"}
            p=db.execute("SELECT * FROM privileges WHERE privilege_id=? AND status='active' AND starts_at<=? AND ends_at>?",(privilege_id,now,now)).fetchone()
            if not p: db.rollback(); return {"ok":False,"reason":"privilege_unavailable"}
            today=datetime.now(timezone.utc).date().isoformat()
            weekdays=json.loads(p["weekdays_json"]);exclusions=json.loads(p["exclusions_json"])
            if today in exclusions: db.rollback(); return {"ok":False,"reason":"excluded_date"}
            if weekdays and datetime.now(timezone.utc).weekday() not in {int(day) for day in weekdays}:
                db.rollback(); return {"ok":False,"reason":"not_available_today"}
            if p["max_uses"] is not None and p["uses"]>=p["max_uses"]: db.rollback(); return {"ok":False,"reason":"limit_reached"}
            branch=db.execute(
                "SELECT 1 FROM venue_branches b JOIN venues v ON v.venue_id=b.venue_id "
                "WHERE b.branch_id=? AND b.venue_id=? AND b.status='published' "
                "AND v.status='published' AND v.verified=1",
                (branch_id,p["partner_id"])
            ).fetchone()
            if not branch: db.rollback(); return {"ok":False,"reason":"branch_not_authorized"}
            permitted=json.loads(p["branch_ids_json"])
            if permitted and branch_id not in permitted: db.rollback(); return {"ok":False,"reason":"branch_not_in_scope"}
            if method=="employee_confirm" and (actor_id is None or not self._has_permission(db,int(actor_id),"manage_privileges","venue",p["partner_id"])):
                db.rollback(); raise PermissionError("partner-scoped privilege permission required")
            rid=_id("redeem")
            try: db.execute("INSERT INTO privilege_redemptions VALUES (?,?,?,?,?,?,?,?)",(rid,privilege_id,branch_id,int(telegram_id),method,actor_id,now,idempotency_key))
            except sqlite3.IntegrityError: db.rollback(); return {"ok":True,"duplicate":True}
            db.execute("UPDATE privileges SET uses=uses+1 WHERE privilege_id=?",(privilege_id,))
            self._audit(db,actor_id if actor_id is not None else telegram_id,"privilege.redeem","venue",p["partner_id"],{},
                        {"redemption_id":rid,"privilege_id":privilege_id,"branch_id":branch_id,"telegram_id":telegram_id})
            db.commit(); return {"ok":True,"duplicate":False,"redemption_id":rid}

    def user_roles(self,telegram_id:int):
        now=_now()
        with self._db() as db:
            return [dict(r)|{"permissions":json.loads(r["permissions_json"])} for r in db.execute(
                "SELECT role,scope_type,scope_id,permissions_json,expires_at FROM roles WHERE telegram_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?) ORDER BY role,scope_type,scope_id",
                (int(telegram_id),now))]

    def user_contributions(self,telegram_id:int,limit=50):
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT contribution_id,entity_type,entity_id,contribution_type,text_content,moderation_status,public,created_at,moderated_at FROM contributions WHERE telegram_id=? ORDER BY created_at DESC LIMIT ?",
                (int(telegram_id),max(1,min(200,int(limit))))) ]

    def published_events(self,telegram_id:int,limit=50):
        now=_now()
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT e.event_id,e.type,e.title,e.description,e.starts_at,e.ends_at,e.timezone,e.address,e.capacity,e.registration_mode,e.registration_deadline,e.checkin_mode,e.status,(SELECT count(*) FROM event_registrations r WHERE r.event_id=e.event_id AND r.status='registered') registered_count,(SELECT status FROM event_registrations r WHERE r.event_id=e.event_id AND r.telegram_id=?) my_registration FROM events e WHERE e.status='published' AND e.ends_at>=? ORDER BY e.starts_at LIMIT ?",
                (int(telegram_id),now,max(1,min(100,int(limit))))) ]

    def referral_summary(self,telegram_id:int):
        with self._db() as db:
            row=db.execute("SELECT status,count(*) count FROM referral_attributions WHERE inviter_id=? GROUP BY status",(int(telegram_id),)).fetchall()
            return {r["status"]:r["count"] for r in row}

    def public_venues(self,limit=100):
        with self._db() as db:
            rows=db.execute("SELECT venue_id,brand_id,title,verified FROM venues WHERE status='published' AND verified=1 ORDER BY title LIMIT ?",(max(1,min(200,int(limit))),)).fetchall()
            result=[]
            for row in rows:
                item=dict(row)
                item["branches"]=[dict(branch) for branch in db.execute("SELECT branch_id,title,address,latitude,longitude,hours_json,contacts_json FROM venue_branches WHERE venue_id=? AND status='published' ORDER BY title",(row["venue_id"],))]
                result.append(item)
            return result

    def active_privileges(self,limit=100):
        now=_now()
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT p.privilege_id,p.partner_id,v.title partner_title,p.title,p.benefit_type,p.benefit_value,p.starts_at,p.ends_at,p.weekdays_json,p.exclusions_json,p.branch_ids_json FROM privileges p JOIN venues v ON v.venue_id=p.partner_id WHERE p.status='active' AND v.status='published' AND v.verified=1 AND p.starts_at<=? AND p.ends_at>? ORDER BY p.ends_at LIMIT ?",
                (now,now,max(1,min(200,int(limit))))) ]

    def owned_campaigns(self,telegram_id:int):
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT campaign_id,kind,scope_type,scope_id,code,starts_at,ends_at,qualification_event,inviter_xp,invitee_xp,status,uses FROM campaigns WHERE owner_id=? AND status='active' ORDER BY starts_at DESC LIMIT 100",(int(telegram_id),))]

    def workspace_summary(self,viewer_id:int):
        with self._db() as db:
            scopes=db.execute("SELECT DISTINCT scope_type,scope_id FROM roles WHERE telegram_id=? AND revoked_at IS NULL AND role IN ('venue_manager','partner_manager','organizer') AND (expires_at IS NULL OR expires_at>?)",(int(viewer_id),_now())).fetchall()
            if not scopes and not self._has_role(db,int(viewer_id),{"owner","admin"}):raise PermissionError("workspace role required")
            result=[]
            for scope in scopes:
                if scope["scope_type"]=="venue":
                    for row in db.execute("SELECT venue_id,title,status,verified FROM venues WHERE venue_id=?",(scope["scope_id"],)):
                        venue=dict(row)
                        venue["branches"]=[dict(branch) for branch in db.execute(
                            "SELECT branch_id,title,address,latitude,longitude,status FROM venue_branches WHERE venue_id=? ORDER BY title",
                            (scope["scope_id"],)
                        )]
                        result.append(venue)
                elif scope["scope_type"]=="event":
                    result.extend([dict(r) for r in db.execute("SELECT event_id,title,status,starts_at,ends_at,latitude,longitude,checkin_mode FROM events WHERE event_id=?",(scope["scope_id"],))])
            if self._has_role(db,int(viewer_id),{"owner","admin"}):
                result.append({"admin":True})
                for row in db.execute("SELECT venue_id,title,status,verified FROM venues ORDER BY updated_at DESC LIMIT 200"):
                    venue=dict(row)
                    venue["branches"]=[dict(branch) for branch in db.execute(
                        "SELECT branch_id,title,address,latitude,longitude,status FROM venue_branches WHERE venue_id=? ORDER BY title",
                        (venue["venue_id"],)
                    )]
                    result.append(venue)
                result.extend([dict(r) for r in db.execute("SELECT event_id,title,status,starts_at,ends_at,latitude,longitude,checkin_mode FROM events ORDER BY starts_at DESC LIMIT 100")])
            return result

    def venue_review_queue(self,viewer_id:int,limit=100):
        with self._db() as db:
            if not self._has_permission(db,int(viewer_id),"publish"):
                raise PermissionError("global publish permission required")
            size=max(1,min(200,int(limit)))
            venues=[dict(row) for row in db.execute(
                "SELECT venue_id,brand_id,owner_id,title,verified,status,created_at FROM venues WHERE status='draft' ORDER BY created_at LIMIT ?",
                (size,)
            )]
            branches=[dict(row) for row in db.execute(
                "SELECT branch_id,venue_id,title,address,latitude,longitude,status,created_at FROM venue_branches WHERE status='draft' ORDER BY created_at LIMIT ?",
                (size,)
            )]
            return {"venues":venues,"branches":branches}

    def managed_roles(self,viewer_id:int,limit=200):
        """List only active role grants inside the caller's manage_roles scope."""
        size=max(1,min(500,int(limit)))
        with self._db() as db:
            now=_now()
            scopes=[dict(r) for r in db.execute(
                "SELECT scope_type,scope_id FROM roles WHERE telegram_id=? AND revoked_at IS NULL "
                "AND (expires_at IS NULL OR expires_at>?) AND instr(permissions_json,'manage_roles')>0",
                (int(viewer_id),now)
            )]
            if not scopes:
                raise PermissionError("manage_roles permission required")
            global_scope=any(r["scope_type"]=="global" for r in scopes)
            rows=db.execute(
                "SELECT r.grant_id,r.telegram_id,r.role,r.scope_type,r.scope_id,r.permissions_json,"
                "r.granted_by,r.reason,r.granted_at,r.expires_at,u.username,u.display_name "
                "FROM roles r JOIN users u ON u.telegram_id=r.telegram_id "
                "WHERE r.revoked_at IS NULL AND (r.expires_at IS NULL OR r.expires_at>?) "
                "ORDER BY r.granted_at DESC LIMIT ?",
                (now,size)
            ).fetchall()
            result=[]
            for row in rows:
                visible=global_scope or any(
                    scope["scope_type"]==row["scope_type"] and scope["scope_id"]==row["scope_id"]
                    for scope in scopes
                )
                if visible:
                    item=dict(row)
                    item["permissions"]=json.loads(item.pop("permissions_json") or "[]")
                    result.append(item)
            return result

    def export_user_data(self,telegram_id:int):
        uid=int(telegram_id)
        with self._db() as db:
            user=db.execute("SELECT telegram_id,username,display_name,created_at,is_active FROM users WHERE telegram_id=?",(uid,)).fetchone()
            passport=db.execute("SELECT * FROM passports WHERE telegram_id=?",(uid,)).fetchone()
            if not user or not passport: raise KeyError("user not found")
            roles=[dict(r) for r in db.execute(
                "SELECT role,scope_type,scope_id,permissions_json,granted_at,expires_at,revoked_at "
                "FROM roles WHERE telegram_id=? ORDER BY granted_at",(uid,)
            )]
            for role in roles:
                role["permissions"]=json.loads(role.pop("permissions_json") or "[]")
            checkins=[dict(r) for r in db.execute(
                "SELECT checkin_id,entity_type,entity_id,method,latitude,longitude,distance_m,accuracy_m,"
                "actor_id,status,reason,occurred_at,source_ref "
                "FROM checkins WHERE telegram_id=? ORDER BY occurred_at",(uid,)
            )]
            xp_ledger=[dict(r) for r in db.execute(
                "SELECT ledger_id,source_event_id,event_type,entity_type,entity_id,amount,status,"
                "occurred_at,reverses_ledger_id FROM xp_ledger WHERE telegram_id=? ORDER BY occurred_at",(uid,)
            )]
            contributions=[dict(r) for r in db.execute(
                "SELECT contribution_id,entity_type,entity_id,contribution_type,text_content,"
                "consent_public,moderation_status,created_at,moderated_at,moderation_reason "
                "FROM contributions WHERE telegram_id=? ORDER BY created_at",(uid,)
            )]
            registrations=[dict(r) for r in db.execute(
                "SELECT r.event_id,e.title,r.status,r.registered_at,r.updated_at,r.checkin_id "
                "FROM event_registrations r JOIN events e ON e.event_id=r.event_id "
                "WHERE r.telegram_id=? ORDER BY r.registered_at",(uid,)
            )]
            referrals=[dict(r) for r in db.execute(
                "SELECT campaign_id,inviter_id,first_touch_at,status,qualified_event_id,qualified_at "
                "FROM referral_attributions WHERE invitee_id=? OR inviter_id=? ORDER BY first_touch_at",
                (uid,uid)
            )]
            redemptions=[dict(r) for r in db.execute(
                "SELECT pr.redemption_id,pr.privilege_id,p.title,p.benefit_value,pr.branch_id,b.title AS branch_title,"
                "pr.method,pr.redeemed_at FROM privilege_redemptions pr "
                "JOIN privileges p USING(privilege_id) JOIN venue_branches b USING(branch_id) "
                "WHERE pr.telegram_id=? ORDER BY pr.redeemed_at",(uid,)
            )]
            campaigns=[dict(r) for r in db.execute(
                "SELECT campaign_id,kind,scope_type,scope_id,starts_at,ends_at,uses,status,created_at "
                "FROM campaigns WHERE owner_id=? ORDER BY created_at",(uid,)
            )]
            activity=[dict(r) for r in db.execute(
                "SELECT timestamp,action,entity_type,entity_id,source,result,method "
                "FROM analytics_events WHERE actor_id=? ORDER BY timestamp",(str(uid),)
            )]
            return {
                "exported_at":_now(),
                "user":dict(user),
                "passport":dict(passport),
                "roles":roles,
                "checkins":checkins,
                "xp_ledger":xp_ledger,
                "contributions":contributions,
                "event_registrations":registrations,
                "referrals":referrals,
                "privilege_redemptions":redemptions,
                "campaigns":campaigns,
                "activity":activity,
            }

    def erase_user_data(self,telegram_id:int,*,actor_id:int,preserve_membership:bool=False):
        uid=int(telegram_id);now=_now()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            user=db.execute("SELECT telegram_id FROM users WHERE telegram_id=?",(uid,)).fetchone()
            if not user:
                db.rollback(); return False
            # Revoke any codes and personal access first; retain inactive FK anchor
            # so historical event/venue rows remain referentially valid.
            db.execute("UPDATE qr_tokens SET status='revoked' WHERE created_by=?",(uid,))
            db.execute("DELETE FROM privilege_redemptions WHERE telegram_id=? OR actor_id=?",(uid,uid))
            db.execute("DELETE FROM event_registrations WHERE telegram_id=?",(uid,))
            db.execute("DELETE FROM contributions WHERE telegram_id=?",(uid,))
            db.execute("DELETE FROM creator_applications WHERE telegram_id=?",(uid,))
            db.execute("DELETE FROM referral_attributions WHERE invitee_id=? OR inviter_id=?",(uid,uid))
            db.execute("DELETE FROM roles WHERE telegram_id=?",(uid,))
            db.execute("DELETE FROM xp_ledger WHERE telegram_id=?",(uid,))
            db.execute("DELETE FROM checkins WHERE telegram_id=?",(uid,))
            db.execute("UPDATE campaigns SET status='archived' WHERE owner_id=?",(uid,))
            db.execute("UPDATE events SET status='archived',updated_at=? WHERE organizer_id=?",(now,uid))
            db.execute("UPDATE venue_branches SET status='archived',updated_at=? WHERE venue_id IN (SELECT venue_id FROM venues WHERE owner_id=?)",(now,uid))
            db.execute("UPDATE venues SET owner_id=NULL,verified=0,status='archived',updated_at=? WHERE owner_id=?",(now,uid))
            db.execute("DELETE FROM analytics_events WHERE actor_id=?",(str(uid),))
            db.execute("DELETE FROM audit_log WHERE actor_id=?",(str(uid),))
            if preserve_membership:
                db.execute(
                    "UPDATE passports SET xp_balance=0,public_profile=0,share_avatar=0,consent_geo_at=NULL,"
                    "consent_public_content_at=NULL,consent_notifications_at=NULL,profile_json='{}',updated_at=? "
                    "WHERE telegram_id=?",(now,uid)
                )
            else:
                db.execute("DELETE FROM passports WHERE telegram_id=?",(uid,))
            db.execute("UPDATE users SET username='',display_name='Удалённый пользователь',is_active=0,updated_at=? WHERE telegram_id=?",(now,uid))
            self._audit(db,"privacy","user.erase","user",str(uid),
                        {"status":"active"},{"status":"anonymized" if preserve_membership else "deactivated"},
                        "User-initiated data erasure")
            db.commit()
            return True

    def admin_summary(self,viewer_id:int):
        with self._db() as db:
            if not self._has_permission(db,int(viewer_id),"export"):
                raise PermissionError("export permission required")
            return {"users":db.execute("SELECT count(*) FROM users WHERE is_active=1").fetchone()[0],
                    "pending_contributions":db.execute("SELECT count(*) FROM contributions WHERE moderation_status='pending'").fetchone()[0],
                    "pending_creator_applications":db.execute("SELECT count(*) FROM creator_applications WHERE status='applicant'").fetchone()[0],
                    "published_events":db.execute("SELECT count(*) FROM events WHERE status='published'").fetchone()[0]}

    def creator_application_status(self,telegram_id:int):
        with self._db() as db:
            row=db.execute("SELECT application_id,status,brand_name,created_at,reviewed_at,review_reason FROM creator_applications WHERE telegram_id=? ORDER BY created_at DESC LIMIT 1",(int(telegram_id),)).fetchone()
            return dict(row) if row else None

    def creator_analytics(self,*,viewer_id:int,campaign_id:str):
        with self._db() as db:
            c=db.execute("SELECT 1 FROM campaigns WHERE campaign_id=? AND owner_id=? AND kind='creator'",(campaign_id,int(viewer_id))).fetchone()
            if not c: return None
            counts={r[0]:r[1] for r in db.execute("SELECT status,count(*) FROM referral_attributions WHERE campaign_id=? GROUP BY status",(campaign_id,))}
            events=db.execute("SELECT action,count(*) FROM analytics_events WHERE campaign_id=? GROUP BY action",(campaign_id,)).fetchall()
            return {"campaign_id":campaign_id,"referrals":counts,"funnel":dict(events)}

    def user_activity(self,telegram_id:int,*,viewer_id:int,limit=100):
        with self._db() as db:
            if int(viewer_id)!=int(telegram_id) and not self._has_permission(db,int(viewer_id),"export","passport",str(telegram_id)):
                raise PermissionError("private activity is visible only to its owner or authorized export role")
            checkins=[dict(r) for r in db.execute("SELECT checkin_id,entity_type,entity_id,method,distance_m,status,reason,occurred_at FROM checkins WHERE telegram_id=? ORDER BY occurred_at DESC LIMIT ?",(int(telegram_id),max(1,min(500,int(limit))))) ]
            xp=[dict(r) for r in db.execute("SELECT source_event_id,event_type,entity_type,entity_id,amount,status,occurred_at FROM xp_ledger WHERE telegram_id=? ORDER BY occurred_at DESC LIMIT ?",(int(telegram_id),max(1,min(500,int(limit))))) ]
            return {"checkins":checkins,"xp":xp}

    def analytics_summary(self, *, viewer_id:int, since="1970-01-01T00:00:00Z"):
        with self._db() as db:
            if not self._has_permission(db,int(viewer_id),"export"):
                raise PermissionError("export permission required for analytics")
            rows=db.execute("SELECT action,entity_type,result,method,count(*) count FROM analytics_events WHERE timestamp>=? GROUP BY action,entity_type,result,method",(since,)).fetchall()
            return [dict(r) for r in rows]

    def backup_to(self, destination: str | Path) -> Path:
        destination=Path(destination)
        destination.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(self.path,timeout=20) as source, sqlite3.connect(destination,timeout=20) as target:
            source.backup(target)
        return destination

    def integrity_check(self):
        with self._db() as db: return db.execute("PRAGMA integrity_check").fetchone()[0]
