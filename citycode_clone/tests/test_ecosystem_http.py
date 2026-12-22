from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
import threading
import pytest

from citycode_clone.ecosystem_http import EcosystemAPI, Handler, HttpError, create_server
from citycode_clone.ecosystem_store import EcosystemStore

TOKEN = "123456789:TEST-token-for-unit-tests-only"


def signed_init_data(user_id=123, *, token=TOKEN, auth_date=None):
    auth_date = int(time.time()) if auth_date is None else int(auth_date)
    user = json.dumps({"id": user_id, "first_name": "Test Resident", "username": "test_user"}, separators=(",", ":"))
    fields = {"auth_date": str(auth_date), "query_id": "AAE-test", "user": user}
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return "&".join(f"{k}={urllib.parse.quote(v, safe='')}" for k, v in fields.items())


def test_server_startup_requires_explicit_test_mode_and_separate_storage(tmp_path,monkeypatch):
    monkeypatch.setenv("TEST_MODE","0")
    with pytest.raises(RuntimeError,match="TEST_MODE=1"):
        create_server("127.0.0.1",0)
    db=tmp_path/"state.json"
    db.write_text("{}")
    monkeypatch.setenv("TEST_MODE","1")
    monkeypatch.setenv("ECOSYSTEM_DB_PATH",str(db))
    monkeypatch.setenv("STATE_FILE",str(db))
    monkeypatch.setenv("TEST_BOT_TOKEN",TOKEN)
    with pytest.raises(RuntimeError,match="must not reuse"):
        create_server("127.0.0.1",0)


def test_valid_test_server_uses_required_dedicated_database(tmp_path,monkeypatch):
    monkeypatch.setenv("TEST_MODE","1")
    monkeypatch.setenv("ECOSYSTEM_DB_PATH",str(tmp_path/"ecosystem-test.sqlite3"))
    monkeypatch.setenv("STATE_FILE",str(tmp_path/"bot_state.json"))
    monkeypatch.setenv("TEST_BOT_TOKEN",TOKEN)
    server=create_server("127.0.0.1",0)
    try:
        assert server.server_address[1]>0
        assert server.api.store.path.name=="ecosystem-test.sqlite3"
    finally:
        server.server_close()


@pytest.fixture
def api(tmp_path):
    store = EcosystemStore(tmp_path / "ecosystem.sqlite3", bootstrap_token="b" * 40)
    store.bootstrap_owner(100, "b" * 40)
    return EcosystemAPI(store, TOKEN)


def test_init_data_signature_expiry_and_duplicate_fields_are_enforced(api):
    identity = api.verify_init_data(signed_init_data(321))
    assert identity["telegram_id"] == 321
    with pytest.raises(HttpError) as bad:
        api.verify_init_data(signed_init_data(321) + "&auth_date=1")
    assert bad.value.status == 401
    with pytest.raises(HttpError):
        api.verify_init_data(signed_init_data(321, auth_date=int(time.time()) - 90000))
    with pytest.raises(HttpError):
        api.verify_init_data("TESTMODE:{\"user\":{\"id\":321}}")


def test_api_uses_signed_identity_for_passport_privacy_and_profile(api):
    identity = api._identity(signed_init_data(321))
    assert identity["telegram_id"] == 321
    status, me = api.dispatch("GET", "/api/me", {}, 321)
    assert status == 200 and me["user"]["passport_id"]
    assert me["user"]["xp"] == 0 and me["user"]["rank"] == "Гость города"
    status, changed = api.dispatch("POST", "/api/profile", {"profile":{"bio":"Тестовый профиль","city":"Севастополь"}}, 321)
    assert status == 200 and changed["passport"]["profile"]["bio"] == "Тестовый профиль"
    status, privacy = api.dispatch("POST", "/api/privacy", {"public_profile":True,"consent_geo":True}, 321)
    assert status == 200 and privacy["privacy"]["public_profile"] and privacy["privacy"]["consent_geo"]
    assert api.dispatch("GET", "/api/passport", {}, 321)[1]["passport"]["profile"]["city"] == "Севастополь"
    with pytest.raises(HttpError):
        api.dispatch("POST", "/api/profile", {"profile":{"xp":999999}}, 321)
    with pytest.raises(HttpError) as locked:
        api.dispatch("GET","/api/growth",{},321)
    assert locked.value.status==403


def test_checkin_endpoint_is_user_scoped_and_persists_xp(api):
    api.store.add_catalog_entity("location", "garden", "Garden", actor_id=100, status="published")
    api.store.set_geo_entity("location", "garden", 44.6, 33.5, actor_id=100, xp_reward=5)
    api.store.ensure_user(321)
    api.store.update_privacy(321, consent_geo=True, actor_id=321)
    status, result = api.dispatch("POST", "/api/checkins", {
        "entity_type":"location","entity_id":"garden","method":"gps","lat":44.6,"lon":33.5,"accuracy_m":4,
        "telegram_id":100,"requester_id":100,"actor_id":100,"idempotency_key":"api-gps-1"}, 321)
    assert status == 200 and result["checkin"]["accepted"]
    assert result["passport"]["telegram_id"] == 321 and result["passport"]["xp"] == 5


def test_event_api_creation_publish_registration_and_role_gates(api):
    api.store.ensure_user(321)
    body={"type":"meetup","title":"Test walk","starts_at":"2027-01-10T10:00:00Z","ends_at":"2027-01-10T12:00:00Z","capacity":20,"registration_mode":"open","checkin_mode":"qr","latitude":44.6,"longitude":33.5,"xp_participant":1}
    with pytest.raises(PermissionError):
        api.dispatch("POST","/api/events/create",body,321)
    status,created=api.dispatch("POST","/api/events/create",body,100)
    assert status==201 and created["status"]=="draft"
    assert api.dispatch("POST","/api/events/publish",{"event_id":created["event_id"],"status":"published","latitude":44.6,"longitude":33.5,"radius_m":100,"xp_reward":1},100)[0]==200
    status,qr=api.dispatch("POST","/api/events/qr",{"event_id":created["event_id"]},100)
    assert status==201 and qr["image"].startswith("data:image/svg+xml;base64,")
    assert qr["expires_at"]
    status,events=api.dispatch("GET","/api/events",{},321)
    assert status==200 and any(e["event_id"]==created["event_id"] for e in events["events"])
    registered=api.dispatch("POST","/api/events/register",{"event_id":created["event_id"],"telegram_id":100},321)[1]
    assert registered["ok"] and registered["status"]=="registered"
    checked=api.dispatch("POST","/api/checkins",{"entity_type":"event","entity_id":created["event_id"],"method":"qr","qr_token":qr["token"],"idempotency_key":"e2e-event-qr"},321)[1]
    assert checked["checkin"]["accepted"] and checked["passport"]["xp"]==1


def test_http_static_auth_and_read_after_write(tmp_path):
    store = EcosystemStore(tmp_path / "http.sqlite3")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.api = EcosystemAPI(store, TOKEN)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    root = f"http://127.0.0.1:{server.server_port}"
    headers = {"X-Telegram-Init-Data": signed_init_data(456)}
    try:
        with urllib.request.urlopen(root + "/", timeout=3) as response:
            assert response.status == 200
            assert b"City Passport" in response.read()
        request = urllib.request.Request(root + "/api/me", headers=headers)
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.loads(response.read())["user"]["telegram_id"] == 456
        payload = json.dumps({"profile":{"bio":"E2E round trip"}}).encode()
        request = urllib.request.Request(root + "/api/profile", data=payload, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.loads(response.read())["passport"]["profile"]["bio"] == "E2E round trip"
        request = urllib.request.Request(root + "/api/passport", headers=headers)
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.loads(response.read())["passport"]["profile"]["bio"] == "E2E round trip"
        with pytest.raises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(root + "/api/me", timeout=3)
        assert denied.value.code == 401
    finally:
        server.shutdown();server.server_close();worker.join(timeout=3)
