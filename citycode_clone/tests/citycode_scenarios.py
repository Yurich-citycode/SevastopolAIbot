# -*- coding: utf-8 -*-
"""Тесты CITY CODE 2.0 — сценарии 1–13 из ТЗ, без сети и без Telegram.

Запуск:  python3 tests/citycode_scenarios.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import citycode_core as cc  # noqa: E402

PASS = 0
FAIL = 0
ERRORS = []


def check(title, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✅ {title}")
    else:
        FAIL += 1
        ERRORS.append(title)
        print(f"  ❌ {title}   {detail}")


def section(name):
    print(f"\n== {name} ==")


# ══════════════════ Тест 1. Создание партнёра ══════════════════
section("Тест 1. Партнёр: бюджет 10%, доли 50/25/15/10")
st = cc.ensure_state({})

partner = cc.create_partner(
    st, title="Тестовая кофейня", category="Кофе", contact="@coffee",
    budget_percent=10, split={"blogger": 50, "citycode": 25, "customer": 15, "reserve": 10},
    reward_type="points_after", rubles_per_point=1, actor_id="admin",
)
check("партнёр создан", partner["partner_id"].startswith("PT-"), partner["partner_id"])
check("бюджет 10%", partner["budget_percent"] == 10.0)
check("доли сохранены", partner["split"] == {"blogger": 50, "citycode": 25, "customer": 15, "reserve": 10})
check("статус active", partner["status"] == "active")
check("аудит записан", any(a["action"] == "partner_created" for a in st["audit"]))

# доли не в 100 — сохранение запрещено
try:
    cc.create_partner(st, title="Кривая", split={"blogger": 50, "citycode": 20,
                                                 "customer": 15, "reserve": 10})
    check("доли 95% отклонены", False, "не бросило исключение")
except cc.SplitError as e:
    check("доли 95% отклонены", True, str(e))

try:
    cc.validate_split({"blogger": 50, "citycode": 25, "customer": 15, "reserve": 20})
    check("доли 110% отклонены", False)
except cc.SplitError:
    check("доли 110% отклонены", True)

# ══════════════════ Тест 2. Создание блогера ══════════════════
section("Тест 2. Блогер и его ссылка")
blogger = cc.create_blogger(st, name="Тестовый блогер", telegram_id="900001", actor_id="admin")
check("блогер создан", blogger["blogger_id"].startswith("BL-"))
check("промокод выдан", blogger["code"].startswith("cc"), blogger["code"])
link = cc.blogger_link(blogger, "SevastopolAIBot_TEST")
check("ссылка ведёт в тестового бота", "SevastopolAIBot_TEST" in link, link)
check("ссылка содержит код", blogger["code"] in link)
check("поиск по коду работает", cc.blogger_by_code(st, blogger["code"])["blogger_id"] == blogger["blogger_id"])

# ══════════════════ Тест 3. Новый пользователь по ссылке ══════════════════
section("Тест 3. Новый пользователь закрепляется за блогером")
res = cc.attach_source(st, 500100, "CC-500100", blogger, is_new_user=True)
check("источник закреплён", res["ok"] and res["reason"] == "attached")
attr = cc.attribution_of(st, 500100)
check("Passport ID записан", attr["passport_id"] == "CC-500100")
check("Blogger ID записан", attr["blogger_id"] == blogger["blogger_id"])
check("дата закрепления есть", bool(attr["attached_at"]))
check("статус attached", attr["status"] == "attached")

# ══════════════════ Тест 4. Повторный переход ══════════════════
section("Тест 4. Повторный переход не меняет источник")
res2 = cc.attach_source(st, 500100, "CC-500100", blogger, is_new_user=True)
check("повтор отклонён", res2["ok"] is False and res2["reason"] == "already_attached")
check("источник тот же", cc.attribution_of(st, 500100)["blogger_id"] == blogger["blogger_id"])
check("записей атрибуции не прибавилось", len(st["attribution"]) == 1)

# другой блогер не перезаписывает
blogger2 = cc.create_blogger(st, name="Второй блогер", telegram_id="900002")
res3 = cc.attach_source(st, 500100, "CC-500100", blogger2, is_new_user=True)
check("второй блогер не перезаписал", res3["ok"] is False)
check("источник всё ещё первый", cc.attribution_of(st, 500100)["blogger_id"] == blogger["blogger_id"])

# старый пользователь не становится рефералом
res_old = cc.attach_source(st, 500200, "CC-500200", blogger, is_new_user=False)
check("старый пользователь не реферал", res_old["reason"] == "not_new_user")

# самореферал
res_self = cc.attach_source(st, 900001, "CC-900001", blogger, is_new_user=True)
check("самореферал запрещён", res_self["reason"] == "self_referral")

# ══════════════════ Тест 5. Подтверждённая покупка ══════════════════
section("Тест 5. Покупка 5 000 ₽ → Growth Pool 500 ₽")
reg = cc.register_purchase(st, partner_id=partner["partner_id"], passport_id="CC-500100",
                           amount=5000, txn_id="TX-TEST-5000", source="manual", actor_id="admin")
check("покупка зарегистрирована", reg["ok"])
check("статус pending", reg["transaction"]["status"] == "pending")
check("начислений ещё нет", len(st["ledger"]) == 0)

conf = cc.confirm_purchase(st, "TX-TEST-5000", actor_id="admin")
check("подтверждена", conf["ok"])
calc = conf["calc"]
check("чек 5 000 ₽", calc["amount"] == cc.money(5000))
check("Growth Pool 500 ₽", calc["pool"] == cc.money(500), calc["pool"])
check("блогер 250 ₽", calc["parts"]["blogger"] == cc.money(250), calc["parts"]["blogger"])
check("CITY CODE 125 ₽", calc["parts"]["citycode"] == cc.money(125), calc["parts"]["citycode"])
check("покупатель 75 ₽", calc["parts"]["customer"] == cc.money(75), calc["parts"]["customer"])
check("резерв 50 ₽", calc["parts"]["reserve"] == cc.money(50), calc["parts"]["reserve"])
check("сумма долей = пул", sum(calc["parts"].values()) == calc["pool"])
check("нераспределённого нет", calc["undistributed"] == cc.money(0))

bal = cc.blogger_balance(st, blogger["blogger_id"])
check("баланс блогера 250 ₽", bal["accrued"] == cc.money(250), bal["accrued"])
cust = cc.customer_balance(st, "CC-500100")
check("баллов покупателю 75", cust["points"] == 75, cust["points"])
totals = cc.citycode_totals(st)
check("доля CITY CODE 125 ₽", totals["citycode"] == cc.money(125))
check("резерв 50 ₽", totals["reserve"] == cc.money(50))
check("обязательства блогерам 250 ₽", totals["blogger_owed"] == cc.money(250))

# ══════════════════ Тест 6. Повторная транзакция ══════════════════
section("Тест 6. Повторный Transaction ID")
dup = cc.register_purchase(st, partner_id=partner["partner_id"], passport_id="CC-500100",
                           amount=5000, txn_id="TX-TEST-5000")
check("дубль не создан", dup["ok"] is False and dup["reason"] == "duplicate")
check("транзакций всё ещё 1", len(st["transactions"]) == 1)

dup2 = cc.confirm_purchase(st, "TX-TEST-5000", actor_id="admin")
check("повторное подтверждение отклонено", dup2["ok"] is False)
check("проводок не прибавилось", len(st["ledger"]) == 4, len(st["ledger"]))
check("баланс блогера не удвоился", cc.blogger_balance(st, blogger["blogger_id"])["accrued"] == cc.money(250))

# одинаковый чек без явного ID — детерминированный txn_id
r1 = cc.register_purchase(st, partner_id=partner["partner_id"], passport_id="CC-777", amount=1000)
r2 = cc.register_purchase(st, partner_id=partner["partner_id"], passport_id="CC-777", amount=1000)
check("один чек → один txn_id по умолчанию", r2["reason"] == "duplicate", r2["reason"])

# ══════════════════ Тест 7. Отклонённая покупка ══════════════════
section("Тест 7. Отклонённая покупка")
cc.register_purchase(st, partner_id=partner["partner_id"], passport_id="CC-500100",
                     amount=3000, txn_id="TX-REJECT")
before = len(st["ledger"])
rej = cc.reject_purchase(st, "TX-REJECT", actor_id="admin", reason="чек не найден")
check("отклонена", rej["ok"])
check("начислений нет", len(st["ledger"]) == before)
conf_rej = cc.confirm_purchase(st, "TX-REJECT")
check("отклонённую нельзя подтвердить", conf_rej["ok"] is False)

# ══════════════════ Тест 8. Отмена подтверждённой ══════════════════
section("Тест 8. Отмена покупки — обратные проводки")
cc.register_purchase(st, partner_id=partner["partner_id"], passport_id="CC-500100",
                     amount=2000, txn_id="TX-REVERSE")
cc.confirm_purchase(st, "TX-REVERSE", actor_id="admin")
after_confirm = cc.blogger_balance(st, blogger["blogger_id"])["accrued"]
ledger_before = len(st["ledger"])

rev = cc.reverse_purchase(st, "TX-REVERSE", actor_id="admin", reason="возврат")
check("отменена", rev["ok"])
check("созданы обратные проводки", len(rev["reversals"]) > 0, len(rev["reversals"]))
check("старые записи не удалены", len(st["ledger"]) > ledger_before)
reversed_entries = [e for e in st["ledger"] if e["txn_id"] == "TX-REVERSE" and e["status"] == "reversed"]
check("старые помечены reversed", len(reversed_entries) > 0)
after_reverse = cc.blogger_balance(st, blogger["blogger_id"])["accrued"]
pool_2000 = cc.money(cc.money(2000) * cc._d(10) / cc.HUNDRED)      # 200
blogger_2000 = cc.money(pool_2000 * cc._d(50) / cc.HUNDRED)          # 100
expected = after_confirm - blogger_2000
check("баланс уменьшился ровно на долю блогера", after_reverse == expected,
      f"{after_reverse} != {expected}")
check("статус reversed", st["transactions"]["TX-REVERSE"]["status"] == "reversed")

rev2 = cc.reverse_purchase(st, "TX-REVERSE")
check("повторная отмена отклонена", rev2["ok"] is False)

# ══════════════════ Тест 9. Повторная покупка клиента ══════════════════
section("Тест 9. Тот же клиент покупает снова")
cc.register_purchase(st, partner_id=partner["partner_id"], passport_id="CC-500100",
                     amount=1000, txn_id="TX-SECOND")
res9 = cc.confirm_purchase(st, "TX-SECOND", actor_id="admin")
check("вторая покупка подтверждена", res9["ok"])
check("атрибуция сохранилась", cc.attribution_of(st, 500100)["blogger_id"] == blogger["blogger_id"])
check("блогер получил ещё 50 ₽", res9["calc"]["parts"]["blogger"] == cc.money(50),
      res9["calc"]["parts"]["blogger"])

# ══════════════════ Тест 10. Другой партнёр — свои условия ══════════════════
section("Тест 10. Второй партнёр со своими условиями")
partner_b = cc.create_partner(
    st, title="Тестовый ресторан", category="Рестораны", budget_percent=20,
    split={"blogger": 40, "citycode": 30, "customer": 20, "reserve": 10},
    reward_type="discount_before", actor_id="admin",
)
check("у второго партнёра свой бюджет", partner_b["budget_percent"] == 20.0)
res10 = cc.register_purchase(st, partner_id=partner_b["partner_id"],
                             passport_id="CC-500100", amount=1000, txn_id="TX-PARTNER-B")
conf10 = cc.confirm_purchase(st, "TX-PARTNER-B", actor_id="admin")
calc10 = conf10["calc"]
check("пул 20% от 1000 = 200 ₽", calc10["pool"] == cc.money(200), calc10["pool"])
check("блогер 40% = 80 ₽", calc10["parts"]["blogger"] == cc.money(80), calc10["parts"]["blogger"])
check("CITY CODE 30% = 60 ₽", calc10["parts"]["citycode"] == cc.money(60))
check("атрибуция та же", cc.attribution_of(st, 500100)["blogger_id"] == blogger["blogger_id"])

# ══════════════════ Тест 11. Приостановка партнёра ══════════════════
section("Тест 11. Приостановка партнёра")
balance_before = cc.blogger_balance(st, blogger["blogger_id"])["accrued"]
cc.set_partner_status(st, partner["partner_id"], "paused", actor_id="admin")
check("статус paused", st["partners"][partner["partner_id"]]["status"] == "paused")
cc.register_purchase(st, partner_id=partner["partner_id"], passport_id="CC-500100",
                     amount=5000, txn_id="TX-PAUSED")
paused_res = cc.confirm_purchase(st, "TX-PAUSED", actor_id="admin")
check("покупка подтверждена, но без пула", paused_res["reason"] == "no_pool")
check("начислений нет", cc.blogger_balance(st, blogger["blogger_id"])["accrued"] == balance_before)
check("история покупок цела", st["transactions"]["TX-TEST-5000"]["status"] == "confirmed")
check("старые начисления целы", balance_before > 0)

cc.set_partner_status(st, partner["partner_id"], "active", actor_id="admin")
cc.register_purchase(st, partner_id=partner["partner_id"], passport_id="CC-500100",
                     amount=1000, txn_id="TX-RESUMED")
resumed = cc.confirm_purchase(st, "TX-RESUMED", actor_id="admin")
check("после возврата в active снова начисляет", resumed["reason"] == "confirmed")

# ══════════════════ Тест 12. Перезапуск (сериализация) ══════════════════
section("Тест 12. Перезапуск: состояние через JSON")
import json  # noqa: E402

raw = json.dumps({"citycode": st}, ensure_ascii=False)
restored = cc.ensure_state(json.loads(raw)["citycode"])
check("партнёры восстановлены", len(restored["partners"]) == len(st["partners"]))
check("блогеры восстановлены", len(restored["bloggers"]) == len(st["bloggers"]))
check("атрибуция восстановлена", len(restored["attribution"]) == len(st["attribution"]))
check("транзакции восстановлены", len(restored["transactions"]) == len(st["transactions"]))
check("журнал восстановлен", len(restored["ledger"]) == len(st["ledger"]))
check("баланс блогера тот же",
      cc.blogger_balance(restored, blogger["blogger_id"]) == cc.blogger_balance(st, blogger["blogger_id"]))
check("баллы клиента те же",
      cc.customer_balance(restored, "CC-500100") == cc.customer_balance(st, "CC-500100"))
dup_after_restart = cc.confirm_purchase(restored, "TX-TEST-5000")
check("после перезапуска повтор не начисляет", dup_after_restart["ok"] is False)

# ══════════════════ Выплаты ══════════════════
section("Дополнительно: выплаты блогеру")
bal = cc.blogger_balance(st, blogger["blogger_id"])
if bal["available"] > 0:
    st["bloggers"][blogger["blogger_id"]]["min_payout"] = 0
    payout = cc.create_payout(st, blogger["blogger_id"], amount=bal["available"], actor_id="admin")
    check("выплата создана", payout["payout_id"].startswith("PY-"))
    check("баланс обнулился",
          cc.blogger_balance(st, blogger["blogger_id"])["available"] == cc.money(0))
    try:
        cc.create_payout(st, blogger["blogger_id"], actor_id="admin")
        check("повторная выплата запрещена", False)
    except ValueError:
        check("повторная выплата запрещена", True)

check("выплат в журнале 1", len([p for p in st["payouts"].values()]) == 1)

# ══════════════════ Точная арифметика ══════════════════
section("Decimal: деньги не плывут")
check("5000 × 10% = ровно 500", cc.money(cc.money(5000) * cc._d(10) / cc.HUNDRED) == cc.money(500))
check("0.1 + 0.2 = 0.3", cc.money(cc.money("0.1") + cc.money("0.2")) == cc.money("0.3"))
p3 = cc.create_partner(st, title="Кривой чек", budget_percent=10,
                       split={"blogger": 50, "citycode": 25, "customer": 15, "reserve": 10})
c3 = cc.calculate_pool(p3, "333.33")
check("пул от 333.33 ₽ = 33.33 ₽", c3["pool"] == cc.money("33.33"), c3["pool"])
check("сумма долей не превышает пул", sum(c3["parts"].values()) <= c3["pool"])

# отключённое направление
p4 = cc.create_partner(st, title="Без резерва", budget_percent=10,
                       split={"blogger": 60, "citycode": 30, "customer": 10, "reserve": 0})
c4 = cc.calculate_pool(p4, 5000)
check("нулевая доля = отключено", c4["parts"]["reserve"] == cc.money(0))
check("пул распределён полностью", c4["undistributed"] == cc.money(0))
check("сумма долей = пул (60/30/10)", sum(c4["parts"].values()) == c4["pool"])

# ══════════════════ Аналитика ══════════════════
section("Аналитика")
ps = cc.partner_stats(st, partner["partner_id"])
check("статистика партнёра считается", ps["confirmed"] > 0, ps)
bs = cc.blogger_stats(st, blogger["blogger_id"])
check("статистика блогера считается", bs["invited"] == 1, bs)
sys_st = cc.system_stats(st)
check("статистика системы считается", sys_st["partners"] >= 3, sys_st)
check("регистрации ≠ покупатели", sys_st["attributed"] == 1 and sys_st["confirmed"] >= 1)

print()
print("=" * 60)
print(f"ИТОГ: {PASS} прошло, {FAIL} упало")
if ERRORS:
    print("\nПровалы:")
    for e in ERRORS:
        print("  ·", e)
print("=" * 60)
sys.exit(1 if FAIL else 0)
