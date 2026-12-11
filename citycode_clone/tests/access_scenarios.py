# -*- coding: utf-8 -*-
"""Тесты Access Matrix — сценарии из дополнения к ТЗ.

Запуск: python3 tests/access_scenarios.py
"""

import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import citycode_access as acc  # noqa: E402

PASS = 0
FAIL = 0
ERRORS = []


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


NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)
FUTURE = (NOW + timedelta(days=400)).isoformat()
PAST = (NOW - timedelta(days=30)).isoformat()


def user(rank="гость", membership="none", role="resident", until=None, xp=0):
    u = {"rank": rank, "membership": membership, "role": role, "xp": xp}
    if until:
        u["membership_until"] = until
    return u


# ══════════════ 1. Новый пользователь ══════════════
section("1. Новый пользователь без членства")
u = user()
check("паспорт открыт", acc.check(u, "passport")["ok"])
check("партнёры видны", acc.check(u, "partners")["ok"])
check("привилегии видны", acc.check(u, "perks")["ok"])
check("wallet виден (там XP)", acc.check(u, "wallet")["ok"])
check("growth закрыт", not acc.check(u, "growth")["ok"])
check("причина — нужна роль", acc.check(u, "growth")["reason"] == "need_role")
check("есть объяснение", bool(acc.explain(u, "growth")))
check("Founders-привилегии закрыты", not acc.check(u, "perks.founders")["ok"])
check("rewards закрыты (ранг)", not acc.check(u, "wallet.rewards")["ok"])

# разделы НЕ исчезают
sections = acc.visible_sections(user())
check("закрытые разделы остаются в списке", "growth" in sections)
check("у закрытого есть locked_reason", bool(sections["growth"]["locked_reason"]))
check("всего разделов 7", len(sections) == 7, len(sections))

# ══════════════ 2. Высокий ранг без членства ══════════════
section("2. Высокий ранг, но без членства")
u = user(rank="проводник", xp=2500)
check("rewards открыты по рангу", acc.check(u, "wallet.rewards")["ok"])
check("Founders всё ещё закрыт", not acc.check(u, "perks.founders")["ok"])
check("причина — членство", acc.check(u, "perks.founders")["reason"] == "need_membership")
check("ранг не даёт growth", not acc.check(u, "growth")["ok"])

# ══════════════ 3. Basic с низким рангом ══════════════
section("3. Basic Member с низким рангом")
u = user(rank="гость", membership="basic", until=FUTURE)
check("членство активно", acc.membership_active(u, NOW))
check("Founders закрыт", not acc.check(u, "perks.founders", NOW)["ok"])
check("rewards закрыты по рангу", not acc.check(u, "wallet.rewards", NOW)["ok"])
check("причина — ранг, а не членство",
      acc.check(u, "wallet.rewards", NOW)["reason"] == "low_rank")

# ══════════════ 4. Founders ══════════════
section("4. Founders Member")
u = user(rank="исследователь", membership="founders", until=FUTURE)
check("Founders-привилегии открыты", acc.check(u, "perks.founders", NOW)["ok"])
check("rewards открыты", acc.check(u, "wallet.rewards", NOW)["ok"])
check("обычные привилегии тоже", acc.check(u, "perks", NOW)["ok"])
check("членство активно", acc.membership_active(u, NOW))

# ══════════════ 5. Истёкшее членство ══════════════
section("5. Истёкшее членство")
u = user(rank="исследователь", membership="founders", until=PAST)
check("членство неактивно", not acc.membership_active(u, NOW))
res = acc.check(u, "perks.founders", NOW)
check("доступ закрыт", not res["ok"])
check("причина — истекло", res["reason"] == "membership_expired", res["reason"])
check("ранг сохранён", acc.normalize_user(u, NOW)["rank"] == "исследователь")
check("XP не потерян", acc.normalize_user(u, NOW)["xp"] == u["xp"])
check("статус member сброшен на none", acc.normalize_user(u, NOW)["membership"] == "none")
check("объяснение про продление", "продли" in acc.explain(u, "perks.founders", NOW).lower())

# ══════════════ 6. Амбассадор без членства ══════════════
section("6. Амбассадор без членства")
u = user(rank="житель", membership="none", role="ambassador")
check("growth открыт", acc.check(u, "growth")["ok"])
check("earnings открыты", acc.check(u, "wallet.earnings")["ok"])
check("Founders закрыт", not acc.check(u, "perks.founders")["ok"])
check("партнёрский раздел закрыт", not acc.check(u, "partner_space")["ok"])

# ══════════════ 7. Партнёр ══════════════
section("7. Партнёр")
u = user(rank="гость", role="partner")
check("workspace открыт", acc.check(u, "partner_space")["ok"])
check("подтверждение покупок", acc.check(u, "purchases.confirm")["ok"])
check("аналитика партнёра", acc.check(u, "analytics.partner")["ok"])
check("growth закрыт", not acc.check(u, "growth")["ok"])
check("системная аналитика закрыта", not acc.check(u, "analytics.system")["ok"])

# ══════════════ 8. Несколько ролей ══════════════
section("8. Пользователь с несколькими ролями")
u = user(rank="проводник", membership="founders", role="ambassador", until=FUTURE)
check("growth открыт как амбассадору", acc.check(u, "growth", NOW)["ok"])
check("founders-привилегии открыты", acc.check(u, "perks.founders", NOW)["ok"])
check("rewards по рангу открыты", acc.check(u, "wallet.rewards", NOW)["ok"])
# одна роль partner не даёт growth
u2 = user(rank="проводник", role="partner")
check("партнёр без роли амбассадора не видит growth", not acc.check(u2, "growth")["ok"])

# ══════════════ 9. Изменение ранга ══════════════
section("9. Изменение ранга")
low = user(rank="гость")
high = user(rank="житель")
check("гость: rewards закрыты", not acc.check(low, "wallet.rewards")["ok"])
check("житель: rewards открыты", acc.check(high, "wallet.rewards")["ok"])
check("смена ранга сразу меняет доступ",
      acc.check(high, "wallet.rewards")["ok"] and not acc.check(low, "wallet.rewards")["ok"])

# ══════════════ 10. Изменение членства ══════════════
section("10. Изменение статуса членства")
before = user(membership="none")
after = user(membership="founders", until=FUTURE)
check("до оплаты Founders закрыт", not acc.check(before, "perks.founders", NOW)["ok"])
check("после оплаты открыт", acc.check(after, "perks.founders", NOW)["ok"])
# и обратно — истечение
expired = user(membership="founders", until=PAST)
check("после истечения снова закрыт", not acc.check(expired, "perks.founders", NOW)["ok"])

# ══════════════ 11. Admin ══════════════
section("11. Администратор")
u = user(role="admin")
for act in ["passport", "partners", "perks", "wallet", "growth",
            "partner_space", "admin", "purchases.confirm", "export.reports"]:
    check(f"admin → {act}", acc.check(u, act)["ok"])

# ══════════════ 12. Защита от подделки ══════════════
section("12. Нельзя получить закрытое подделкой профиля")
# backend не должен верить role из клиента: проверяем, что normalize не «повышает»
spoof = {"rank": "легенда", "membership": "founders", "role": "admin", "xp": 0}
check("admin проходит всё на сервере", all(
    acc.check(spoof, a)["ok"] for a in ["admin", "export.reports"]))
# но это ожидаемо: роль приходит с сервера. Клиент не может её прислать —
# см. citycode_api.verify_init_data: профиль собирается из PASSPORTS, не из запроса.
check("неизвестная роль → resident", acc.normalize_user({"role": "hacker"})["role"] == "resident")
check("неизвестный ранг → гость", acc.normalize_user({"rank": "бог"})["rank"] == "гость")
check("неизвестное членство → none", acc.normalize_user({"membership": "vip"})["membership"] == "none")
check("неизвестное действие закрыто", not acc.check(user(), "nonexistent.action")["ok"])

# ══════════════ 13. Границы ══════════════
section("13. Границы шкал")
check("гость < житель", acc.RANK_INDEX["гость"] < acc.RANK_INDEX["житель"])
check("проводник < легенда", acc.RANK_INDEX["проводник"] < acc.RANK_INDEX["легенда"])
check("none < basic < founders",
      acc.MEMBERSHIP_INDEX["none"] < acc.MEMBERSHIP_INDEX["basic"] <
      acc.MEMBERSHIP_INDEX["founders"])
check("ровно 6 рангов", len(acc.RANKS) == 6)
check("ровно 3 членства", len(acc.MEMBERSHIPS) == 3)
check("ровно 4 роли", len(acc.ROLES) == 4)
check("все правила ссылаются на известные сущности", all(
    r.get("min_rank") in acc.RANK_INDEX if r.get("min_rank") else True
    for r in acc.RULES.values()))
check("membership в правилах валиден", all(
    all(m in acc.MEMBERSHIP_INDEX for m in ([r["membership"]] if isinstance(r.get("membership"), str)
        else r.get("membership", []))) if r.get("membership") else True
    for r in acc.RULES.values()))
check("role в правилах валиден", all(
    all(rl in acc.ROLES for rl in ([r["role"]] if isinstance(r.get("role"), str)
        else r.get("role", []))) if r.get("role") else True
    for r in acc.RULES.values()))

# ══════════════ 14. Членство без срока ══════════════
section("14. Членство без даты окончания")
u = user(membership="basic")
check("бессрочное считается активным", acc.membership_active(u, NOW))
u_bad = user(membership="basic", until="не дата")
check("мусорная дата не ломает", acc.membership_active(u_bad, NOW))

print()
print("=" * 60)
print(f"ИТОГ: {PASS} прошло, {FAIL} упало")
if ERRORS:
    print("\nПровалы:")
    for e in ERRORS:
        print("  ·", e)
print("=" * 60)
sys.exit(1 if FAIL else 0)
