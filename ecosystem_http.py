#!/usr/bin/env python3
"""Authenticated Mini App API for the main Sevastopol AI bot."""
from __future__ import annotations

import base64
import hashlib
from datetime import datetime, timedelta, timezone
import hmac
import math
import json
import logging
import mimetypes
import os
import secrets
import sqlite3
import time
import threading
import urllib.parse
import qrcode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dotenv import load_dotenv

try:
    from .ecosystem_store import EcosystemStore
    from . import ecosystem_passport_rules as passport_rules
except ImportError:  # direct script execution inside citycode_clone/
    from ecosystem_store import EcosystemStore
    import ecosystem_passport_rules as passport_rules

BASE_DIR = Path(__file__).resolve().parent
APP_DIR = BASE_DIR / "miniapp" / "app"
MAX_BODY = 32 * 1024
MAX_AUTH_AGE = 24 * 60 * 60
LOG = logging.getLogger("ecosystem_http")


def _qr_svg_data_uri(value: str) -> str:
    """Render a small QR SVG from the encoder matrix without an image backend plugin."""
    code = qrcode.QRCode(border=2)
    code.add_data(str(value))
    code.make(fit=True)
    matrix = code.get_matrix()
    if not matrix or any(len(row) != len(matrix) for row in matrix):
        raise ValueError("QR encoder returned an invalid matrix")
    size = len(matrix)
    commands = [f"M{x} {y}h1v1h-1z" for y, row in enumerate(matrix)
                for x, dark in enumerate(row) if dark]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
           f'width="{size * 8}" height="{size * 8}" shape-rendering="crispEdges">'
           f'<rect width="{size}" height="{size}" fill="#fff"/>'
           f'<path d="{"".join(commands)}" fill="#000"/></svg>')
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def _validated_main_db_path(raw: str) -> Path:
    candidate = Path(raw or "ecosystem.sqlite3").expanduser()
    if not candidate.is_absolute():
        candidate = (BASE_DIR / candidate).resolve()
    if candidate.name != "ecosystem.sqlite3":
        raise RuntimeError("ECOSYSTEM_DB_PATH filename must be ecosystem.sqlite3")
    return candidate


class HttpError(Exception):
    def __init__(self, status: int, message: str, details=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.details = details or {}


class EcosystemAPI:
    def __init__(self, store: EcosystemStore, bot_token: str):
        if not bot_token or ":" not in bot_token:
            raise ValueError("TG_TOKEN is required")
        self.store = store
        self.bot_token = bot_token

    def verify_init_data(self, raw: str, *, now: int | None = None) -> dict:
        if not raw or len(raw) > 12_000:
            raise HttpError(401, "Telegram initData missing or malformed")
        try:
            pairs = urllib.parse.parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
        except ValueError as exc:
            raise HttpError(401, "Telegram initData malformed") from exc
        data = {}
        for key, value in pairs:
            if key in data:
                raise HttpError(401, "Duplicate initData field")
            data[key] = value
        received_hash = data.pop("hash", "")
        if not received_hash:
            raise HttpError(401, "Telegram signature missing")
        check_string = "\n".join(f"{key}={data[key]}" for key in sorted(data))
        secret = hmac.new(b"WebAppData", self.bot_token.encode("utf-8"), hashlib.sha256).digest()
        expected = hmac.new(secret, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received_hash):
            raise HttpError(401, "Telegram signature invalid")
        try:
            auth_date = int(data.get("auth_date", ""))
            user = json.loads(data.get("user", ""))
            telegram_id = int(user["id"])
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise HttpError(401, "Telegram user data invalid") from exc
        current = int(time.time() if now is None else now)
        age = current - auth_date
        if age < -30 or age > MAX_AUTH_AGE:
            raise HttpError(401, "Telegram initData expired")
        if telegram_id <= 0:
            raise HttpError(401, "Telegram user ID invalid")
        return {"telegram_id": telegram_id,
                "username": str(user.get("username") or "")[:64],
                "display_name": " ".join(str(user.get("first_name") or "")[:128].split()),
                "auth_date": auth_date}

    @staticmethod
    def _parse_json(raw: bytes) -> dict:
        if not raw:
            return {}
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HttpError(400, "Request body must be valid JSON") from exc
        if not isinstance(body, dict):
            raise HttpError(400, "Request body must be a JSON object")
        return body

    def _identity(self, raw_init_data: str) -> dict:
        identity = self.verify_init_data(raw_init_data)
        self.store.ensure_user(identity["telegram_id"], identity["username"], identity["display_name"])
        return identity

    @staticmethod
    def _membership(passport: dict) -> str:
        until = passport.get("member_until")
        status = str(passport.get("citycode_status") or "GUEST")
        if status != "MEMBER" or not until:
            return "none"
        if str(until) <= time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()):
            return "none"
        return str(passport.get("citycode_plan") or "basic").lower()

    def _me(self, uid: int) -> dict:
        p = self.store.get_passport(uid, viewer_id=uid)
        if p is None:
            raise HttpError(404, "Passport not found")
        xp = int(p.get("xp_balance") or 0)
        roles = self.store.user_roles(uid)
        role_names = sorted({row["role"] for row in roles})
        role = next((r for r in ("admin", "owner", "verified_creator", "campaign_partner", "organizer", "partner_manager", "venue_manager", "user") if r in role_names), "user")
        membership = self._membership(p)
        return {"ok": True, "user": {"telegram_id": uid, "display_name": p.get("display_name", ""),
            "passport_id": p.get("passport_id"), "xp": xp, "level": passport_rules.calculate_level(xp),
            "rank": passport_rules.get_rank(xp), "progress":passport_rules.progress_for_xp(xp), "membership": membership,
            "membership_until": p.get("member_until") if membership != "none" else None,
            "role": role, "roles": roles}}

    def dispatch(self, method: str, path: str, body: dict, uid: int) -> tuple[int, dict]:
        if method == "GET" and path == "/api/me":
            return 200, self._me(uid)
        if method == "GET" and path in {"/api/passport", "/api/privacy"}:
            p = self.store.get_passport(uid, viewer_id=uid)
            if not p: raise HttpError(404, "Passport not found")
            xp = int(p.get("xp_balance") or 0)
            return 200, {"ok": True, "passport": {"passport_id":p["passport_id"], "display_name":p["display_name"],
                "created_at":p["created_at"], "xp":xp, "level":passport_rules.calculate_level(xp),
                "rank":passport_rules.get_rank(xp), "membership":self._membership(p),
                "membership_until":p.get("member_until"), "public_profile":bool(p.get("public_profile")),
                "consent_geo":bool(p.get("consent_geo_at")),
                "consent_public_content":bool(p.get("consent_public_content_at")),
                "consent_notifications":bool(p.get("consent_notifications_at")), "profile":p.get("profile",{})}}
        if method == "GET" and path == "/api/activity":
            return 200, {"ok":True, **self.store.user_activity(uid,viewer_id=uid)}
        if method == "GET" and path == "/api/events":
            return 200, {"ok":True,"events":self.store.published_events(uid)}
        if method == "GET" and path.startswith("/api/events/") and (path.endswith("/registrations") or path.endswith("/attendees")):
            suffix="/attendees" if path.endswith("/attendees") else "/registrations"
            event_id=path[len("/api/events/"):-len(suffix)].strip("/")
            if not event_id: raise HttpError(400,"event_id is required")
            desired_status="registered" if suffix=="/attendees" else "requested"
            return 200,{"ok":True,"registrations":self.store.event_registrations(
                event_id,viewer_id=uid,status=desired_status
            )}
        if method == "GET" and path == "/api/partners":
            return 200,{"ok":True,"partners":self.store.public_venues()}
        if method == "GET" and path == "/api/perks":
            return 200,{"ok":True,"perks":self.store.active_privileges()}
        if method == "GET" and path == "/api/growth":
            roles={r["role"] for r in self.store.user_roles(uid)}
            if not roles.intersection({"verified_creator","campaign_partner","organizer","partner_manager","venue_manager","owner","admin"}):
                raise HttpError(403,"Creator, organizer, or partner workspace role required")
            campaigns=self.store.owned_campaigns(uid)
            return 200,{"ok":True,"campaigns":campaigns,"referrals":self.store.referral_summary(uid)}
        if method == "GET" and path == "/api/workspace":
            return 200,{"ok":True,"workspace":self.store.workspace_summary(uid)}
        if method == "GET" and path == "/api/admin/summary":
            return 200,{"ok":True,"summary":self.store.admin_summary(uid)}
        if method == "GET" and path == "/api/admin/roles":
            return 200,{"ok":True,"roles":self.store.managed_roles(uid)}
        if method == "GET" and path == "/api/admin/venues/queue":
            return 200,{"ok":True,**self.store.venue_review_queue(uid)}
        if method == "GET" and path == "/api/roles":
            return 200,{"ok":True,"roles":self.store.user_roles(uid)}
        if method == "GET" and path == "/api/contributions":
            return 200, {"ok":True,"contributions":self.store.user_contributions(uid)}
        if method == "GET" and path == "/api/referrals":
            return 200, {"ok":True,"summary":self.store.referral_summary(uid)}
        if method == "GET" and path == "/api/creator/application":
            return 200, {"ok":True,"application":self.store.creator_application_status(uid)}
        if method == "GET" and path == "/api/sections":
            me=self._me(uid)["user"]
            roles=set(me["roles"] and [r["role"] for r in me["roles"]])
            sections={"passport":{"open":True},"activity":{"open":True},"events":{"open":True},
                      "contributions":{"open":True},"creator":{"open":True},
                      "organizer":{"open":"organizer" in roles or "owner" in roles or "admin" in roles},
                      "venue":{"open":"venue_manager" in roles or "partner_manager" in roles or "owner" in roles or "admin" in roles},
                      "admin":{"open":"owner" in roles or "admin" in roles}}
            return 200,{"ok":True,"sections":sections}
        if method != "POST":
            raise HttpError(404,"API route not found")
        if path == "/api/profile":
            updates=body.get("profile")
            if not isinstance(updates,dict): raise HttpError(400,"profile object is required")
            if any(not isinstance(v,(str,list)) for v in updates.values()): raise HttpError(400,"unsupported profile value")
            if len(json.dumps(updates,ensure_ascii=False))>4000: raise HttpError(400,"profile data too large")
            self.store.set_profile_fields(uid,updates,actor_id=uid)
            return 200,{"ok":True,"passport":self.dispatch("GET","/api/passport",{},uid)[1]["passport"]}
        if path == "/api/privacy":
            allowed={"public_profile","consent_geo","consent_public_content","consent_notifications"}
            if set(body)-allowed or any(not isinstance(v,bool) for v in body.values()): raise HttpError(400,"privacy fields must be boolean")
            self.store.update_privacy(uid,actor_id=uid,**body)
            return 200,{"ok":True,"privacy":self.dispatch("GET","/api/privacy",{},uid)[1]["passport"]}
        if path == "/api/checkins":
            method_name=str(body.get("method") or "")
            if method_name not in {"gps","qr"}: raise HttpError(400,"Mini App allows user-initiated GPS or QR check-ins")
            result=self.store.record_checkin(uid,str(body.get("entity_type") or ""),str(body.get("entity_id") or ""),
                method=method_name,idempotency_key=str(body.get("idempotency_key") or secrets.token_urlsafe(24)),
                lat=body.get("lat"),lon=body.get("lon"),accuracy_m=body.get("accuracy_m"),qr_token=body.get("qr_token"),requester_id=uid)
            return 200,{"ok":True,"checkin":result,"passport":self.dispatch("GET","/api/me",{},uid)[1]["user"]}
        if path == "/api/events/geofence":
            event_id=str(body.get("event_id") or "")
            try:
                latitude=float(body["latitude"]);longitude=float(body["longitude"])
            except (KeyError,TypeError,ValueError) as exc: raise HttpError(400,"latitude and longitude are required") from exc
            self.store.set_geo_entity("event",event_id,latitude,longitude,actor_id=uid,
                radius_m=body.get("radius_m",100),accuracy_policy_m=body.get("accuracy_policy_m",100),
                repeat_after_seconds=body.get("repeat_after_seconds",0),xp_reward=body.get("xp_reward",0),active=True)
            return 200,{"ok":True,"event_id":event_id}
        if path == "/api/events/qr":
            event_id=str(body.get("event_id") or "")
            expires_at=body.get("expires_at") or (datetime.now(timezone.utc)+timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
            qr=self.store.issue_qr("event",event_id,created_by=uid,expires_at=expires_at)
            image=_qr_svg_data_uri(qr["token"])
            return 201,{"ok":True,"qr_id":qr["qr_id"],"token":qr["token"],"image":image,"expires_at":expires_at}
        if path == "/api/events/qr/revoke":
            changed=self.store.revoke_qr(str(body.get("qr_id") or ""),actor_id=uid,reason=str(body.get("reason") or "")[:500])
            return 200,{"ok":True,"revoked":changed}
        if path == "/api/events/create":
            required=("type","title","starts_at","ends_at")
            if any(not str(body.get(key) or "").strip() for key in required): raise HttpError(400,"type, title, starts_at and ends_at are required")
            fields={key:body[key] for key in ("description","timezone","venue_entity_type","venue_entity_id","address","latitude","longitude","registration_mode","registration_deadline","checkin_mode","xp_participant","xp_referrer","payload_json") if key in body}
            event_id="event_"+secrets.token_hex(12)
            self.store.create_event(event_id=event_id,organizer_id=uid,type=str(body["type"])[:60],title=str(body["title"])[:180],
                starts_at=str(body["starts_at"]),ends_at=str(body["ends_at"]),capacity=body.get("capacity"),status="draft",**fields)
            return 201,{"ok":True,"event_id":event_id,"status":"draft"}
        if path == "/api/events/publish":
            status=str(body.get("status") or "published")
            changed=self.store.publish_event(str(body.get("event_id") or ""),actor_id=uid,status=status,reason=str(body.get("reason") or "")[:500])
            if not changed: raise HttpError(404,"Event not found")
            if status=="published" and body.get("latitude") is not None and body.get("longitude") is not None:
                self.store.set_geo_entity("event",str(body.get("event_id") or ""),float(body["latitude"]),float(body["longitude"]),
                    actor_id=uid,radius_m=body.get("radius_m",100),accuracy_policy_m=body.get("accuracy_policy_m",100),
                    repeat_after_seconds=body.get("repeat_after_seconds",0),xp_reward=body.get("xp_reward",0),active=True)
            return 200,{"ok":True,"status":status}
        if path == "/api/events/register":
            event_id=str(body.get("event_id") or "")
            action=str(body.get("action") or "register")
            result=self.store.register_event(event_id,uid,actor_id=uid,action=action)
            return 200,result
        if path == "/api/events/registration/decision":
            event_id=str(body.get("event_id") or "").strip()
            try: subject_id=int(body.get("telegram_id"))
            except (TypeError,ValueError) as exc: raise HttpError(400,"telegram_id must be an integer") from exc
            approve=body.get("approve") is True
            changed=self.store.decide_event_registration(
                event_id,subject_id,actor_id=uid,approve=approve,
                reason=str(body.get("reason") or "")[:500]
            )
            return 200,{"ok":True,"changed":changed,"status":"registered" if approve else "cancelled"}
        if path == "/api/events/attendance/manual":
            event_id=str(body.get("event_id") or "").strip()
            try: subject_id=int(body.get("telegram_id"))
            except (TypeError,ValueError) as exc: raise HttpError(400,"telegram_id must be an integer") from exc
            changed=self.store.manual_event_attendance(
                event_id,subject_id,actor_id=uid,
                reason=str(body.get("reason") or "Manual organizer confirmation")[:500]
            )
            if not changed: raise HttpError(409,"The participant is not registered or has already been processed")
            return 200,{"ok":True,"attended":True}
        if path == "/api/events/no-show":
            event_id=str(body.get("event_id") or "").strip()
            try: subject_id=int(body.get("telegram_id"))
            except (TypeError,ValueError) as exc: raise HttpError(400,"telegram_id must be an integer") from exc
            changed=self.store.mark_no_show(
                event_id,subject_id,actor_id=uid,
                reason=str(body.get("reason") or "No-show marked by organizer")[:500]
            )
            if not changed: raise HttpError(409,"The participant is not registered or has already been processed")
            return 200,{"ok":True,"no_show":True}
        if path == "/api/contributions":
            consent=body.get("consent_public",False)
            if not isinstance(consent,bool): raise HttpError(400,"consent_public must be boolean")
            entity_type=str(body.get("entity_type") or "").strip()
            entity_id=str(body.get("entity_id") or "").strip()[:128]
            kind=str(body.get("kind") or "note").strip()
            text_value=str(body.get("text") or "")[:2500]
            telegram_file_id=str(body.get("telegram_file_id") or "")[:512]
            photo_url=str(body.get("photo_url") or "").strip()[:800]
            if kind not in {"note","photo","condition","correction","place_suggestion","route_suggestion"}:
                raise HttpError(400,"unsupported contribution type")
            if kind=="place_suggestion":
                if entity_type!="location": raise HttpError(400,"place suggestions must target the location catalogue")
                entity_id=entity_id or ("suggestion_"+secrets.token_urlsafe(12))
            elif kind=="route_suggestion":
                if entity_type!="route": raise HttpError(400,"route suggestions must target the route catalogue")
                entity_id=entity_id or ("suggestion_"+secrets.token_urlsafe(12))
            elif not entity_id:
                raise HttpError(400,"entity_id is required for a contribution to an existing object")
            if photo_url:
                parsed=urllib.parse.urlsplit(photo_url)
                if parsed.scheme!="https" or not parsed.netloc or parsed.username or parsed.password:
                    raise HttpError(400,"photo_url must be a public HTTPS URL")
            cid=self.store.create_contribution(uid,entity_type,entity_id,kind,text=text_value,
                telegram_file_id=telegram_file_id,photo_url=photo_url,consent_public=consent)
            return 201,{"ok":True,"contribution_id":cid,"entity_type":entity_type,
                        "entity_id":entity_id,"moderation_status":"pending"}
        if path == "/api/creator/applications":
            if body.get("consent") is not True: raise HttpError(400,"explicit application consent is required")
            links=body.get("links") or []; topics=body.get("topics") or []
            if not isinstance(links,list) or not isinstance(topics,list) or len(links)>10 or len(topics)>20:
                raise HttpError(400,"invalid application fields")
            application_id=self.store.create_creator_application(uid,brand_name=str(body.get("brand_name") or "")[:120],
                links=[str(x)[:300] for x in links],topics=[str(x)[:80] for x in topics],
                city=str(body.get("city") or "")[:80],contact=str(body.get("contact") or "")[:120],consent=True)
            return 201,{"ok":True,"application_id":application_id}
        if path == "/api/venues":
            title=str(body.get("title") or "").strip()[:180]
            if not title: raise HttpError(400,"venue title is required")
            venue_id="venue_"+secrets.token_hex(12)
            brand_id=str(body.get("brand_id") or ("brand_"+str(uid)))[:128]
            self.store.create_venue(
                venue_id,brand_id,uid,title,actor_id=uid,verified=False,status="draft"
            )
            return 201,{"ok":True,"venue_id":venue_id,"brand_id":brand_id,"status":"draft"}
        if path == "/api/venues/branches":
            venue_id=str(body.get("venue_id") or "").strip()[:128]
            title=str(body.get("title") or "").strip()[:180]
            if not venue_id or not title: raise HttpError(400,"venue_id and branch title are required")
            lat=body.get("latitude");lon=body.get("longitude")
            try:
                lat=None if lat in (None,"") else float(lat)
                lon=None if lon in (None,"") else float(lon)
            except (TypeError,ValueError) as exc:
                raise HttpError(400,"branch coordinates must be numbers") from exc
            branch_id="branch_"+secrets.token_hex(12)
            self.store.create_branch(
                branch_id,venue_id,title,actor_id=uid,address=str(body.get("address") or "")[:240],
                lat=lat,lon=lon,hours=body.get("hours") or {},contacts=body.get("contacts") or {},status="draft"
            )
            return 201,{"ok":True,"branch_id":branch_id,"venue_id":venue_id,"status":"draft"}
        if path == "/api/venues/privileges":
            venue_id=str(body.get("venue_id") or "").strip()[:128]
            title=str(body.get("title") or "").strip()[:180]
            benefit_type=str(body.get("benefit_type") or "").strip()
            benefit_value=str(body.get("benefit_value") or "").strip()[:240]
            starts_at=str(body.get("starts_at") or "").strip()
            ends_at=str(body.get("ends_at") or "").strip()
            if not all((venue_id,title,benefit_type,benefit_value,starts_at,ends_at)):
                raise HttpError(400,"venue, title, benefit and validity period are required")
            branch_ids=body.get("branch_ids") or []
            weekdays=body.get("weekdays") or []
            exclusions=body.get("exclusions") or []
            if any(not isinstance(value,list) for value in (branch_ids,weekdays,exclusions)):
                raise HttpError(400,"branch_ids, weekdays and exclusions must be arrays")
            if len(branch_ids)>100 or len(weekdays)>7 or len(exclusions)>120:
                raise HttpError(400,"privilege limits exceeded")
            max_uses=None if body.get("max_uses") in (None,"") else int(body.get("max_uses"))
            privilege_id="perk_"+secrets.token_hex(12)
            self.store.create_privilege(
                privilege_id,venue_id,title,benefit_type,benefit_value,actor_id=uid,
                starts_at=starts_at,ends_at=ends_at,branch_ids=[str(x)[:128] for x in branch_ids],
                weekdays=weekdays,exclusions=[str(x)[:10] for x in exclusions],max_uses=max_uses,
            )
            return 201,{"ok":True,"privilege_id":privilege_id,"status":"active"}
        if path == "/api/campaigns":
            kind=str(body.get("kind") or "creator").strip()
            if kind not in {"creator","partner","event","general"}:
                raise HttpError(400,"unsupported campaign kind")
            qualification_event=str(body.get("qualification_event") or "geo_checkin").strip()
            if qualification_event not in {"geo_checkin","event_attended","approved_contribution"}:
                raise HttpError(400,"unsupported campaign qualification event")
            defaults={"creator":("global",""),"general":("global",""),"partner":("venue",""),"event":("event","")}
            default_scope,default_id=defaults[kind]
            scope_type=str(body.get("scope_type") or default_scope).strip()
            scope_id=str(body.get("scope_id") or default_id).strip()[:128]
            if scope_type not in {"global","venue","event","location","route","route_point","venue_branch"}:
                raise HttpError(400,"unsupported campaign scope")
            if scope_type=="global":
                scope_id=""
            elif not scope_id:
                raise HttpError(400,"scope_id is required for a scoped campaign")
            starts_at=str(body.get("starts_at") or "").strip()
            ends_at=str(body.get("ends_at") or "").strip()
            if not starts_at or not ends_at:
                raise HttpError(400,"campaign start and end timestamps are required")
            try:
                inviter_xp=int(body.get("inviter_xp") or 0)
                invitee_xp=int(body.get("invitee_xp") or 0)
                max_uses=None if body.get("max_uses") in (None,"") else int(body.get("max_uses"))
            except (TypeError,ValueError) as exc:
                raise HttpError(400,"campaign XP and max_uses must be integers") from exc
            if inviter_xp<0 or invitee_xp<0 or (max_uses is not None and max_uses<1):
                raise HttpError(400,"campaign rewards and limits cannot be negative or zero")
            # Main-bot Passport XP is still canonical in bot_state.json. Do not
            # credit the auxiliary SQLite projection until a parity-tested ledger
            # cutover exists; otherwise a later passport sync could overwrite it.
            if inviter_xp or invitee_xp:
                raise HttpError(409,"Campaign XP rewards are locked until the main Passport ledger migration is accepted")
            rules=body.get("rules") or {}
            if not isinstance(rules,dict):
                raise HttpError(400,"campaign rules must be an object")
            code=secrets.token_urlsafe(9)
            campaign_id=self.store.create_campaign(
                owner_id=uid,kind=kind,scope_type=scope_type,scope_id=scope_id,code=code,
                starts_at=starts_at,ends_at=ends_at,qualification_event=qualification_event,
                inviter_xp=inviter_xp,invitee_xp=invitee_xp,max_uses=max_uses,rules=rules,
            )
            deep_link=f"https://t.me/SevastopolAIBot?start=camp_{code}"
            return 201,{"ok":True,"campaign_id":campaign_id,"code":code,"deep_link":deep_link,
                        "qualification_event":qualification_event,"status":"active"}
        if path == "/api/referrals/attribute":
            code=str(body.get("code") or "")[:128]
            attributed=self.store.attribute_referral_by_code(uid,code,actor_id=uid)
            return 200,{"ok":True,"attributed":bool(attributed),"reward_xp":0}
        if path == "/api/admin/venues/decision":
            item_type=str(body.get("item_type") or "")
            item_id=str(body.get("item_id") or "").strip()[:128]
            status=str(body.get("status") or "archived")
            reason=str(body.get("reason") or "")[:500]
            if not item_id or status not in {"published","archived","draft"}:
                raise HttpError(400,"venue review requires a valid item_id and status")
            if item_type=="venue":
                result=self.store.set_venue_status(item_id,actor_id=uid,status=status,
                    verified=body.get("verified") is True,reason=reason)
            elif item_type=="branch":
                result=self.store.set_branch_status(item_id,actor_id=uid,status=status,reason=reason)
            else:
                raise HttpError(400,"item_type must be venue or branch")
            return 200,{"ok":True,**result}
        if path == "/api/admin/roles/grant":
            grant=self.store.grant_role(int(body.get("subject_id")),str(body.get("role") or ""),granted_by=uid,
                permissions=body.get("permissions") or [],scope_type=str(body.get("scope_type") or "global"),
                scope_id=str(body.get("scope_id") or ""),expires_at=body.get("expires_at"),reason=str(body.get("reason") or "")[:500])
            return 201,{"ok":True,"grant_id":grant}
        if path == "/api/admin/roles/revoke":
            changed=self.store.revoke_role(str(body.get("grant_id") or ""),revoked_by=uid,reason=str(body.get("reason") or "")[:500])
            return 200,{"ok":True,"revoked":changed}
        if path == "/api/admin/contributions/queue":
            rows=self.store.list_contributions(viewer_id=uid,status=str(body.get("status") or "pending"),
                entity_type=body.get("entity_type"),entity_id=body.get("entity_id"),limit=body.get("limit",50))
            return 200,{"ok":True,"contributions":rows}
        if path == "/api/admin/creator-applications/queue":
            return 200,{"ok":True,"applications":self.store.list_creator_applications(viewer_id=uid,status="applicant")}
        if path == "/api/admin/contributions/decision":
            result=self.store.moderate_contribution(str(body.get("contribution_id") or ""),moderator_id=uid,
                approve=body.get("approve") is True,reason=str(body.get("reason") or "")[:500],xp_reward=int(body.get("xp_reward") or 0))
            if result is None: raise HttpError(404,"Pending contribution not found")
            return 200,{"ok":True,"contribution":result}
        if path == "/api/admin/creator-applications/decision":
            result=self.store.review_creator_application(str(body.get("application_id") or ""),reviewer_id=uid,
                status=str(body.get("status") or "rejected"),reason=str(body.get("reason") or "")[:500])
            if result is None: raise HttpError(404,"Pending application not found")
            return 200,{"ok":True,"application":result}
        raise HttpError(404,"API route not found")


class MainBotAPI(EcosystemAPI):
    """HTTP API bridge. Main passport, XP, membership and privacy stay in bot_state.json."""
    def __init__(self, store, bot_token, *, bot_module=None, loop=None):
        super().__init__(store, bot_token)
        self.bot_module = bot_module
        self.loop = loop
        # Short-lived signed member passes are process-local and single-use.
        # A restart invalidates every outstanding QR without touching member data.
        self._member_pass_tokens = {}

    def _issue_member_pass(self, telegram_id:int, ttl_seconds=120):
        now=int(time.time())
        ttl=max(30,min(300,int(ttl_seconds)))
        for key,value in list(self._member_pass_tokens.items()):
            if value[1] < now:
                self._member_pass_tokens.pop(key,None)
        if len(self._member_pass_tokens)>5000:
            self._member_pass_tokens.clear()
        nonce=secrets.token_urlsafe(18)
        expires=now+ttl
        payload=f"CCPASS1|{int(telegram_id)}|{expires}|{nonce}"
        signature=hmac.new(self.bot_token.encode("utf-8"),payload.encode("utf-8"),hashlib.sha256).hexdigest()
        raw=f"{payload}|{signature}"
        token=base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")
        self._member_pass_tokens[nonce]=(int(telegram_id),expires,hashlib.sha256(token.encode()).hexdigest())
        return token,datetime.fromtimestamp(expires,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _validate_member_pass(self,token:str):
        try:
            raw=base64.urlsafe_b64decode(str(token)+"="*((4-len(str(token))%4)%4)).decode("utf-8")
            parts=raw.split("|")
            if len(parts)!=5 or parts[0]!="CCPASS1":
                return None
            _,uid_raw,expires_raw,nonce,received=parts
            uid=int(uid_raw);expires=int(expires_raw)
            payload="|".join(parts[:-1])
            expected=hmac.new(self.bot_token.encode("utf-8"),payload.encode("utf-8"),hashlib.sha256).hexdigest()
            if not hmac.compare_digest(received,expected) or expires<int(time.time()):
                return None
            expected_record=self._member_pass_tokens.get(nonce)
            digest=hashlib.sha256(str(token).encode()).hexdigest()
            if not expected_record or expected_record!=(uid,expires,digest):
                return None
            return {"telegram_id":uid,"expires_at":expires,"nonce":nonce}
        except (ValueError,TypeError,UnicodeDecodeError):
            return None

    def _reconcile_pending_referral_rewards(self):
        """Apply qualified campaign rewards to canonical Passport JSON exactly once."""
        if not self.bot_module or not callable(getattr(self.bot_module,"award_campaign_xp",None)):
            return
        try:
            pending=self.store.pending_referral_rewards()
            for row in pending:
                complete=True
                for beneficiary,uid,amount in (
                    ("inviter",int(row["inviter_id"]),int(row["inviter_xp"] or 0)),
                    ("invitee",int(row["invitee_id"]),int(row["invitee_xp"] or 0)),
                ):
                    if amount<=0:
                        continue
                    result=self.bot_module.award_campaign_xp(
                        uid,amount,campaign_id=str(row["campaign_id"]),
                        qualified_event_id=str(row["qualified_event_id"]),
                        beneficiary=beneficiary,
                    )
                    if not result or result.get("ok") is not True:
                        complete=False
                        break
                if complete:
                    self.store.mark_referral_rewards_issued(
                        int(row["invitee_id"]),str(row["qualified_event_id"]),
                        actor_id=int(row["invitee_id"])
                    )
        except Exception:
            # Qualification/check-in already committed; reconciliation is
            # retryable and must never turn a valid visit into an HTTP failure.
            LOG.exception("Qualified referral reward reconciliation failed")

    def _dispatch_and_reconcile(self, method, path, body, uid):
        result=self._dispatch_main(method,path,body,uid)
        self._reconcile_pending_referral_rewards()
        return result

    def dispatch(self, method, path, body, uid):
        if self.loop and self.loop.is_running():
            import asyncio
            try:
                if asyncio.get_running_loop() is self.loop:
                    return self._dispatch_and_reconcile(method, path, body, uid)
            except RuntimeError:
                pass
            future = asyncio.run_coroutine_threadsafe(self._dispatch_on_bot_loop(method, path, body, uid), self.loop)
            return future.result(timeout=20)
        if self.bot_module is not None:
            return self._dispatch_and_reconcile(method, path, body, uid)
        raise RuntimeError("Mini App must be attached to the main bot process")

    async def _dispatch_on_bot_loop(self, method, path, body, uid):
        return self._dispatch_and_reconcile(method, path, body, uid)

    def _identity(self, raw_init_data):
        # Verification is pure; writes to bot_state and SQLite are serialized on the bot loop.
        return self.verify_init_data(raw_init_data)

    def _ensure_main_passport(self, identity):
        if not self.bot_module:
            return None
        mod = self.bot_module
        uid = int(identity["telegram_id"])
        if uid not in mod.PASSPORTS:
            from types import SimpleNamespace
            first = str(identity.get("display_name") or "Житель")
            user = SimpleNamespace(id=uid, username=identity.get("username", ""), first_name=first,
                                   last_name="", full_name=first)
            mod.create_passport_if_not_exists(user)
        return mod.PASSPORTS.get(uid)

    def _sync_main_passport_to_store(self, uid, passport):
        """Refresh SQLite's workflow projection from canonical bot_state fields."""
        now=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        active=bool(self.bot_module.is_member_active(int(uid)))
        profile=passport.get("profile") if isinstance(passport.get("profile"),dict) else {}
        with self.store._db() as db:
            db.execute("UPDATE passports SET xp_balance=?,citycode_status=?,citycode_plan=?,member_until=?,public_profile=?,consent_geo_at=?,consent_public_content_at=?,consent_notifications_at=?,profile_json=?,updated_at=? WHERE telegram_id=?",
                (max(0,int(passport.get("xp") or 0)),"MEMBER" if active else "GUEST",
                 str(passport.get("member_plan") or "basic") if active else "",
                 passport.get("member_until") if active else None,int(bool(passport.get("public_profile"))),
                 passport.get("consent_geo_at"),passport.get("consent_public_content_at"),
                 passport.get("consent_notifications_at"),json.dumps(profile,ensure_ascii=False,separators=(",",":")),now,int(uid)))

    def _me(self, uid):
        _, user = self._main_user(uid)
        return {"ok":True,"user":user}

    def _main_user(self, uid):
        p = self.bot_module.PASSPORTS.get(int(uid)) if self.bot_module else None
        if not isinstance(p, dict):
            raise HttpError(404, "Passport not found")
        xp = int(p.get("xp") or 0)
        thresholds = list(getattr(self.bot_module, "XP_LEVELS", ()))
        previous = 0
        next_threshold = None
        for threshold in thresholds:
            if xp < threshold:
                next_threshold = threshold
                break
            previous = threshold
        pct = 100 if next_threshold is None else max(0, min(100, int((xp-previous)/(next_threshold-previous)*100)))
        roles = self.store.user_roles(int(uid))
        role_names = {r["role"] for r in roles}
        if self.bot_module.is_admin(int(uid)):
            role_names.add("admin")
        order = ("owner", "admin", "verified_creator", "campaign_partner", "organizer", "partner_manager", "venue_manager", "user")
        role = next((r for r in order if r in role_names), "user")
        membership = "none"
        if self.bot_module.is_member_active(int(uid)):
            membership = str(p.get("member_plan") or "basic").lower()
        return p, {"telegram_id":int(uid), "display_name":str(p.get("name") or ""),
            "passport_id":str(p.get("passport_id") or ""), "xp":xp,
            "level":self.bot_module.calculate_level(xp), "rank":self.bot_module.get_rank(xp),
            "progress":{"percent":pct}, "membership":membership,
            "membership_until":p.get("member_until"), "role":role, "roles":roles}

    def _source_checkin_targets(self):
        """Publish stable GPS targets from the main bot's current editorial cache.

        Rows without usable coordinates are deliberately omitted. When a source
        row has no explicit ID, the fallback key is content-derived and does not
        depend on spreadsheet row order.
        """
        mod = self.bot_module
        if not mod:
            return []
        rows_by_type = (
            ("location", "Локации", ("Location_ID", "Location ID", "ID", "Название")),
            ("venue_branch", "Где поесть", ("Branch_ID", "Branch ID", "Venue_ID", "Venue ID", "ID", "Название")),
        )
        targets = []
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for entity_type, sheet, id_fields in rows_by_type:
            try:
                rows = mod.get_places_from_sheet(sheet)
            except (AttributeError, KeyError, TypeError):
                rows = list(mod.TABLE_CACHE.get(sheet, []))
            for row in rows or []:
                row_status=str(mod.pick(row,"Статус","Status",default="published")).strip().lower()
                if row_status not in {"published","active","опубликовано","активно","опубликована","активна"}:
                    continue
                title = str(mod.pick(row, "Название", "Наименование", "Место", "Заведение", default="")).strip()
                if not title:
                    continue
                raw_lat = mod.pick(row, "Широта", "Latitude", "Lat", default="")
                raw_lon = mod.pick(row, "Долгота", "Longitude", "Lon", "Lng", default="")
                try:
                    lat, lon = float(str(raw_lat).replace(",", ".")), float(str(raw_lon).replace(",", "."))
                except (TypeError, ValueError):
                    try:
                        lat, lon = mod.route_core._latlon(mod.pick(row, "Координаты", "Координаты_точки", default=""))
                    except (AttributeError, TypeError, ValueError):
                        lat, lon = None, None
                if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    continue
                explicit_id = str(mod.pick(row, *id_fields, default="")).strip()
                address = str(mod.pick(row, "Адрес", "Место", "Район", default="")).strip()
                identity = "|".join((entity_type, explicit_id, title.casefold(), address.casefold(),
                                     f"{lat:.6f}", f"{lon:.6f}"))
                entity_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
                payload = {"source_sheet": sheet, "address": address,
                           "category": str(mod.pick(row, "Категория", "Подкатегория", default=""))[:120],
                           "latitude": lat, "longitude": lon}
                targets.append({"entity_type":entity_type,"entity_id":entity_id,"title":title[:180],
                                "address":address,"category":payload["category"],"latitude":lat,"longitude":lon,
                                "payload":payload})
        if targets:
            with self.store._db() as db:
                db.execute("BEGIN IMMEDIATE")
                for item in targets:
                    entity_type=item["entity_type"];entity_id=item["entity_id"]
                    db.execute("INSERT INTO catalog_entities VALUES (?,?,?,?,?,?,?) "
                        "ON CONFLICT(entity_type,entity_id) DO UPDATE SET status='published',title=excluded.title,payload_json=excluded.payload_json,updated_at=excluded.updated_at",
                        (entity_type, entity_id, "published", item["title"], json.dumps(item["payload"],ensure_ascii=False), now, now))
                    db.execute("INSERT INTO geo_entities VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(entity_type,entity_id) DO UPDATE SET latitude=excluded.latitude,longitude=excluded.longitude,active=1,last_verified_at=excluded.last_verified_at,updated_at=excluded.updated_at",
                        (entity_type, entity_id, item["latitude"], item["longitude"], 120, 1, now, 100, 0, 0, now))
                db.commit()
            for item in targets:
                item.pop("payload",None)
        return targets

    def _root_routes(self, uid):
        mod = self.bot_module
        routes = []
        try:
            rows = mod.get_places_from_sheet("Маршруты")
        except (AttributeError, KeyError, TypeError):
            rows = list(mod.TABLE_CACHE.get("Маршруты", []))
        for item in rows or []:
            route_id = str(mod.route_key_of(item) or "").strip()
            if not route_id:
                continue
            points = mod.route_points_for(item)
            route_store=mod.route_store()
            entry = mod.route_user_progress(int(uid), route_id)
            progress = mod.route_core.route_progress(points, entry)
            routes.append({"route_id":route_id,
                "title":str(mod.pick(item,"Название",default="Маршрут")),
                "description":str(mod.pick(item,"Описание",default="")),
                "length":str(mod.pick(item,"Длина",default="")),
                "difficulty":str(mod.pick(item,"Сложность",default="")),
                "map_url":str(mod.pick(item,"Ссылка на карту",default="")),
                "checkins_available":bool(points),"progress":progress,
                "points":[{"point_id":str(p["point_id"]),"title":str(p.get("title") or "Точка"),
                    "description":str(p.get("description") or ""),"order":int(p.get("order") or 0),
                    "mandatory":bool(p.get("mandatory",True)),"visited":p["point_id"] in set(entry.get("visited") or []),
                    "qr_id":route_store.active_qr_id(route_id,str(p["point_id"])) if route_store else None,
                    "qr_available":bool(route_store and route_store.has_active_qr(route_id,str(p["point_id"]))),
                    "radius_m":int(p.get("radius_m") or 150)} for p in points]})
        return routes

    def _root_events(self, uid):
        mod = self.bot_module
        items = mod.events_hub.get_approved_upcoming_events(mod.EVENTS_HUB, mod.TABLE_CACHE.get("События", []))
        registrations = mod.EVENTS_HUB.setdefault("miniapp_registrations", {})
        rows = []
        for event in items:
            event_id = str(event.get("id") or "")
            if not event_id: continue
            per_user = registrations.get(event_id, {})
            mine = per_user.get(str(uid), {})
            rows.append({"event_id":event_id,"type":event.get("category") or "event",
                "title":event.get("title") or "Событие","description":event.get("description") or "",
                "starts_at":f"{event.get('date','')}T{event.get('time','00:00')}:00",
                "ends_at":f"{event.get('date','')}T{event.get('time','00:00')}:00",
                "address":event.get("place") or "Севастополь","capacity":None,
                "registration_mode":"open","checkin_mode":"none","status":"published",
                "registered_count":sum(1 for r in per_user.values() if r.get("status")=="registered"),
                "my_registration":mine.get("status")})
        return rows

    def _dispatch_main(self, method, path, body, identity_or_uid):
        identity = identity_or_uid if isinstance(identity_or_uid,dict) else {"telegram_id":int(identity_or_uid),"username":"","display_name":""}
        uid = int(identity["telegram_id"])
        p = self._ensure_main_passport(identity)
        if isinstance(p,dict):
            identity["username"] = identity.get("username") or p.get("username","")
            identity["display_name"] = identity.get("display_name") or p.get("name","")
        self.store.ensure_user(uid, identity.get("username",""), identity.get("display_name",""))
        if isinstance(p,dict):
            self._sync_main_passport_to_store(uid,p)
        if method == "GET" and path == "/api/me/export":
            data=self.store.export_user_data(uid)
            bot_passport=self.bot_module.PASSPORTS.get(uid)
            data["main_bot_passport"]=json.loads(json.dumps(bot_passport,ensure_ascii=False)) if isinstance(bot_passport,dict) else None
            route_db=self.bot_module.route_store()
            data["route_data"]=route_db.export_user_data(uid) if route_db else None
            return 200,{"ok":True,"data":data}
        if method == "POST" and path == "/api/me/forget":
            if body.get("confirm")!="DELETE":
                raise HttpError(400,"Type DELETE to confirm personal data erasure")
            result=self.bot_module.forget_user(uid)
            if self.bot_module.save_state() is False:
                raise HttpError(503,"Main bot state could not be saved; contact support before retrying")
            self.store.erase_user_data(uid,actor_id=uid,preserve_membership=(result=="anonymized"))
            return 200,{"ok":True,"status":result,"message":"Personal data erasure processed. Historical club accounting is retained only where required."}
        if method == "GET" and path == "/api/passport/qr":
            _, user = self._main_user(uid)
            if user["membership"]=="none":
                raise HttpError(403,"Active CITY CODE membership is required for a member pass")
            token,expires_at=self._issue_member_pass(uid,120)
            return 200,{"ok":True,"token":token,"image":_qr_svg_data_uri(token),"expires_at":expires_at}
        if method == "POST" and path == "/api/privileges/redeem":
            token=str(body.get("member_pass") or "")
            pass_data=self._validate_member_pass(token)
            if not pass_data:
                raise HttpError(403,"Member pass QR is invalid, expired or already used")
            member_id=int(pass_data["telegram_id"])
            member=self.bot_module.PASSPORTS.get(member_id)
            if not isinstance(member,dict) or not self.bot_module.is_member_active(member_id):
                raise HttpError(403,"Active CITY CODE membership is required")
            self.store.ensure_user(member_id,str(member.get("username") or ""),str(member.get("name") or ""))
            self._sync_main_passport_to_store(member_id,member)
            privilege_id=str(body.get("privilege_id") or "").strip()
            branch_id=str(body.get("branch_id") or "").strip()
            idempotency_key=str(body.get("idempotency_key") or secrets.token_urlsafe(24)).strip()
            if not privilege_id or not branch_id or len(idempotency_key)>128:
                raise HttpError(400,"privilege_id, branch_id and a valid idempotency key are required")
            result=self.store.redeem_privilege(
                privilege_id,branch_id,member_id,method="employee_confirm",
                idempotency_key=idempotency_key,actor_id=uid
            )
            if not result.get("ok"):
                reason=str(result.get("reason") or "redemption_not_accepted")
                return 409,{"ok":False,"error":f"Privilege redemption rejected: {reason}","reason":reason}
            self._member_pass_tokens.pop(pass_data["nonce"],None)
            return 200,{"ok":True,**result}
        if method == "GET" and path == "/api/checkin-targets":
            return 200,{"ok":True,"targets":self._source_checkin_targets()}
        if method == "GET" and path == "/api/routes":
            return 200,{"ok":True,"routes":self._root_routes(uid)}
        if method == "GET" and path == "/api/events":
            _, stored = super().dispatch(method,path,body,uid)
            merged = {e["event_id"]:e for e in stored.get("events",[])}
            for event in self._root_events(uid): merged.setdefault(event["event_id"],event)
            return 200,{"ok":True,"events":list(merged.values())}
        if method == "POST" and path == "/api/events/register":
            event_id=str(body.get("event_id") or "")
            if any(e["event_id"]==event_id for e in self._root_events(uid)):
                registrations=self.bot_module.EVENTS_HUB.setdefault("miniapp_registrations",{})
                per_user=registrations.setdefault(event_id,{})
                action=str(body.get("action") or "register")
                if action not in {"register","cancel"}:
                    raise HttpError(400,"Unknown event registration action")
                if action=="cancel":
                    per_user.pop(str(uid),None); status="cancelled"
                else:
                    per_user[str(uid)]={"status":"registered","registered_at":datetime.now(timezone.utc).isoformat()}; status="registered"
                if self.bot_module.save_state() is False:
                    raise HttpError(503,"Event registration save failed; please retry")
                return 200,{"ok":True,"status":status}
        if method == "POST" and path == "/api/routes/qr":
            if not self.bot_module.is_admin(uid):
                raise HttpError(403,"Bot administrator permission required")
            route_id=str(body.get("route_id") or "").strip()
            point_id=str(body.get("point_id") or "").strip()
            try:
                ttl=int(body.get("ttl_seconds",600))
            except (TypeError,ValueError) as exc:
                raise HttpError(400,"ttl_seconds must be an integer") from exc
            if not 60<=ttl<=86400:
                raise HttpError(400,"ttl_seconds must be between 60 and 86400")
            mod=self.bot_module
            route_item=next((r for r in mod.get_places_from_sheet("Маршруты") if str(mod.route_key_of(r))==route_id),None)
            point=next((p for p in mod.route_points_for(route_item or {}) if str(p.get("point_id"))==point_id),None)
            route_db=mod.route_store()
            if not route_item or not point or not route_db:
                raise HttpError(404,"Published route point not found or route storage unavailable")
            try:
                qr_id,token,_=route_db.issue_qr(route_id=route_id,point_id=point_id,ttl_seconds=ttl)
            except ValueError as exc:
                raise HttpError(400,str(exc)) from exc
            expires_at=(datetime.now(timezone.utc)+timedelta(seconds=ttl)).strftime("%Y-%m-%dT%H:%M:%SZ")
            image=_qr_svg_data_uri("qr_"+token)
            route_db.log_event("ROUTE_QR_ISSUED",user_id=uid,route_id=route_id,point_id=point_id,method="qr",result="issued",details={"qr_id":qr_id,"expires_at":expires_at})
            return 201,{"ok":True,"qr_id":qr_id,"token":token,"image":image,"expires_at":expires_at}
        if method == "POST" and path == "/api/routes/qr/revoke":
            if not self.bot_module.is_admin(uid):
                raise HttpError(403,"Bot administrator permission required")
            qr_id=str(body.get("qr_id") or "").strip()
            if not qr_id:
                raise HttpError(400,"qr_id is required")
            route_db=self.bot_module.route_store()
            changed=route_db.revoke_qr(qr_id) if route_db else False
            if changed and route_db:
                route_db.log_event("ROUTE_QR_REVOKED",user_id=uid,method="qr",result="revoked",details={"qr_id":qr_id})
            return 200,{"ok":True,"revoked":changed}
        if method == "POST" and path == "/api/routes/checkins":
            route_id=str(body.get("route_id") or "").strip()
            point_id=str(body.get("point_id") or "").strip()
            method_name=str(body.get("method") or "gps")
            if method_name!="gps":
                raise HttpError(400,"Route attendance is GPS-verified; QR is an additional point token, not a GPS substitute")
            passport=self.bot_module.PASSPORTS.get(uid,{})
            if not passport.get("consent_geo_at"):
                raise HttpError(403,"GPS consent is required in Passport privacy settings")
            try:
                latitude=float(body["lat"]);longitude=float(body["lon"])
                accuracy=float(body.get("accuracy_m",0) or 0)
            except (KeyError,TypeError,ValueError) as exc:
                raise HttpError(400,"lat, lon and valid accuracy_m are required") from exc
            if not all(math.isfinite(v) for v in (latitude,longitude,accuracy)) or not (-90<=latitude<=90 and -180<=longitude<=180) or accuracy<0:
                raise HttpError(400,"GPS coordinates or accuracy are invalid")
            mod=self.bot_module
            route_item=next((r for r in mod.get_places_from_sheet("Маршруты") if str(mod.route_key_of(r))==route_id),None)
            point=next((p for p in mod.route_points_for(route_item or {}) if str(p.get("point_id"))==point_id),None)
            if not route_item or not point:
                raise HttpError(404,"Published route point not found; check RoutePoints source data")
            qr_token=str(body.get("qr_token") or "").strip()
            if qr_token:
                route_db=mod.route_store()
                qr=route_db.resolve_qr(qr_token) if route_db else None
                if not qr or qr.get("route_id")!=route_id or qr.get("point_id")!=point_id:
                    if route_db:
                        route_db.log_event("ROUTE_QR_REDEEM_REJECTED",user_id=uid,route_id=route_id,
                                           point_id=point_id,method="qr",result="invalid_or_mismatch")
                    raise HttpError(403,"QR invalid, revoked, or for a different route point")
                route_db.mark_qr_installed(qr["qr_code_id"])
                route_db.log_event("ROUTE_QR_REDEEM",user_id=uid,route_id=route_id,
                                   point_id=point_id,method="qr",result="valid")
            if accuracy>150:
                route_db=mod.route_store()
                if route_db:
                    mandatory=[p["point_id"] for p in mod.route_points_for(route_item) if p.get("mandatory",True)]
                    route_db.record_checkin(user_id=uid,username=str(identity.get("username") or ""),
                        route_id=route_id,point_id=point_id,method="gps",verified=False,
                        reason="gps_accuracy_low",xp=0,points_total=len(mandatory),mandatory_point_ids=mandatory)
                return 200,{"ok":True,"checkin":{"ok":False,"reason":"gps_accuracy_low","xp":0}}
            result=mod.route_checkin(uid,str(identity.get("username") or ""),route_item,point_id,latitude,longitude,method="gps")
            if result.get("ok") and result.get("checkin_id"):
                try:
                    self.store.record_route_evidence(
                        uid,route_id,point_id,source_checkin_id=str(result["checkin_id"]),actor_id=uid
                    )
                except Exception:
                    # The accepted route visit and its XP live in the canonical
                    # route/bot state. A referral mirror failure must not undo it.
                    LOG.exception("Could not mirror accepted route visit into referral evidence store")
            _,user=self._main_user(uid)
            return 200,{"ok":True,"checkin":result,"passport":{"telegram_id":uid,"xp":user["xp"],"rank":user["rank"],"passport_id":user["passport_id"]}}
        if method == "POST" and path == "/api/checkins" and str(body.get("entity_type"))=="event":
            event_id=str(body.get("entity_id") or "")
            with self.store._db() as db:
                auxiliary_event=db.execute("SELECT status FROM events WHERE event_id=?",(event_id,)).fetchone()
            if not auxiliary_event or auxiliary_event["status"]!="published":
                raise HttpError(403,"Attendance for existing bot events is confirmed by the organizer")
        if path in {"/api/me", "/api/passport", "/api/privacy", "/api/activity", "/api/profile"}:
            p, user = self._main_user(uid)
            profile = p.setdefault("profile", {})
            if method == "GET" and path == "/api/me":
                return 200, {"ok":True, "user":user}
            if method == "GET" and path in {"/api/passport", "/api/privacy"}:
                return 200, {"ok":True,"passport":{"passport_id":p.get("passport_id"),
                    "display_name":p.get("name",""),"created_at":p.get("created_at"),"xp":user["xp"],
                    "level":user["level"],"rank":user["rank"],"membership":user["membership"],
                    "membership_until":p.get("member_until"),"public_profile":bool(p.get("public_profile",False)),
                    "consent_geo":bool(p.get("consent_geo_at")),
                    "consent_public_content":bool(p.get("consent_public_content_at")),
                    "consent_notifications":bool(p.get("consent_notifications_at")),"profile":profile}}
            if method == "POST" and path == "/api/profile":
                changes = body.get("profile") if isinstance(body.get("profile"),dict) else {}
                allowed = {"city","bio","topics"}
                if set(changes)-allowed: raise HttpError(400,"Unsupported profile fields")
                clean={}
                for key,value in changes.items():
                    if key=="topics":
                        if not isinstance(value,list): raise HttpError(400,"topics must be a list")
                        clean[key]=[str(x)[:60] for x in value[:20]]
                    else: clean[key]=str(value or "")[:(80 if key=="city" else 500)]
                profile.update(clean)
                if self.bot_module.save_state() is False:
                    raise HttpError(503,"Passport save failed; please retry")
                return 200,{"ok":True,"passport":{"profile":profile}}
            if method == "POST" and path == "/api/privacy":
                mapping={"public_profile":"public_profile","consent_geo":"consent_geo_at",
                         "consent_public_content":"consent_public_content_at","consent_notifications":"consent_notifications_at"}
                now=datetime.now().isoformat()
                for key,col in mapping.items():
                    if key in body:
                        p[col]=(now if bool(body[key]) else None) if col.endswith("_at") else bool(body[key])
                if self.bot_module.save_state() is False:
                    raise HttpError(503,"Privacy setting save failed; please retry")
                return 200,{"ok":True,"privacy":{k:bool(p.get(col)) for k,col in mapping.items()}}
            if method == "GET" and path == "/api/activity":
                xp_rows=[]
                for row in p.get("xp_log",[])[:100]:
                    xp_rows.append({"occurred_at":row.get("ts") or row.get("timestamp"),
                        "event_type":row.get("action","XP"),"amount":int(row.get("amount") or 0),
                        "entity_type":"","entity_id":""})
                checks=[{"occurred_at":r.get("ts"),"status":"accepted","entity_type":"route",
                         "entity_id":str(r.get("point") or ""),"method":"bot"}
                        for r in p.get("checkins",[])[:100] if isinstance(r,dict)]
                auxiliary=self.store.user_activity(uid,viewer_id=uid)
                checks.extend(auxiliary.get("checkins",[]))
                route_factory=getattr(self.bot_module,"route_store",None) if self.bot_module else None
                route_db=route_factory() if callable(route_factory) else None
                if route_db:
                    checks.extend({"occurred_at":r["created_at"],"status":r["status"],"entity_type":"route_point",
                        "entity_id":f"{r['route_id']} · {r['point_id']}","method":r["method"],"distance_m":r["distance_m"],
                        "reason":r["reason"]} for r in route_db.user_checkins(uid,100))
                checks.sort(key=lambda row:str(row.get("occurred_at") or ""),reverse=True)
                return 200,{"ok":True,"xp":xp_rows,"checkins":checks[:100]}
        # Auxiliary workflows are served from ecosystem.sqlite3. Never accept XP values
        # supplied by the client; existing bot XP rules remain the only source of truth.
        body = dict(body or {})
        if path == "/api/events/create": body["xp_participant"] = 0; body["xp_referrer"] = 0
        if path in {"/api/events/publish", "/api/events/geofence"}:
            body["xp_reward"] = 0; body["xp_participant"] = 0; body["xp_referrer"] = 0
        if path == "/api/contributions/decision": body["xp_reward"] = 0
        if method == "POST" and path == "/api/checkins" and str(body.get("entity_type") or "") in {"location","venue_branch"}:
            current={(item["entity_type"],item["entity_id"]) for item in self._source_checkin_targets()}
            if (str(body.get("entity_type") or ""),str(body.get("entity_id") or "")) not in current:
                raise HttpError(404,"Target is no longer in the published bot catalog")
        status, result = super().dispatch(method, path, body, uid)
        if path == "/api/checkins" and isinstance(result,dict):
            try:
                _, user = self._main_user(uid)
                result["passport"]={"telegram_id":uid,"xp":user["xp"],"rank":user["rank"],"passport_id":user["passport_id"]}
                result["xp_awarded"]=0
            except HttpError:
                pass
        return status, result


class LimitedThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, *args, **kwargs):
        self._request_slots = threading.BoundedSemaphore(16)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self._request_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(10)
            super().process_request(request, client_address)
        except Exception:
            self._request_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "SevastopolMiniApp/1.0"
    sys_version = ""

    def _headers(self, content_type="application/json; charset=utf-8"):
        self.send_header("Content-Type",content_type)
        origin=self.headers.get("Origin","")
        allowed={item.strip() for item in os.getenv("MINIAPP_ALLOWED_ORIGINS","https://yurich-citycode.github.io").split(",") if item.strip()}
        if origin and origin in allowed:
            self.send_header("Access-Control-Allow-Origin",origin)
            self.send_header("Access-Control-Allow-Methods","GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers","Content-Type, X-Telegram-Init-Data")
            self.send_header("Access-Control-Max-Age","600")
            self.send_header("Vary","Origin")
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Permissions-Policy","camera=(self), microphone=(), geolocation=(self)")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: https:; connect-src 'self'; frame-ancestors 'self' https://web.telegram.org https://*.telegram.org; base-uri 'self'; form-action 'self'")

    def _json(self,status,payload):
        data=json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode("utf-8")
        self.send_response(status);self._headers();self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)

    def _identity_and_body(self):
        init_data=self.headers.get("X-Telegram-Init-Data","")
        length=int(self.headers.get("Content-Length","0") or 0)
        if length>MAX_BODY: raise HttpError(413,"Request body too large")
        raw=self.rfile.read(length) if length else b""
        body=self.server.api._parse_json(raw)
        identity=self.server.api._identity(init_data)
        return identity,body

    def do_OPTIONS(self):
        self.send_response(204)
        self._headers("text/plain; charset=utf-8")
        self.send_header("Content-Length","0")
        self.end_headers()

    def do_GET(self):
        path=urllib.parse.urlsplit(self.path).path
        if path=="/api/health":return self._json(200,{"ok":True,"service":"sevastopol-miniapp"})
        if path.startswith("/api/"):
            try:
                identity,body=self._identity_and_body()
                status,result=self.server.api.dispatch("GET",path,body,identity)
                return self._json(status,result)
            except HttpError as exc:return self._json(exc.status,{"ok":False,"error":exc.message,**exc.details})
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
            except KeyError as exc:return self._json(404,{"ok":False,"error":str(exc)})
            except ValueError as exc:return self._json(400,{"ok":False,"error":str(exc)})
            except (TypeError,OverflowError):return self._json(400,{"ok":False,"error":"Invalid input"})
            except sqlite3.IntegrityError:return self._json(409,{"ok":False,"error":"Conflict"})
            except Exception:
                LOG.exception("Unhandled API error")
                return self._json(500,{"ok":False,"error":"Internal server error"})
        return self._static(path)

    def do_POST(self):
        path=urllib.parse.urlsplit(self.path).path
        if not path.startswith("/api/"):
            return self._json(404,{"ok":False,"error":"Not found"})
        try:
            identity,body=self._identity_and_body()
            status,result=self.server.api.dispatch("POST",path,body,identity)
            return self._json(status,result)
        except HttpError as exc:return self._json(exc.status,{"ok":False,"error":exc.message,**exc.details})
        except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
        except KeyError as exc:return self._json(404,{"ok":False,"error":str(exc)})
        except ValueError as exc:return self._json(400,{"ok":False,"error":str(exc)})
        except (TypeError,OverflowError):return self._json(400,{"ok":False,"error":"Invalid input"})
        except sqlite3.IntegrityError:return self._json(409,{"ok":False,"error":"Conflict"})
        except Exception:
            LOG.exception("Unhandled API error")
            return self._json(500,{"ok":False,"error":"Internal server error"})

    def _static(self,path):
        relative="index.html" if path in {"/","/app","/app/"} else path.lstrip("/")
        if relative.startswith("app/"): relative=relative[4:]
        requested=(APP_DIR/relative).resolve()
        if not requested.is_relative_to(APP_DIR.resolve()) or not requested.is_file():
            return self._json(404,{"ok":False,"error":"Not found"})
        raw=requested.read_bytes();kind=mimetypes.guess_type(str(requested))[0] or "application/octet-stream"
        if kind.startswith("text/") or kind in {"application/javascript","application/json"}:kind+="; charset=utf-8"
        self.send_response(200);self._headers(kind);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)

    def log_message(self,fmt,*args):
        # No URL query, request body, auth header, or user identity in logs.
        LOG.info("%s %s",self.command,urllib.parse.urlsplit(self.path).path)


def create_server(host="127.0.0.1", port=8787, *, bot_module=None, loop=None):
    if bot_module is None or loop is None:
        raise RuntimeError("Mini App API must run inside the main bot process to share canonical passport state")
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise RuntimeError("Mini App API must bind to loopback behind an HTTPS reverse proxy")
    token = os.getenv("TG_TOKEN", "").strip() or os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("TG_TOKEN is required for Mini App initData validation")
    db_path = _validated_main_db_path(os.getenv("ECOSYSTEM_DB_PATH", "/data/ecosystem.sqlite3"))
    bootstrap = os.getenv("ECOSYSTEM_BOOTSTRAP_TOKEN", "") or secrets.token_urlsafe(48)
    store = EcosystemStore(db_path, bootstrap_token=bootstrap)
    if bot_module is not None:
        owner_ids = bot_module.all_owner_ids()
        if owner_ids:
            try:
                store.bootstrap_owner(int(owner_ids[0]), bootstrap)
                LOG.info("Mini App owner role initialized from the configured bot owner")
            except PermissionError as exc:
                if "already configured" not in str(exc):
                    raise
    api = MainBotAPI(store, token, bot_module=bot_module, loop=loop)
    server = LimitedThreadingHTTPServer((host, int(port)), Handler)
    server.daemon_threads = True
    server.api = api
    return server
