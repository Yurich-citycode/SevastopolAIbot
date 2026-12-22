#!/usr/bin/env python3
"""TEST-only HTTP shell for the City Passport Mini App and ecosystem services.

This server deliberately refuses to start outside TEST_MODE, uses only the
explicit TEST_BOT_TOKEN, and requires a dedicated ECOSYSTEM_DB_PATH. It is not
an alternative production bot process or a cutover from bot_state.json.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
from datetime import datetime, timedelta, timezone
import io
import hmac
import json
import logging
import mimetypes
import os
import secrets
import sqlite3
import sys
import time
import urllib.parse
import qrcode
from qrcode.image.svg import SvgPathImage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dotenv import load_dotenv

try:
    from .ecosystem_store import EcosystemStore
    from . import passport_rules
except ImportError:  # direct script execution inside citycode_clone/
    from ecosystem_store import EcosystemStore
    import passport_rules

BASE_DIR = Path(__file__).resolve().parent
APP_DIR = BASE_DIR / "miniapp" / "app"
MAX_BODY = 32 * 1024
MAX_AUTH_AGE = 24 * 60 * 60
LOG = logging.getLogger("ecosystem_http")


def _validated_test_db_path(raw: str) -> Path:
    if not raw.strip(): raise RuntimeError("ECOSYSTEM_DB_PATH must point to a dedicated TEST database")
    candidate=Path(raw).expanduser()
    if not candidate.is_absolute(): raise RuntimeError("ECOSYSTEM_DB_PATH must be absolute")
    resolved=candidate.resolve()
    state=os.getenv("STATE_FILE","").strip()
    if state and resolved==Path(state).expanduser().resolve(): raise RuntimeError("ecosystem DB must not reuse bot STATE_FILE")
    if resolved.name!="ecosystem-test.sqlite3": raise RuntimeError("TEST database filename must be ecosystem-test.sqlite3")
    if resolved==Path("/var/lib/sevastopol-ai-bot/bot_state.json").resolve(): raise RuntimeError("ecosystem DB must not reuse production bot state")
    return resolved


class HttpError(Exception):
    def __init__(self, status: int, message: str, details=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.details = details or {}


class EcosystemAPI:
    def __init__(self, store: EcosystemStore, bot_token: str):
        if not bot_token or ":" not in bot_token:
            raise ValueError("TEST_BOT_TOKEN is required")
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
        if method == "GET" and path == "/api/partners":
            return 200,{"ok":True,"partners":self.store.public_venues()}
        if method == "GET" and path == "/api/perks":
            return 200,{"ok":True,"perks":self.store.active_privileges()}
        if method == "GET" and path == "/api/growth":
            roles={r["role"] for r in self.store.user_roles(uid)}
            if not roles.intersection({"verified_creator","campaign_partner","owner","admin"}):
                raise HttpError(403,"Creator/partner workspace role required")
            campaigns=self.store.owned_campaigns(uid)
            return 200,{"ok":True,"campaigns":campaigns,"referrals":self.store.referral_summary(uid)}
        if method == "GET" and path == "/api/workspace":
            return 200,{"ok":True,"workspace":self.store.workspace_summary(uid)}
        if method == "GET" and path == "/api/admin/summary":
            return 200,{"ok":True,"summary":self.store.admin_summary(uid)}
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
            image=qrcode.make(qr["token"],image_factory=SvgPathImage,box_size=8,border=2)
            output=io.BytesIO();image.save(output)
            return 201,{"ok":True,"qr_id":qr["qr_id"],"token":qr["token"],"image":"data:image/svg+xml;base64,"+base64.b64encode(output.getvalue()).decode("ascii"),"expires_at":expires_at}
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
        if path == "/api/contributions":
            consent=body.get("consent_public",False)
            if not isinstance(consent,bool): raise HttpError(400,"consent_public must be boolean")
            cid=self.store.create_contribution(uid,str(body.get("entity_type") or ""),str(body.get("entity_id") or ""),
                str(body.get("kind") or "note"),text=str(body.get("text") or ""),
                telegram_file_id=str(body.get("telegram_file_id") or ""),
                photo_url=str(body.get("photo_url") or ""),consent_public=consent)
            return 201,{"ok":True,"contribution_id":cid}
        if path == "/api/creator/applications":
            if body.get("consent") is not True: raise HttpError(400,"explicit application consent is required")
            links=body.get("links") or []; topics=body.get("topics") or []
            if not isinstance(links,list) or not isinstance(topics,list) or len(links)>10 or len(topics)>20:
                raise HttpError(400,"invalid application fields")
            application_id=self.store.create_creator_application(uid,brand_name=str(body.get("brand_name") or "")[:120],
                links=[str(x)[:300] for x in links],topics=[str(x)[:80] for x in topics],
                city=str(body.get("city") or "")[:80],contact=str(body.get("contact") or "")[:120],consent=True)
            return 201,{"ok":True,"application_id":application_id}
        if path == "/api/referrals/attribute":
            code=str(body.get("code") or "")[:128]
            with self.store._db() as db:
                campaign=db.execute("SELECT owner_id FROM campaigns WHERE code=? AND status='active'",(code,)).fetchone()
            if not campaign: return 200,{"ok":False,"attributed":False}
            attributed=self.store.attribute_referral(uid,int(campaign["owner_id"]),code,actor_id=uid)
            return 200,{"ok":True,"attributed":bool(attributed),"reward_xp":0}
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


class Handler(BaseHTTPRequestHandler):
    server_version = "EcosystemTest/1.0"
    sys_version = ""

    def _headers(self, content_type="application/json; charset=utf-8"):
        self.send_header("Content-Type",content_type)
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

    def do_GET(self):
        path=urllib.parse.urlsplit(self.path).path
        if path=="/api/health":return self._json(200,{"ok":True,"service":"ecosystem-test"})
        if path.startswith("/api/"):
            try:
                identity,body=self._identity_and_body()
                status,result=self.server.api.dispatch("GET",path,body,identity["telegram_id"])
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
            status,result=self.server.api.dispatch("POST",path,body,identity["telegram_id"])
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


def create_server(host="127.0.0.1",port=8787):
    if os.getenv("TEST_MODE")!="1":raise RuntimeError("Refusing to run ecosystem HTTP service unless TEST_MODE=1")
    resolved=_validated_test_db_path(os.getenv("ECOSYSTEM_DB_PATH",""))
    token=os.getenv("TEST_BOT_TOKEN","").strip()
    if not token:raise RuntimeError("Set TEST_BOT_TOKEN; live BOT_TOKEN fallback is intentionally disabled")
    store=EcosystemStore(resolved,bootstrap_token=os.getenv("ECOSYSTEM_BOOTSTRAP_TOKEN"))
    server=ThreadingHTTPServer((host,int(port)),Handler)
    server.daemon_threads=True
    server.api=EcosystemAPI(store,token)
    return server


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host",default=os.getenv("ECOSYSTEM_HTTP_HOST","127.0.0.1"))
    parser.add_argument("--port",type=int,default=int(os.getenv("ECOSYSTEM_HTTP_PORT","8787")))
    parser.add_argument("--env-file",default=os.getenv("ECOSYSTEM_ENV_FILE",""))
    parser.add_argument("--bootstrap-owner",type=int,default=None,help="one-time owner bootstrap; requires ECOSYSTEM_BOOTSTRAP_TOKEN")
    args=parser.parse_args()
    if args.env_file:load_dotenv(args.env_file,override=False)
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    if args.bootstrap_owner is not None:
        if os.getenv("TEST_MODE")!="1":raise SystemExit("Refusing bootstrap unless TEST_MODE=1")
        secret=os.getenv("ECOSYSTEM_BOOTSTRAP_TOKEN","")
        if not secret:raise SystemExit("ECOSYSTEM_BOOTSTRAP_TOKEN is required")
        try: resolved=_validated_test_db_path(os.getenv("ECOSYSTEM_DB_PATH",""))
        except RuntimeError as exc: raise SystemExit(str(exc)) from exc
        store=EcosystemStore(resolved,bootstrap_token=secret)
        store.bootstrap_owner(args.bootstrap_owner,secret)
        print(f"TEST owner bootstrapped for Telegram ID {args.bootstrap_owner}; secret not displayed")
        return
    server=create_server(args.host,args.port)
    LOG.info("TEST ecosystem HTTP listening on %s:%s",args.host,args.port)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()


if __name__=="__main__":main()
