# -*- coding: utf-8 -*-
"""Тесты backend Mini App: подпись initData и серверная проверка прав.

Сценарий 11 из ТЗ: попытка получить закрытые данные прямым запросом.
Запуск: python3 tests/api_scenarios.py
"""

import hashlib
import hmac
import json
import os
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import citycode_api as api_mod  # noqa: E402
import citycode_core as cc  # noqa: E402

PASS = 0
FAIL = 0
ERRORS = []
BOT_TOKEN = "7000000001:TESTTOKEN_for_scenarios_only"


def check(title, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {title}")
    else:
        FAIL += 1
        ERRORS.append(title)
        print(f"  ❌ {title}   {detail}")


def section(name):
    print(f"\n== {name} ==")


def make_init_data(user_id: int, *, token=BOT_TOKEN, age: int = 0, tamper: bool = False) -> str:
    """Собирает валидную подпись так, как это делает Telegram."""
    data = {
        "auth_date": str(int(datetime.now(timezone.utc).timestamp()) - age),
        "user": json.dumps({"id": user_id, "first_name": "Тест"}, ensure_ascii=False),
        "query_id": "AAHtest",
    }
    check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if tamper:
        data["user"] = json.dumps({"id": 999999, "first_name": "Взломщик"})
    return urllib.parse.urlencode(data)


# ────────────────── стенд ──────────────────
citycode = cc.ensure_state({})
passports = {}


def passport(uid, xp=0, member_plan=None, member_until=None, admin=False):
    passports[uid] = {
        "passport_id": f"CC-{uid}", "name": f"Пользователь {uid}",
        "xp": xp, "member_plan": member_plan, "member_until": member_until,
        "is_admin": admin,
    }


bloggers = {}


def blogger_for(telegram_id):
    return bloggers.get(int(telegram_id))


p1 = cc.create_partner(citycode, title="Кофейня", budget_percent=10,
                       split={"blogger": 50, "citycode": 25, "customer": 15, "reserve": 10})
p1["telegram_id"] = "7001"

b = cc.create_blogger(citycode, name="Блогер", telegram_id="7002")
bloggers[7002] = b

FUTURE = (datetime.now(timezone.utc) + timedelta(days=300)).isoformat()
PAST = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()

passport(7001, xp=100)                                  # партнёр, гость
passport(7002, xp=500)                                  # амбассадор, житель
passport(7003, xp=50)                                   # новый пользователь
passport(7004, xp=2500)                                 # проводник, без членства
passport(7005, xp=900, member_plan="basic", member_until=FUTURE)
passport(7006, xp=900, member_plan="founders", member_until=FUTURE)
passport(7007, xp=900, member_plan="founders", member_until=PAST)   # истекло
passport(7008, xp=50, admin=True)

api = api_mod.Api(BOT_TOKEN, passports=passports, citycode=citycode,
                  get_blogger_by_telegram=blogger_for)

# ══════════════ Подпись ══════════════
section("Подпись initData")
ok = api.verify_init_data(make_init_data(7003))
check("валидная подпись проходит", ok["user"]["id"] == 7003)

try:
    api.verify_init_data(make_init_data(7003, token="другой:токен"))
    check("чужая подпись отклонена", False)
except api_mod.ApiError as e:
    check("чужая подпись отклонена", e.code == 401, e.message)

try:
    api.verify_init_data(make_init_data(7003, tamper=True))
    check("подмена user отклонена", False)
except api_mod.ApiError as e:
    check("подмена user отклонена", e.code == 401)

try:
    api.verify_init_data(make_init_data(7003, age=90000))
    check("просроченная initData отклонена", False)
except api_mod.ApiError as e:
    check("просроченная initData отклонена", e.code == 401)

try:
    api.verify_init_data("")
    check("пустая initData отклонена", False)
except api_mod.ApiError as e:
    check("пустая initData отклонена", e.code == 401)

# ══════════════ Профиль собирается на сервере ══════════════
section("Профиль берётся с сервера, не от клиента")
pr = api.profile_of(7004)
check("ранг из XP: 2500 → проводник", pr["rank"] == "проводник", pr["rank"])
check("членство из паспорта", pr["membership"] == "none")
check("роль партнёра по telegram_id", api.profile_of(7001)["role"] == "partner")
check("роль амбассадора", api.profile_of(7002)["role"] == "ambassador")
check("админ из паспорта", api.profile_of(7008)["role"] == "admin")
check("XP 900 + founders → исследователь + founders",
      api.profile_of(7006)["rank"] == "исследователь" and
      api.profile_of(7006)["membership"] == "founders")

# ══════════════ Обычные запросы ══════════════
section("/api/me — новый пользователь")
me = api.handle("/api/me", make_init_data(7003))
check("профиль вернулся", me["user"]["passport_id"] == "CC-7003")
check("разделы перечислены", len(me["access"]) == 7)
check("growth закрыт с объяснением",
      me["access"]["growth"]["ok"] is False and me["access"]["growth"]["locked_reason"])

section("/api/wallet — баллы по рангу")
w3 = api.handle("/api/wallet", make_init_data(7003))
check("гость: XP виден", w3["wallet"]["xp"] == 50)
check("гость: баллы закрыты с причиной", "points_locked" in w3["wallet"])
check("гость: заработка нет", "earnings" not in w3["wallet"])

w4 = api.handle("/api/wallet", make_init_data(7004))
check("проводник: баллы открыты", "points" in w4["wallet"])
check("проводник: заработка всё ещё нет", "earnings" not in w4["wallet"])

# ══════════════ Сценарий 11: прямой запрос закрытого ══════════════
section("11. Прямой запрос закрытых данных")
closed_cases = [
    (7003, "/api/growth", "growth для обычного"),
    (7003, "/api/admin/finance", "финансы для обычного"),
    (7003, "/api/partner/stats", "статистика партнёра для обычного"),
    (7004, "/api/growth", "growth для проводника без роли"),
    (7005, "/api/growth", "growth для Basic"),
    (7006, "/api/growth", "growth для Founders-резидента"),
    (7001, "/api/growth", "growth для партнёра"),
]
for uid, path, title in closed_cases:
    try:
        api.handle(path, make_init_data(uid))
        check(f"{title} → 403", False, "пустило")
    except api_mod.ApiError as e:
        check(f"{title} → 403", e.code == 403, f"код {e.code}")
        check(f"{title} — есть объяснение", bool(e.message))

# амбассадор получает growth
g = api.handle("/api/growth", make_init_data(7002))
check("амбассадор получает growth", g["ok"] and g["blogger"]["code"] == b["code"])
check("в growth нет чужих данных", "partners" not in g)

# админ получает финансы
f = api.handle("/api/admin/finance", make_init_data(7008))
check("админ получает финансы", f["ok"] and "blogger_owed" in f["finance"])

# ══════════════ Паспорт: три баланса раздельно ══════════════
section("Паспорт: три баланса не смешаны")
cc.attach_source(citycode, 7006, "CC-7006", b, is_new_user=True)
cc.register_purchase(citycode, partner_id=p1["partner_id"], passport_id="CC-7006",
                     amount=5000, txn_id="TX-API-1")
cc.confirm_purchase(citycode, "TX-API-1", actor_id="7008")

pp = api.handle("/api/passport", make_init_data(7006))["passport"]
check("XP отдельно", pp["balances"]["xp"] == 900)
check("баллы отдельно", pp["balances"]["points"] == 75, pp["balances"]["points"])
check("заработок не в паспорте (не амбассадор)", pp["balances"]["earnings"] is None)
check("XP не изменился от покупки", pp["balances"]["xp"] == 900)

# ══════════════ Партнёр: коммерческие доли не утекают ══════════════
section("Партнёры: наружу только клиентская часть")
plist = api.handle("/api/partners", make_init_data(7003))
check("партнёр в списке", len(plist["partners"]) == 1)
check("нет бюджета", "budget_percent" not in plist["partners"][0])
check("нет распределения Growth Pool", "split" not in plist["partners"][0])

# ══════════════ Истёкшее членство ══════════════
section("Истёкшее членство")
me7 = api.handle("/api/me", make_init_data(7007))
check("членство сброшено", me7["user"]["membership"] == "none")
check("ранг сохранён", me7["user"]["rank"] == "исследователь")

# ══════════════ Подтверждение покупки ══════════════
section("Подтверждение покупки через API")
cc.register_purchase(citycode, partner_id=p1["partner_id"], passport_id="CC-7006",
                     amount=1000, txn_id="TX-API-2")
try:
    api.handle("/api/purchase/confirm", make_init_data(7003), {"txn_id": "TX-API-2"})
    check("обычный не может подтвердить", False)
except api_mod.ApiError as e:
    check("обычный не может подтвердить", e.code == 403)

res = api.handle("/api/purchase/confirm", make_init_data(7001), {"txn_id": "TX-API-2"})
check("партнёр подтверждает свою покупку", res["ok"])

try:
    api.handle("/api/purchase/confirm", make_init_data(7001), {"txn_id": "TX-API-2"})
    check("повторное подтверждение отклонено", False)
except api_mod.ApiError as e:
    check("повторное подтверждение отклонено", e.code == 409, f"код {e.code}")

# ══════════════ Чужая покупка ══════════════
section("Чужая покупка")
p2 = cc.create_partner(citycode, title="Второй", budget_percent=10,
                       split={"blogger": 50, "citycode": 25, "customer": 15, "reserve": 10})
p2["telegram_id"] = "7009"
passport(7009, xp=100)
cc.register_purchase(citycode, partner_id=p1["partner_id"], passport_id="CC-7006",
                     amount=500, txn_id="TX-API-3")
try:
    api.handle("/api/purchase/confirm", make_init_data(7009), {"txn_id": "TX-API-3"})
    check("чужую покупку подтвердить нельзя", False)
except api_mod.ApiError as e:
    check("чужую покупку подтвердить нельзя", e.code == 403, e.message)

# ══════════════ Неизвестный метод ══════════════
section("Прочее")
try:
    api.handle("/api/nothing", make_init_data(7003))
    check("неизвестный метод → 404", False)
except api_mod.ApiError as e:
    check("неизвестный метод → 404", e.code == 404)

print()
print("=" * 60)
print(f"ИТОГ: {PASS} прошло, {FAIL} упало")
if ERRORS:
    print("\nПровалы:")
    for e in ERRORS:
        print("  ·", e)
print("=" * 60)
sys.exit(1 if FAIL else 0)
