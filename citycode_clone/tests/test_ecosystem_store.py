from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from citycode_clone.ecosystem_store import EcosystemStore


@pytest.fixture
def store(tmp_path):
    result = EcosystemStore(tmp_path / "ecosystem-test.sqlite3", bootstrap_token="t" * 40)
    result.bootstrap_owner(100, "t" * 40, display_name="Owner")
    return result


def test_store_fails_closed_on_legacy_rehearsal_database(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, username TEXT, name TEXT, created_at TEXT, updated_at TEXT)")
        db.execute("CREATE TABLE passports(telegram_id INTEGER PRIMARY KEY, passport_id TEXT, xp INTEGER, status TEXT, member_until TEXT, payload_json TEXT, imported_at TEXT)")
    with pytest.raises(RuntimeError, match="requires its own fresh database"):
        EcosystemStore(path)
    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"users", "passports"}


def test_user_privacy_and_profile_are_owner_scoped(store):
    store.ensure_user(200, display_name="Resident")
    assert store.get_passport(200) == {"passport_id": store.get_passport(200, viewer_id=200)["passport_id"], "public_profile": False}
    with pytest.raises(PermissionError):
        store.set_profile_fields(200, {"bio": "private"}, actor_id=100)
    store.set_profile_fields(200, {"bio": "hello"}, actor_id=200)
    store.update_privacy(200, public_profile=True, consent_geo=True,
                         consent_public_content=True, actor_id=200)
    assert store.get_passport(200, viewer_id=200)["profile"]["bio"] == "hello"
    public_view = store.get_passport(200, viewer_id=100)
    assert bool(public_view["public_profile"]) is True
    assert "telegram_id" not in public_view and "xp_balance" not in public_view and "username" not in public_view
    store.ensure_user(300)
    with pytest.raises(PermissionError):
        store.user_activity(200, viewer_id=300)
    assert store.user_activity(200, viewer_id=200) == {"checkins": [], "xp": []}


def test_geo_checkin_is_persisted_idempotent_and_referral_is_qualified_only_by_evidence(store):
    store.ensure_user(200, display_name="Invitee")
    store.update_privacy(200, consent_geo=True, actor_id=200)
    store.add_catalog_entity("location", "park", "Park", actor_id=100, status="published")
    store.set_geo_entity("location", "park", 44.6, 33.5, actor_id=100, radius_m=100, xp_reward=7)
    code = "OWNER-CODE"
    store.create_campaign(owner_id=100, kind="general", scope_type="global", code=code,
                          starts_at="2020-01-01T00:00:00Z", ends_at="2099-01-01T00:00:00Z",
                          qualification_event="geo_checkin", inviter_xp=3, invitee_xp=2)
    assert store.attribute_referral(200, 100, code, actor_id=200)
    assert not store.qualify_referral(200, qualified_event_id="invented", event_type="geo_checkin")
    checkin = store.record_checkin(200, "location", "park", method="gps", requester_id=200,
                                   idempotency_key="gps-1", lat=44.6, lon=33.5, accuracy_m=5)
    assert checkin["accepted"] is True
    assert checkin["xp"] == 7
    # Qualification is triggered atomically by the accepted check-in; later replay is idempotent.
    assert not store.qualify_referral(200, qualified_event_id=checkin["checkin_id"], event_type="geo_checkin")
    replay = store.record_checkin(200, "location", "park", method="gps", requester_id=200,
                                  idempotency_key="gps-1", lat=44.6, lon=33.5, accuracy_m=5)
    assert replay["duplicate"] is True and replay["xp"] == 0
    assert store.get_passport(200, viewer_id=200)["xp_balance"] == 9
    with pytest.raises(PermissionError):
        store.analytics_summary(viewer_id=200)
    assert store.analytics_summary(viewer_id=100)
    assert store.integrity_check() == "ok"


def test_concurrent_duplicate_checkins_award_xp_once(store):
    store.ensure_user(200)
    store.update_privacy(200, consent_geo=True, actor_id=200)
    store.add_catalog_entity("location", "pier", "Pier", actor_id=100, status="published")
    store.set_geo_entity("location", "pier", 44.6, 33.5, actor_id=100, xp_reward=11)
    def submit(_):
        return store.record_checkin(200, "location", "pier", method="gps", requester_id=200,
                                    idempotency_key="same-concurrent-key", lat=44.6, lon=33.5, accuracy_m=1)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(submit, range(8)))
    assert len({row["checkin_id"] for row in results}) == 1
    assert sum(row["xp"] for row in results) == 11
    assert store.get_passport(200, viewer_id=200)["xp_balance"] == 11


def test_qr_checkin_hashed_token_expiry_and_revocation(store):
    store.ensure_user(200)
    store.ensure_user(201)
    store.add_catalog_entity("location", "museum", "Museum", actor_id=100, status="published")
    store.set_geo_entity("location", "museum", 44.6, 33.5, actor_id=100, xp_reward=2)
    qr = store.issue_qr("location", "museum", created_by=100)
    with pytest.raises(PermissionError):
        store.record_checkin(200, "location", "museum", method="qr", requester_id=100,
                             idempotency_key="spoof", qr_token=qr["token"])
    assert store.record_checkin(200, "location", "museum", method="qr", requester_id=200,
                                idempotency_key="qr-1", qr_token="wrong")["accepted"] is False
    accepted = store.record_checkin(200, "location", "museum", method="qr", requester_id=200,
                                    idempotency_key="qr-2", qr_token=qr["token"])
    assert accepted["accepted"] is True and accepted["xp"] == 2
    qr2 = store.issue_qr("location", "museum", created_by=100)
    assert store.revoke_qr(qr2["qr_id"], actor_id=100, reason="rotation")
    assert store.record_checkin(201, "location", "museum", method="qr", requester_id=201,
                                idempotency_key="qr-3", qr_token=qr2["token"])["reason"] == "invalid_or_revoked_qr"


def test_event_registration_checkin_and_event_referral(store):
    store.ensure_user(200)
    store.grant_role(100, "organizer", granted_by=100, permissions=["view", "create", "edit", "publish", "manage_registrations", "manage_qr", "manual_checkin"], scope_type="event", scope_id="ev-1", reason="TEST organizer")
    store.create_event(event_id="ev-1", organizer_id=100, type="community", title="Meetup",
                       starts_at="2026-12-02T10:00:00Z", ends_at="2026-12-02T11:00:00Z",
                       capacity=1, latitude=44.6, longitude=33.5, registration_mode="open")
    assert store.publish_event("ev-1", actor_id=100)
    store.set_geo_entity("event", "ev-1", 44.6, 33.5, actor_id=100, radius_m=100, xp_reward=4)
    assert store.register_event("ev-1", 200, actor_id=200)["status"] == "registered"
    store.ensure_user(201)
    assert store.register_event("ev-1", 201, actor_id=201) == {"ok": False, "reason": "event_full"}
    store.create_campaign(owner_id=100, kind="event", scope_type="event", scope_id="ev-1", code="EV-CODE",
                          starts_at="2020-01-01T00:00:00Z", ends_at="2099-01-01T00:00:00Z",
                          qualification_event="event_attended", inviter_xp=1, invitee_xp=1)
    assert store.attribute_referral(200, 100, "EV-CODE", actor_id=200)
    store.update_privacy(200, consent_geo=True, actor_id=200)
    checkin = store.record_checkin(200, "event", "ev-1", method="gps", requester_id=200,
                                   idempotency_key="event-gps", lat=44.6, lon=33.5, accuracy_m=1)
    assert checkin["accepted"] is True
    # Valid attendance evidence qualifies the referral inside the same transaction.
    assert not store.qualify_referral(200, qualified_event_id=checkin["checkin_id"], event_type="event_attended")
    assert store.get_passport(200, viewer_id=200)["xp_balance"] == 5

    store.ensure_user(202)
    store.create_event(event_id="ev-request", organizer_id=100, type="workshop", title="Capacity test",
                       starts_at="2026-12-03T10:00:00Z", ends_at="2026-12-03T11:00:00Z",
                       capacity=1, registration_mode="request_only")
    assert store.publish_event("ev-request", actor_id=100)
    assert store.register_event("ev-request", 201, actor_id=201)["status"] == "requested"
    assert store.register_event("ev-request", 202, actor_id=202)["status"] == "requested"
    assert store.decide_event_registration("ev-request", 201, actor_id=100, approve=True)
    assert not store.decide_event_registration("ev-request", 202, actor_id=100, approve=True)


def test_contribution_requires_consent_and_entity_scoped_moderation(store):
    store.ensure_user(200)
    store.add_catalog_entity("location","spot","Test spot",actor_id=100,status="published")
    with pytest.raises(PermissionError):
        store.create_contribution(200, "location", "spot", "note", text="hello", consent_public=True)
    store.update_privacy(200, consent_public_content=True, actor_id=200)
    store.create_campaign(owner_id=100, kind="general", scope_type="global", code="UGC-REF",
                          starts_at="2020-01-01T00:00:00Z", ends_at="2099-01-01T00:00:00Z",
                          qualification_event="approved_contribution", inviter_xp=3, invitee_xp=2)
    assert store.attribute_referral(200, 100, "UGC-REF", actor_id=200)
    contribution_id = store.create_contribution(200, "location", "spot", "note", text="hello", consent_public=True)
    with pytest.raises(PermissionError):
        store.list_contributions(viewer_id=200)
    assert store.list_contributions(viewer_id=100, entity_type="location", entity_id="spot")[0]["contribution_id"] == contribution_id
    with pytest.raises(PermissionError):
        store.moderate_contribution(contribution_id, moderator_id=200, approve=True)
    approved = store.moderate_contribution(contribution_id, moderator_id=100, approve=True)
    assert approved["moderation_status"] == "approved"
    assert store.public_contributions("location", "spot")[0]["text_content"] == "hello"
    assert store.get_passport(200, viewer_id=200)["xp_balance"] == 2


def test_scoped_role_checks_and_creator_application_review(store):
    store.ensure_user(200)
    store.grant_role(200, "venue_manager", granted_by=100, permissions=["edit"], scope_type="venue", scope_id="v1", reason="TEST scope")
    assert store.authorize(200, "edit", entity_type="venue", entity_id="v1")
    assert not store.authorize(200, "edit", entity_type="venue", entity_id="v2")
    store.ensure_user(300)
    store.grant_role(200, "venue_manager", granted_by=100,
                     permissions=["manage_roles", "edit"], scope_type="venue", scope_id="v2", reason="delegator")
    with pytest.raises(PermissionError):
        store.grant_role(300, "venue_manager", granted_by=200, permissions=["manage_roles"],
                         scope_type="global", scope_id="", reason="escalation attempt")
    delegated = store.grant_role(300, "venue_manager", granted_by=200, permissions=["edit"],
                                 scope_type="venue", scope_id="v2", reason="bounded grant")
    assert store.revoke_role(delegated, revoked_by=200, reason="scope cleanup")
    application = store.create_creator_application(200, brand_name="Creator", consent=True)
    result = store.review_creator_application(application, reviewer_id=100, status="verified_creator", reason="reviewed")
    assert result["status"] == "verified_creator"
    assert store.authorize(200, "create")
    campaign = store.create_campaign(owner_id=200, kind="creator", scope_type="global", code="CREATOR-1",
                                    starts_at="2020-01-01T00:00:00Z", ends_at="2099-01-01T00:00:00Z",
                                    qualification_event="geo_checkin")
    assert store.creator_analytics(viewer_id=200, campaign_id=campaign) is not None
    assert store.creator_analytics(viewer_id=300, campaign_id=campaign) is None


def test_venue_branch_and_privilege_redemption_is_idempotent_and_membership_gated(store):
    store.ensure_user(200)
    store.create_venue("venue-1", "brand-1", 200, "Cafe", actor_id=100, status="published")
    store.create_branch("branch-1", "venue-1", "Center", actor_id=100, status="published")
    starts = datetime.now(timezone.utc).replace(microsecond=0)
    ends = starts + timedelta(days=2)
    store.create_privilege("perk-1", "venue-1", "Member offer", "offer", "10%", actor_id=100,
                           starts_at=starts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                           ends_at=ends.strftime("%Y-%m-%dT%H:%M:%SZ"), branch_ids=["branch-1"], max_uses=1)
    assert store.redeem_privilege("perk-1", "branch-1", 200, method="employee_confirm", actor_id=100, idempotency_key="redeem-1")["reason"] == "active_membership_required"
    with store._db() as db:
        db.execute("UPDATE passports SET citycode_status='MEMBER',member_until=? WHERE telegram_id=200", (ends.strftime("%Y-%m-%dT%H:%M:%SZ"),))
    store.create_privilege("perk-scheduled","venue-1","Weekday offer","offer","5%",actor_id=100,
                           starts_at=starts.strftime("%Y-%m-%dT%H:%M:%SZ"),ends_at=ends.strftime("%Y-%m-%dT%H:%M:%SZ"),
                           branch_ids=["branch-1"],weekdays=[(datetime.now(timezone.utc).weekday()+1)%7])
    assert store.redeem_privilege("perk-scheduled","branch-1",200,method="employee_confirm",actor_id=100,
                                  idempotency_key="scheduled")["reason"]=="not_available_today"
    redeemed = store.redeem_privilege("perk-1", "branch-1", 200, method="employee_confirm", actor_id=100, idempotency_key="redeem-1")
    assert redeemed["ok"] and not redeemed["duplicate"]
    assert store.redeem_privilege("perk-1", "branch-1", 200, method="employee_confirm", actor_id=100, idempotency_key="redeem-1")["duplicate"]
    assert store.redeem_privilege("perk-1", "branch-1", 200, method="employee_confirm", actor_id=100, idempotency_key="redeem-2")["reason"] == "limit_reached"


def test_bootstrap_is_one_time_and_dangerous_xp_adjustments_require_evidence(store):
    with pytest.raises(PermissionError):
        store.bootstrap_owner(101, "t" * 40)
    store.ensure_user(200)
    with pytest.raises(ValueError):
        store.adjust_xp(200, -1, source_event_id="bad", idempotency_key="bad", actor_id=100, reason="correction")
    assert store.adjust_xp(200, 5, source_event_id="manual-credit", idempotency_key="manual-credit", actor_id=100, reason="TEST grant")
    with store._db() as db:
        source_ledger_id = db.execute("SELECT ledger_id FROM xp_ledger WHERE source_event_id='manual-credit'").fetchone()[0]
    assert store.adjust_xp(200, -5, source_event_id="manual-reversal", idempotency_key="manual-reversal",
                           actor_id=100, reason="TEST correction", reverses_ledger_id=source_ledger_id)
    assert store.get_passport(200, viewer_id=200)["xp_balance"] == 0
    with pytest.raises(ValueError):
        store.adjust_xp(200, -1, source_event_id="overdraw", idempotency_key="overdraw", actor_id=100,
                        reason="too much", reverses_ledger_id=source_ledger_id)
    assert store.integrity_check() == "ok"
