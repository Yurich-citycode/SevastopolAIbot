from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import hashlib
import hmac
import json
import threading
import time
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from ecosystem_http import Handler, HttpError, MainBotAPI, create_server
from ecosystem_store import EcosystemStore
from route_store import RouteStore
import sevastopolaibot as main_bot


class FakeEvents:
    @staticmethod
    def get_approved_upcoming_events(hub, sheet_rows):
        return [{"id":"ev-main-1","title":"Bot event","date":"2027-01-10","time":"12:00",
                 "place":"Sevastopol","category":"meetup","status":"posted"}]


class FakeBot:
    def __init__(self):
        self.PASSPORTS={42:{"passport_id":"CC-000042","name":"Existing User","xp":480,
            "status":"MEMBER","member_plan":"basic","member_until":"2099-01-01T00:00:00",
            "profile":{"city":"Севастополь","bio":""},"xp_log":[{"ts":"2026-12-01T10:00:00","action":"OLD_RULE","amount":25}],
            "checkins":[]}}
        self.EVENTS_HUB={"items":{}}
        self.TABLE_CACHE={"События":[]}
        self.events_hub=FakeEvents()
        self.saved=0
        self.route_db=None
    def all_owner_ids(self): return [42]
    def is_admin(self, uid): return int(uid)==42
    def is_member_active(self, uid): return True
    def calculate_level(self, xp): return xp//200
    def get_rank(self, xp): return "Main rank" if xp>=400 else "Guest"
    def save_state(self): self.saved+=1; return True
    def award_campaign_xp(self,user_id,amount,*,campaign_id,qualified_event_id,beneficiary):
        passport=self.PASSPORTS.get(int(user_id))
        if not passport:
            return {"ok":False,"reason":"passport_missing"}
        key=hashlib.sha256(f"{campaign_id}:{qualified_event_id}:{beneficiary}".encode()).hexdigest()
        awards=passport.setdefault("campaign_xp_awards",{})
        if key in awards:
            return {"ok":True,"applied":False,"duplicate":True,"amount":awards[key]["amount"]}
        awards[key]={"campaign_id":campaign_id,"qualified_event_id":qualified_event_id,
                     "beneficiary":beneficiary,"amount":int(amount)}
        passport["xp"]=int(passport.get("xp") or 0)+int(amount)
        passport.setdefault("xp_log",[]).append({"action":"QUALIFIED_REFERRAL_"+beneficiary.upper(),
            "amount":int(amount),"actor":"campaign","meta":{"campaign_id":campaign_id,
            "qualified_event_id":qualified_event_id,"idempotency_key":key}})
        self.save_state()
        return {"ok":True,"applied":True,"duplicate":False,"amount":int(amount)}
    def route_store(self): return self.route_db
    def forget_user(self, uid):
        if self.route_db is not None:
            self.route_db.forget_user(uid)
        passport=self.PASSPORTS.get(int(uid))
        if passport is None: return "none"
        if passport.get("member_plan"):
            self.PASSPORTS[int(uid)]={"passport_id":passport.get("passport_id"),
                "name":"Удалён","member_plan":passport.get("member_plan"),
                "member_until":passport.get("member_until"),"status":"GUEST","pd_removed_at":"2026-12-23T00:00:00"}
            return "anonymized"
        self.PASSPORTS.pop(int(uid),None)
        return "deleted"
    def create_passport_if_not_exists(self,user): self.PASSPORTS[user.id]={"passport_id":"CC-new","name":user.full_name,"xp":10}







def test_route_referral_campaign_scope_matches_route_or_point_without_coordinates(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.bootstrap_owner(42,"x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    api.dispatch("GET","/api/me",{},7)

    status,route_campaign=api.dispatch("POST","/api/campaigns",{
        "kind":"general","scope_type":"route","scope_id":"route-harbour",
        "starts_at":"2026-01-01T00:00:00Z","ends_at":"2099-01-01T00:00:00Z",
        "qualification_event":"geo_checkin","inviter_xp":0,"invitee_xp":0,
    },42)
    assert status==201
    api.dispatch("POST","/api/referrals/attribute",{"code":route_campaign["code"]},7)

    wrong=store.record_route_evidence(
        7,"route-other","point-1",source_checkin_id="legacy-checkin-1",actor_id=7
    )
    assert wrong["qualified"] is False
    assert store.referral_summary(42)=={"bot_started":1}
    right=store.record_route_evidence(
        7,"route-harbour","point-2",source_checkin_id="legacy-checkin-2",actor_id=7
    )
    assert right["qualified"] is True
    assert store.referral_summary(42)=={"qualified":1}
    with store._db() as db:
        row=db.execute("SELECT latitude,longitude,accuracy_m FROM checkins WHERE checkin_id=?",
            (right["checkin_id"],)).fetchone()
        assert row["latitude"] is None and row["longitude"] is None and row["accuracy_m"] is None
    assert store.get_passport(7,viewer_id=7)["xp_balance"]==10



def test_role_directory_is_scoped_to_manage_roles_permission(tmp_path):
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.bootstrap_owner(42,"x"*40)
    store.ensure_user(7,"manager","Scoped manager")
    store.ensure_user(8,"other","Other user")
    store.grant_role(
        7,"organizer",granted_by=42,permissions=["view","manage_roles"],
        scope_type="event",scope_id="event-A",reason="Manage roles for event A"
    )
    store.grant_role(
        8,"contributor",granted_by=42,permissions=["view"],
        scope_type="event",scope_id="event-A",reason="Contributor on event A"
    )
    store.grant_role(
        8,"organizer",granted_by=42,permissions=["view"],
        scope_type="event",scope_id="event-B",reason="Organizer on event B"
    )
    visible=store.managed_roles(7)
    assert {row["scope_id"] for row in visible}=={"event-A"}
    assert {row["telegram_id"] for row in visible}=={7,8}
    assert len(store.managed_roles(42))>=len(visible)

def test_route_point_referral_campaign_scope_does_not_match_another_point(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.bootstrap_owner(42,"x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    api.dispatch("GET","/api/me",{},7)
    status,campaign=api.dispatch("POST","/api/campaigns",{
        "kind":"general","scope_type":"route_point","scope_id":"point-allowed",
        "starts_at":"2026-01-01T00:00:00Z","ends_at":"2099-01-01T00:00:00Z",
        "qualification_event":"geo_checkin","inviter_xp":0,"invitee_xp":0,
    },42)
    assert status==201
    api.dispatch("POST","/api/referrals/attribute",{"code":campaign["code"]},7)
    wrong=store.record_route_evidence(
        7,"route-harbour","point-other",source_checkin_id="checkin-other",actor_id=7
    )
    assert wrong["qualified"] is False
    right=store.record_route_evidence(
        7,"route-harbour","point-allowed",source_checkin_id="checkin-allowed",actor_id=7
    )
    assert right["qualified"] is True

def test_global_organizer_can_create_scoped_event_review_registrations_and_attendance(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.bootstrap_owner(42,"x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    api.dispatch("GET","/api/me",{},7)
    store.grant_role(
        7,"organizer",granted_by=42,permissions=["create"],
        scope_type="global",scope_id="",reason="Approved global event organizer"
    )
    status,created=api.dispatch("POST","/api/events/create",{
        "type":"community","title":"Harbour Meeting",
        "starts_at":"2098-01-10T10:00:00Z","ends_at":"2098-01-10T12:00:00Z",
        "capacity":10,"registration_mode":"request","checkin_mode":"manual",
    },7)
    assert status==201
    event_id=created["event_id"]
    organizer_roles=store.user_roles(7)
    scoped=next(r for r in organizer_roles if r["role"]=="organizer" and r["scope_id"]==event_id)
    assert {"publish","manage_registrations","manual_checkin"}.issubset(set(scoped["permissions"]))

    status,published=api.dispatch("POST","/api/events/publish",{
        "event_id":event_id,"status":"published"
    },7)
    assert status==200 and published["status"]=="published"

    status,registration=api.dispatch("POST","/api/events/register",{
        "event_id":event_id,"action":"register"
    },42)
    assert status==200 and registration["status"]=="requested"

    status,queue=api.dispatch("GET",f"/api/events/{event_id}/registrations",{},7)
    assert status==200 and queue["registrations"][0]["telegram_id"]==42

    status,decision=api.dispatch("POST","/api/events/registration/decision",{
        "event_id":event_id,"telegram_id":42,"approve":True,"reason":"Capacity checked"
    },7)
    assert status==200 and decision["changed"] is True

    status,attendance=api.dispatch("POST","/api/events/attendance/manual",{
        "event_id":event_id,"telegram_id":42,"reason":"Attended in person"
    },7)
    assert status==200 and attendance["attended"] is True
    with store._db() as db:
        row=db.execute("SELECT status FROM event_registrations WHERE event_id=? AND telegram_id=42",(event_id,)).fetchone()
        assert row["status"]=="attended"

def test_member_pass_qr_is_expiring_scoped_and_single_use_for_privilege_redemption(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.bootstrap_owner(42,"x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)

    status,venue=api.dispatch("POST","/api/venues",{"title":"Verified partner"},42)
    assert status==201
    store.set_venue_status(venue["venue_id"],actor_id=42,status="published",verified=True,reason="approved")
    status,branch=api.dispatch("POST","/api/venues/branches",{
        "venue_id":venue["venue_id"],"title":"Published branch","address":"Sevastopol"
    },42)
    assert status==201
    store.set_branch_status(branch["branch_id"],actor_id=42,status="published",reason="approved")
    status,perk=api.dispatch("POST","/api/venues/privileges",{
        "venue_id":venue["venue_id"],"title":"Member discount","benefit_type":"percent",
        "benefit_value":"5%","starts_at":"2026-01-01T00:00:00Z",
        "ends_at":"2099-01-01T00:00:00Z","branch_ids":[branch["branch_id"]],
    },42)
    assert status==201

    api.dispatch("GET","/api/me",{},7)
    store.grant_role(7,"venue_manager",granted_by=42,
        permissions=["view","manage_privileges"],scope_type="venue",scope_id=venue["venue_id"],
        reason="test employee access")

    status,member_pass=api.dispatch("GET","/api/passport/qr",{},42)
    assert status==200 and member_pass["image"].startswith("data:image/svg+xml;base64,")
    assert member_pass["token"]

    status,result=api.dispatch("POST","/api/privileges/redeem",{
        "member_pass":member_pass["token"],"privilege_id":perk["privilege_id"],
        "branch_id":branch["branch_id"],"idempotency_key":"redemption-once",
    },7)
    assert status==200 and result["ok"] is True and result["duplicate"] is False
    with store._db() as db:
        assert db.execute("SELECT count(*) FROM privilege_redemptions").fetchone()[0]==1

    denied=False
    try:
        api.dispatch("POST","/api/privileges/redeem",{
            "member_pass":member_pass["token"],"privilege_id":perk["privilege_id"],
            "branch_id":branch["branch_id"],"idempotency_key":"second-redemption",
        },7)
    except Exception as exc:
        from ecosystem_http import HttpError
        denied=isinstance(exc,HttpError) and exc.status==403
    assert denied

def test_venue_branch_and_privilege_workflows_are_scoped_and_unpublished(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)

    status,venue=api.dispatch("POST","/api/venues",{"title":"Test Coffee"},42)
    assert status==201 and venue["status"]=="draft"
    owner_roles=store.user_roles(42)
    scoped=next(r for r in owner_roles if r["role"]=="venue_manager")
    assert scoped["scope_type"]=="venue" and scoped["scope_id"]==venue["venue_id"]
    assert "manage_privileges" in scoped["permissions"]
    assert "publish" not in scoped["permissions"]

    status,branch=api.dispatch("POST","/api/venues/branches",{
        "venue_id":venue["venue_id"],"title":"Main branch","address":"Sevastopol",
        "latitude":44.6,"longitude":33.5,
    },42)
    assert status==201 and branch["status"]=="draft"

    status,perk=api.dispatch("POST","/api/venues/privileges",{
        "venue_id":venue["venue_id"],"title":"Member discount","benefit_type":"percent",
        "benefit_value":"5%","starts_at":"2026-01-01T00:00:00Z",
        "ends_at":"2099-01-01T00:00:00Z","branch_ids":[branch["branch_id"]],
    },42)
    assert status==201

    status,workspace=api.dispatch("GET","/api/workspace",{},42)
    venue_row=next(v for v in workspace["workspace"] if v.get("venue_id")==venue["venue_id"])
    assert venue_row["branches"][0]["branch_id"]==branch["branch_id"]

    denied=False
    try:
        api.dispatch("POST","/api/venues/branches",{
            "venue_id":venue["venue_id"],"title":"Foreign branch"
        },7)
    except Exception as exc:
        denied=isinstance(exc,PermissionError)
    assert denied

    denied_publish=False
    try:
        store.create_branch(
            "branch-published",venue["venue_id"],"Must remain reviewed",actor_id=42,
            status="published"
        )
    except PermissionError:
        denied_publish=True
    assert denied_publish

def test_campaign_attribution_rewards_are_applied_to_canonical_passports_once(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.bootstrap_owner(42,"x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)

    payload={
        "kind":"general","scope_type":"global",
        "starts_at":"2026-01-01T00:00:00Z","ends_at":"2099-01-01T00:00:00Z",
        "qualification_event":"approved_contribution","inviter_xp":5,"invitee_xp":7,
    }
    status,created=api.dispatch("POST","/api/campaigns",payload,42)
    assert status==201
    assert created["deep_link"].endswith("?start=camp_"+created["code"])

    api.dispatch("GET","/api/me",{},7)
    status,attributed=api.dispatch("POST","/api/referrals/attribute",{"code":created["code"]},7)
    assert status==200 and attributed["attributed"] is True
    assert store.referral_summary(42)=={"bot_started":1}
    assert bot.PASSPORTS[42]["xp"]==480
    assert bot.PASSPORTS[7]["xp"]==10

    store.add_catalog_entity("location","loc-campaign","Harbour",actor_id=42,status="published")
    contribution_id=store.create_contribution(
        7,"location","loc-campaign","note",text="A verified local note"
    )
    store.moderate_contribution(
        contribution_id,moderator_id=42,approve=True,reason="Reviewed and approved"
    )
    assert store.referral_summary(42)=={"reward_pending":1}
    assert store.pending_referral_rewards(7)
    api._reconcile_pending_referral_rewards()
    assert store.referral_summary(42)=={"reward_issued":1}
    assert bot.PASSPORTS[42]["xp"]==485
    assert bot.PASSPORTS[7]["xp"]==17
    # Reconciliation after a duplicate request/restart never pays twice.
    api._reconcile_pending_referral_rewards()
    assert bot.PASSPORTS[42]["xp"]==485
    assert bot.PASSPORTS[7]["xp"]==17
    assert store.pending_referral_rewards(7)==[]
    # Auxiliary XP projection is deliberately unchanged.
    assert store.get_passport(42,viewer_id=42)["xp_balance"]==480
    assert store.get_passport(7,viewer_id=7)["xp_balance"]==10


def test_main_bot_campaign_award_has_durable_idempotency_and_rolls_back_on_save_failure(monkeypatch):
    original=main_bot.PASSPORTS
    try:
        main_bot.PASSPORTS={9001:{"passport_id":"CC-009001","name":"Campaign test","xp":100,"xp_log":[]}}
        monkeypatch.setattr(main_bot,"save_state",lambda:True)
        monkeypatch.setattr(main_bot,"maybe_unlock_citycode_grant",lambda uid:False)
        first=main_bot.award_campaign_xp(9001,25,campaign_id="camp-A",
            qualified_event_id="checkin-A",beneficiary="invitee")
        second=main_bot.award_campaign_xp(9001,25,campaign_id="camp-A",
            qualified_event_id="checkin-A",beneficiary="invitee")
        assert first["applied"] is True
        assert second["duplicate"] is True
        assert main_bot.PASSPORTS[9001]["xp"]==125
        assert len(main_bot.PASSPORTS[9001]["xp_log"])==1

        main_bot.PASSPORTS[9002]={"passport_id":"CC-009002","name":"Rollback test","xp":50,"xp_log":[]}
        monkeypatch.setattr(main_bot,"save_state",lambda:False)
        failed=main_bot.award_campaign_xp(9002,10,campaign_id="camp-B",
            qualified_event_id="checkin-B",beneficiary="inviter")
        assert failed["ok"] is False
        assert main_bot.PASSPORTS[9002]["xp"]==50
        assert main_bot.PASSPORTS[9002].get("campaign_xp_awards")=={}
    finally:
        main_bot.PASSPORTS=original


def test_campaign_start_payload_does_not_trigger_legacy_join_referral():
    assert main_bot.parse_start_payload("/start camp_AbCdEf_123")==(
        None,"camp_AbCdEf_123"
    )
    assert main_bot.parse_start_payload("/start ref_42")== (42,None)

def test_http_server_requires_main_bot_context_and_loopback(tmp_path,monkeypatch):
    import pytest
    bot=FakeBot(); loop=SimpleNamespace(is_running=lambda:True)
    monkeypatch.setenv("TG_TOKEN","123456:token")
    monkeypatch.setenv("ECOSYSTEM_DB_PATH",str(tmp_path/"ecosystem.sqlite3"))
    with pytest.raises(RuntimeError,match="inside the main bot"):
        create_server("127.0.0.1",0)
    with pytest.raises(RuntimeError,match="loopback"):
        create_server("0.0.0.0",0,bot_module=bot,loop=loop)
    server=create_server("127.0.0.1",0,bot_module=bot,loop=loop)
    try:
        assert server.server_address[0]=="127.0.0.1"
        assert server.server_address[1]>0
    finally:
        server.server_close()


def test_miniapp_passport_reads_and_writes_main_bot_state(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.ensure_user(42,"","Existing User")
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    status,result=api.dispatch("GET","/api/me",{},42)
    assert status==200
    assert result["user"]["xp"]==480
    assert result["user"]["rank"]=="Main rank"
    assert result["user"]["membership"]=="basic"

    status,result=api.dispatch("POST","/api/profile",{"profile":{"city":"Балаклава","bio":"Люблю маршруты","topics":["походы"]}},42)
    assert status==200 and bot.PASSPORTS[42]["profile"]["city"]=="Балаклава"
    status,result=api.dispatch("POST","/api/privacy",{"public_profile":True,"consent_geo":True},42)
    assert status==200 and bot.PASSPORTS[42]["public_profile"] is True
    assert bot.PASSPORTS[42]["consent_geo_at"]
    assert bot.saved==2


def _signed_init_data(uid, token):
    fields={"auth_date":str(int(time.time())),"query_id":"test-query",
            "user":json.dumps({"id":uid,"first_name":"Existing User","username":"existing"},separators=(",",":"))}
    check="\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret=hmac.new(b"WebAppData",token.encode(),hashlib.sha256).digest()
    fields["hash"]=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
    return "&".join(f"{k}={urllib.parse.quote(v,safe='')}" for k,v in fields.items())


def test_http_miniapp_roundtrip_binds_identity_and_main_state(tmp_path):
    bot=FakeBot(); token="123456:token"
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.ensure_user(42,"existing","Existing User")
    loop=__import__("asyncio").new_event_loop()
    loop_thread=threading.Thread(target=lambda: ( __import__("asyncio").set_event_loop(loop), loop.run_forever()),daemon=True)
    loop_thread.start()
    api=MainBotAPI(store,token,bot_module=bot,loop=loop)
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler); server.api=api
    server_thread=threading.Thread(target=server.serve_forever,daemon=True); server_thread.start()
    root=f"http://127.0.0.1:{server.server_port}"
    headers={"X-Telegram-Init-Data":_signed_init_data(42,token)}
    try:
        req=urllib.request.Request(root+"/api/me",headers=headers)
        with urllib.request.urlopen(req,timeout=4) as response:
            assert json.loads(response.read())["user"]["xp"]==480
        payload=json.dumps({"profile":{"bio":"Written through HTTP"}}).encode()
        req=urllib.request.Request(root+"/api/profile",data=payload,headers=headers,method="POST")
        with urllib.request.urlopen(req,timeout=4) as response:
            assert json.loads(response.read())["passport"]["profile"]["bio"]=="Written through HTTP"
        req=urllib.request.Request(root+"/api/passport",headers=headers)
        with urllib.request.urlopen(req,timeout=4) as response:
            assert json.loads(response.read())["passport"]["profile"]["bio"]=="Written through HTTP"
        with urllib.request.urlopen(root+"/",timeout=4) as response:
            assert b"City Passport" in response.read()
        preflight=urllib.request.Request(root+"/api/me",method="OPTIONS",headers={
            "Origin":"https://yurich-citycode.github.io",
            "Access-Control-Request-Method":"GET",
            "Access-Control-Request-Headers":"x-telegram-init-data",
        })
        with urllib.request.urlopen(preflight,timeout=4) as response:
            assert response.status==204
            assert response.headers["Access-Control-Allow-Origin"]=="https://yurich-citycode.github.io"
            assert "X-Telegram-Init-Data" in response.headers["Access-Control-Allow-Headers"]
        denied=urllib.request.Request(root+"/api/me",method="OPTIONS",headers={"Origin":"https://attacker.example"})
        with urllib.request.urlopen(denied,timeout=4) as response:
            assert "Access-Control-Allow-Origin" not in response.headers
    finally:
        server.shutdown();server.server_close();server_thread.join(timeout=3)
        loop.call_soon_threadsafe(loop.stop);loop_thread.join(timeout=3);loop.close()


def test_main_bot_route_endpoint_uses_existing_route_progress_and_requires_geo_consent(tmp_path):
    bot=FakeBot()
    point={"point_id":"P-1","title":"Harbor","description":"Viewpoint","order":1,
           "mandatory":True,"radius_m":150,"lat":44.6,"lon":33.5}
    route={"Route_ID":"R-1","Название":"Harbor Walk","Длина":"2 km","Сложность":"Лёгкий"}
    bot.get_places_from_sheet=lambda name:[route] if name=="Маршруты" else []
    bot.pick=main_bot.pick
    bot.route_key_of=lambda item:str(item.get("Route_ID") or item.get("Название"))
    bot.route_points_for=lambda item:[point] if item and item.get("Route_ID")=="R-1" else []
    bot.route_user_progress=lambda uid,rid:{"visited":[]}
    bot.route_core=SimpleNamespace(route_progress=lambda points,entry:{"points_done":len(entry.get("visited",[])),"points_total":len(points),"status":"in_progress"})
    calls=[]
    bot.route_checkin=lambda *args,**kwargs:(calls.append((args,kwargs)) or {"ok":True,"reason":"accepted","xp":20})
    qr_state={"id":"qr-2","active":True}
    route_db=SimpleNamespace(
        resolve_qr=lambda token:{"qr_code_id":"qr-1","route_id":"R-1","point_id":"P-1"} if token=="valid-token" else None,
        mark_qr_installed=lambda qr_id:True,
        active_qr_id=lambda route_id,point_id:qr_state["id"] if qr_state["active"] else None,
        has_active_qr=lambda route_id,point_id:qr_state["active"],
        issue_qr=lambda **kwargs:(qr_state["id"],"secret-token","qr_secret-token"),
        revoke_qr=lambda qr_id:(qr_state.update(active=False) is None),
        log_event=lambda *args,**kwargs:None)
    bot.route_store=lambda:route_db
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    status,result=api.dispatch("GET","/api/routes",{},42)
    assert status==200 and result["routes"][0]["route_id"]=="R-1"
    status,issued=api.dispatch("POST","/api/routes/qr",{"route_id":"R-1","point_id":"P-1","ttl_seconds":600},42)
    assert status==201 and issued["image"].startswith("data:image/svg+xml;base64,")
    status,result=api.dispatch("GET","/api/routes",{},42)
    assert result["routes"][0]["points"][0]["qr_available"] is True
    status,result=api.dispatch("POST","/api/routes/qr/revoke",{"qr_id":"qr-2"},42)
    assert status==200 and result["revoked"] is True
    denied=False
    try:
        api.dispatch("POST","/api/routes/checkins",{"route_id":"R-1","point_id":"P-1","method":"gps","lat":44.6,"lon":33.5,"accuracy_m":10},42)
    except Exception as exc:
        from ecosystem_http import HttpError
        denied=isinstance(exc,HttpError) and exc.status==403
    assert denied and not calls
    bot.PASSPORTS[42]["consent_geo_at"]="2026-12-01T00:00:00"
    status,result=api.dispatch("POST","/api/routes/checkins",{"route_id":"R-1","point_id":"P-1","method":"gps","lat":44.6,"lon":33.5,"accuracy_m":10},42)
    assert status==200 and result["checkin"]["ok"] is True and calls
    status,result=api.dispatch("POST","/api/routes/checkins",{"route_id":"R-1","point_id":"P-1","method":"gps","qr_token":"valid-token","lat":44.6,"lon":33.5,"accuracy_m":10},42)
    assert status==200 and result["checkin"]["ok"] is True
    try:
        api.dispatch("POST","/api/routes/checkins",{"route_id":"R-1","point_id":"P-1","method":"gps","qr_token":"bad-token","lat":44.6,"lon":33.5,"accuracy_m":10},42)
        assert False,"invalid route QR should be rejected"
    except Exception as exc:
        from ecosystem_http import HttpError
        assert isinstance(exc,HttpError) and exc.status==403


def test_main_bot_geocheckins_sync_published_locations_and_keep_xp_zero(tmp_path):
    bot=FakeBot()
    bot.get_places_from_sheet=lambda name:[{"Название":"Bay","Адрес":"Balaklava","Координаты":"44.500000, 33.600000","Категория":"Видовая"}] if name=="Локации" else []
    bot.pick=main_bot.pick
    bot.route_core=main_bot.route_core
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    api.dispatch("POST","/api/privacy",{"consent_geo":True},42)
    status,targets=api.dispatch("GET","/api/checkin-targets",{},42)
    target=targets["targets"][0]
    assert status==200 and target["entity_type"]=="location"
    status,result=api.dispatch("POST","/api/checkins",{
        "entity_type":"location","entity_id":target["entity_id"],"method":"gps",
        "lat":44.5,"lon":33.6,"accuracy_m":10,"idempotency_key":"loc-checkin-1"},42)
    assert status==200 and result["checkin"]["accepted"] is True and result["xp_awarded"]==0
    assert bot.PASSPORTS[42]["xp"]==480


def test_main_bot_menu_exposes_miniapp_only_when_frontend_and_https_api_configured(monkeypatch):
    monkeypatch.setattr(main_bot,"MINIAPP_URL","")
    monkeypatch.setattr(main_bot,"MINIAPP_API_URL","")
    buttons=[button for row in main_bot.get_main_inline_kb().inline_keyboard for button in row]
    assert not any(button.web_app for button in buttons)
    monkeypatch.setattr(main_bot,"MINIAPP_URL","https://yurich-citycode.github.io/SevastopolAIbot/")
    buttons=[button for row in main_bot.get_main_inline_kb().inline_keyboard for button in row]
    assert not any(button.web_app for button in buttons)
    monkeypatch.setattr(main_bot,"MINIAPP_API_URL","https://api.example.org")
    buttons=[button for row in main_bot.get_main_inline_kb().inline_keyboard for button in row]
    assert any(button.web_app and button.web_app.url=="https://yurich-citycode.github.io/SevastopolAIbot/" for button in buttons)




def test_public_contribution_requires_consent_and_new_place_suggestion_is_moderated(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.ensure_user(42,"member","Member")
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    status,created=api.dispatch("POST","/api/contributions",{
        "entity_type":"location","entity_id":"","kind":"place_suggestion",
        "text":"A new viewpoint with a safe public path",
        "photo_url":"https://images.example.org/viewpoint.jpg","consent_public":False,
    },42)
    assert status==201 and created["moderation_status"]=="pending"
    with store._db() as db:
        row=db.execute("SELECT entity_type,entity_id,contribution_type,photo_url,public,moderation_status "
                       "FROM contributions WHERE contribution_id=?",(created["contribution_id"],)).fetchone()
        assert row["entity_type"]=="location"
        assert row["entity_id"].startswith("suggestion_")
        assert row["contribution_type"]=="place_suggestion"
        assert row["photo_url"].startswith("https://")
        assert row["public"]==0 and row["moderation_status"]=="pending"

    try:
        api.dispatch("POST","/api/contributions",{
            "entity_type":"location","entity_id":"","kind":"place_suggestion",
            "text":"Bad image URL","photo_url":"http://not-secure.example.org/a.jpg",
            "consent_public":False,
        },42)
        assert False,"only HTTPS photo URLs should be accepted"
    except HttpError as exc:
        assert exc.status==400 and "HTTPS" in str(exc)


def test_public_contribution_cannot_bypass_explicit_passport_consent(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.ensure_user(42,"member","Member")
    store.bootstrap_owner(42,"x"*40)
    store.add_catalog_entity("location","loc-1","Published place",
        actor_id=42,status="published",payload={})
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    try:
        api.dispatch("POST","/api/contributions",{
            "entity_type":"location","entity_id":"loc-1","kind":"note",
            "text":"A public note","consent_public":True,
        },42)
        assert False,"public contribution must require saved Passport consent"
    except PermissionError as exc:
        assert "consent" in str(exc).lower()

def test_personal_export_includes_xp_checkins_and_durable_route_history(tmp_path):
    bot=FakeBot()
    route_db=RouteStore(tmp_path/"routes.sqlite3")
    bot.route_db=route_db
    route_db.record_checkin(
        user_id=42,username="main-user",route_id="route-harbour",point_id="point-1",
        method="gps",verified=True,distance_m=4,latitude=44.6,longitude=33.5,
        xp=20,points_total=1,mandatory_point_ids=["point-1"],
    )
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.ensure_user(42,"main-user","Existing User")
    with store._db() as db:
        db.execute(
            "INSERT INTO checkins(checkin_id,telegram_id,entity_type,entity_id,method,latitude,longitude,"
            "distance_m,accuracy_m,actor_id,status,reason,occurred_at,idempotency_key,source_ref) "
            "VALUES('personal-ci',42,'location','loc-1','gps',44.6,33.5,4,8,NULL,'accepted','accepted',"
            "'2026-12-23T10:00:00Z','personal-ci','')"
        )
        db.execute(
            "INSERT INTO xp_ledger(ledger_id,source_event_id,idempotency_key,telegram_id,event_type,"
            "entity_type,entity_id,amount,status,occurred_at,metadata_json,reverses_ledger_id) "
            "VALUES('xp-1','source-1','source-1',42,'geo_checkin','location','loc-1',15,'issued',"
            "'2026-12-23T10:00:00Z','{}',NULL)"
        )
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    status,result=api.dispatch("GET","/api/me/export",{},42)
    assert status==200
    data=result["data"]
    assert data["xp_ledger"][0]["amount"]==15
    assert data["checkins"][0]["latitude"]==44.6
    assert data["checkins"][0]["longitude"]==33.5
    assert data["route_data"]["checkins"][0]["latitude"]==44.6
    assert data["route_data"]["progress"][0]["route_id"]=="route-harbour"
    assert data["main_bot_passport"]["passport_id"]=="CC-000042"


def test_personal_erasure_requires_confirmation_and_preserves_only_member_accounting(tmp_path):
    bot=FakeBot()
    route_db=RouteStore(tmp_path/"routes.sqlite3")
    bot.route_db=route_db
    route_db.record_checkin(
        user_id=42,username="main-user",route_id="route-harbour",point_id="point-1",
        method="gps",verified=True,distance_m=4,latitude=44.6,longitude=33.5,
        xp=20,points_total=1,mandatory_point_ids=["point-1"],
    )
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.ensure_user(42,"main-user","Existing User")
    store.bootstrap_owner(42,"x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    try:
        api.dispatch("POST","/api/me/forget",{},42)
        assert False,"erasure must require the explicit DELETE confirmation"
    except HttpError as exc:
        assert exc.status==400 and "DELETE" in str(exc)
    status,result=api.dispatch("POST","/api/me/forget",{"confirm":"DELETE"},42)
    assert status==200 and result["status"]=="anonymized"
    assert bot.PASSPORTS[42]["name"]=="Удалён"
    assert route_db.user_checkins(42)==[]
    with store._db() as db:
        user=db.execute("SELECT is_active,username FROM users WHERE telegram_id=42").fetchone()
        passport=db.execute("SELECT xp_balance,citycode_plan,member_until FROM passports WHERE telegram_id=42").fetchone()
        assert user["is_active"]==0 and user["username"]==""
        assert passport["xp_balance"]==0
        assert passport["citycode_plan"]=="basic"
        assert passport["member_until"]=="2099-01-01T00:00:00"
        assert db.execute("SELECT count(*) FROM roles WHERE telegram_id=42").fetchone()[0]==0
        assert db.execute("SELECT count(*) FROM xp_ledger WHERE telegram_id=42").fetchone()[0]==0
        assert db.execute("PRAGMA foreign_key_check").fetchall()==[]

def test_auxiliary_sqlite_backup_uses_online_backup_api(tmp_path):
    source=EcosystemStore(tmp_path/"ecosystem.sqlite3")
    source.ensure_user(51,"safe","Backup User")
    target=source.backup_to(tmp_path/"backups"/"ecosystem.sqlite3")
    restored=EcosystemStore(target)
    assert restored.integrity_check()=="ok"
    assert restored.get_passport(51,viewer_id=51)["display_name"]=="Backup User"


def test_aux_event_api_cannot_change_existing_bot_xp_economy(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.bootstrap_owner(42,"x"*40)
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    status,created=api.dispatch("POST","/api/events/create",{
        "type":"meetup","title":"No XP event","starts_at":"2027-01-10T10:00:00Z",
        "ends_at":"2027-01-10T11:00:00Z","xp_participant":999,"xp_referrer":999},42)
    assert status==201
    with store._db() as db:
        event=db.execute("SELECT xp_participant,xp_referrer FROM events WHERE event_id=?",(created["event_id"],)).fetchone()
    assert event["xp_participant"]==0 and event["xp_referrer"]==0
    status,_=api.dispatch("POST","/api/events/publish",{
        "event_id":created["event_id"],"status":"published","latitude":44.6,
        "longitude":33.5,"xp_reward":999},42)
    assert status==200
    with store._db() as db:
        geo=db.execute("SELECT xp_reward FROM geo_entities WHERE entity_type='event' AND entity_id=?",(created["event_id"],)).fetchone()
    assert geo["xp_reward"]==0
    assert bot.PASSPORTS[42]["xp"]==480


def test_main_bot_events_are_readable_and_registration_persists_in_main_state(tmp_path):
    bot=FakeBot()
    store=EcosystemStore(tmp_path/"ecosystem.sqlite3",bootstrap_token="x"*40)
    store.ensure_user(42)
    api=MainBotAPI(store,"123456:token",bot_module=bot)
    status,result=api.dispatch("GET","/api/events",{},42)
    assert status==200 and result["events"][0]["event_id"]=="ev-main-1"
    status,result=api.dispatch("POST","/api/events/register",{"event_id":"ev-main-1","action":"register"},42)
    assert status==200 and result["status"]=="registered"
    assert bot.EVENTS_HUB["miniapp_registrations"]["ev-main-1"]["42"]["status"]=="registered"
    assert bot.saved==1



def test_base_user_role_is_idempotent_and_legacy_duplicates_are_retired(tmp_path):
    db_path=tmp_path/"ecosystem.sqlite3"
    store=EcosystemStore(db_path)

    for _ in range(5):
        store.ensure_user(71,"member","City member")

    with store._db() as db:
        db.execute("UPDATE passports SET xp_balance=118 WHERE telegram_id=71")
        db.execute("DROP INDEX roles_one_active_global_user")
        db.execute("DELETE FROM schema_migrations WHERE version=3")
        for grant_id in ("legacy-user-role-1","legacy-user-role-2"):
            db.execute(
                "INSERT INTO roles VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
                (grant_id,71,"user","global","","[\"view\",\"create\"]",0,
                 "system registration","2026-12-01T10:00:00Z",None),
            )
        db.execute(
            "INSERT INTO roles VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
            ("organizer-role",71,"organizer","event","event-71",'["view"]',42,
             "event organizer","2026-12-02T10:00:00Z",None),
        )

    repaired=EcosystemStore(db_path)
    for _ in range(3):
        repaired.ensure_user(71,"member","City member")

    visible=repaired.user_roles(71)
    assert sum(row["role"]=="user" for row in visible)==1
    assert any(row["role"]=="organizer" and row["scope_id"]=="event-71" for row in visible)
    with repaired._db() as db:
        xp=db.execute("SELECT xp_balance FROM passports WHERE telegram_id=71").fetchone()[0]
        active=db.execute(
            "SELECT count(*) FROM roles WHERE telegram_id=71 AND role='user' AND scope_type='global' "
            "AND scope_id='' AND revoked_at IS NULL"
        ).fetchone()[0]
        retired=db.execute(
            "SELECT count(*) FROM roles WHERE telegram_id=71 AND role='user' AND revoked_at IS NOT NULL"
        ).fetchone()[0]
        audits=db.execute(
            "SELECT count(*) FROM audit_log WHERE action='role.duplicate_retired'"
        ).fetchone()[0]
        index=db.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='index' AND name='roles_one_active_global_user'"
        ).fetchone()[0]
        versions={int(row[0]) for row in db.execute("SELECT version FROM schema_migrations")}
    assert xp==118
    assert active==1
    assert retired==2
    assert audits==2
    assert index==1
    assert {2,3}.issubset(versions)
