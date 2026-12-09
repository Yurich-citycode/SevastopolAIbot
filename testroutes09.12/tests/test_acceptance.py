# -*- coding: utf-8 -*-
"""Критерии приёмки из раздела 7 ТЗ — проверяются автоматически.

Запуск:  python tests/test_acceptance.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import storage
import routes20

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    mark = "✅" if ok else "❌"
    print(f"  {mark} {name}" + (f"  ({detail})" if detail and not ok else ""))


def fresh():
    """Один экземпляр хранилища — иначе второй перетрёт данные первого."""
    tmp = Path(tempfile.mkdtemp()) / "db.json"
    st = storage.JsonStore(tmp)
    return st, routes20.RoutesCore(st)


def seed(store: storage.JsonStore) -> None:
    """3 маршрута: 2, 5 и 15 точек — ТЗ 7 требует проверить все три."""
    for rid, count in (("R0001", 2), ("R0002", 5), ("R0003", 15)):
        store.upsert_route({
            "route_id": rid, "title": f"Маршрут {rid}", "status": "published",
            "order": int(rid[-1]), "xp": routes20.XP_ROUTE_DONE,
        })
        for i in range(1, count + 1):
            store.upsert_point(rid, {
                "point_id": f"{rid}_P{i:02d}", "order": i,
                "title": f"Точка {i}", "lat": 44.6000 + i * 0.001,
                "lon": 33.5200 + i * 0.001, "radius_m": 100, "mandatory": True,
            })


def main() -> int:
    print("=" * 64)
    print("  CITY ROUTES 2.0 — критерии приёмки (ТЗ раздел 7)")
    print("=" * 64)

    # ── 1. Каталог ──
    store, core = fresh()
    seed(store)
    store.upsert_route({"route_id": "R0009", "title": "Черновик", "status": "draft", "order": 9})
    store.upsert_route({"route_id": "R0010", "title": "Архив", "status": "archived", "order": 10})

    ids = [r["route_id"] for r in core.published_routes()]
    check("черновики и архив не видны", ids == ["R0001", "R0002", "R0003"], str(ids))
    check("маршрут с 2 точками", len(core.points("R0001")) == 2)
    check("маршрут с 5 точками", len(core.points("R0002")) == 5)
    check("маршрут с 15 точками", len(core.points("R0003")) == 15)

    # ── 2. Сортировка строк не ломает связи ──
    store2, core2 = fresh()
    seed(store2)
    pts = store2.data["points"]["R0001"]
    store2.data["points"]["R0001"] = list(reversed(pts))  # перемешали
    store2.save()
    got = [p["point_id"] for p in core2.points("R0001")]
    check("порядок точек берётся из поля, а не из массива",
          got == ["R0001_P01", "R0001_P02"], str(got))

    # ── 3. GPS внутри радиуса ──
    p = core.point("R0001", "R0001_P01")
    res = core.checkin_gps(100, "tester", "R0001", "R0001_P01",
                           p["lat"] + 0.0002, p["lon"] + 0.0002)  # ~27 м
    check("inside: check-in принят", res["ok"] is True, res.get("reason", ""))
    exp_point = routes20.xp_for_point({"difficulty": ""}, 2)
    check("inside: XP начислен", res["xp"] == exp_point, f'{res["xp"]} vs {exp_point}')
    check("inside: расстояние посчитано", res["distance_m"] < 100, str(res["distance_m"]))

    # ── 4. GPS вне радиуса ──
    res2 = core.checkin_gps(101, "far", "R0001", "R0001_P01",
                            p["lat"] + 0.01, p["lon"] + 0.01)  # ~1.4 км
    check("outside: отклонён", res2["ok"] is False and res2["reason"] == "out_of_radius")
    check("outside: XP не начислен", res2["xp"] == 0)
    rej = [c for c in store.data["checkins"] if c["status"] == "rejected"]
    check("outside: попытка сохранена в журнал", len(rej) == 1, str(len(rej)))

    # ── 5. Повторный check-in ──
    res3 = core.checkin_gps(100, "tester", "R0001", "R0001_P01",
                            p["lat"], p["lon"])
    check("повтор: XP не начислен", res3["xp"] == 0, str(res3["xp"]))
    check("повтор: помечен already", res3["already"] is True)
    check("повтор: в журнале XP одна запись за точку",
          sum(1 for e in store.data["xp_log"] if e["point_id"] == "R0001_P01") == 1)

    # ── 6. Прогресс ──
    pr = core.progress(100, "R0001")
    check("прогресс: 1 из 2 = 50%", pr["points_visited"] == 1 and pr["progress_percent"] == 50,
          f'{pr["points_visited"]}/{pr["points_total"]}')
    check("прогресс: статус in_progress", pr["status"] == "in_progress")

    p2 = core.point("R0001", "R0001_P02")
    core.checkin_gps(100, "tester", "R0001", "R0001_P02", p2["lat"], p2["lon"])
    pr2 = core.progress(100, "R0001")
    check("прогресс: завершён при всех точках", pr2["status"] == "completed")
    check("завершение маршрута дало бонус",
          any(e["event"] == "ROUTE_COMPLETED" for e in store.data["xp_log"]))

    # ── 7. Начало маршрута ──
    core.start_route(200, "R0002")
    core.start_route(200, "R0002")
    start_xp = [e for e in store.data["xp_log"] if e["event"] == "ROUTE_START"
                and e["user_id"] == 200]
    check("старт маршрута: XP один раз", len(start_xp) == 1, str(len(start_xp)))

    # ── 8. QR ──
    token = routes20.make_qr_token()
    store.add_qr(token, "R0001", "R0001_P01")
    check("QR: токен случайный", len(token) >= 16 and token != routes20.make_qr_token())
    check("QR: deep link собран",
          routes20.qr_deep_link("SevastopolAiBot", token).endswith(f"start=qr_{token}"))
    check("QR: payload разобран", routes20.parse_qr_payload(f"qr_{token}") == token)
    check("QR: неверный токен отклонён",
          core.checkin_qr(300, "u", "нет-такого")["reason"] == "unknown_token")
    store.disable_qr(token)
    check("QR: отключённый токен отклонён",
          core.checkin_qr(300, "u", token)["reason"] == "disabled_token")
    t2 = routes20.make_qr_token()
    store.add_qr(t2, "R0002", "R0002_P03")
    r1 = core.checkin_qr(300, "u", t2)
    r2 = core.checkin_qr(300, "u", t2)
    check("QR: первый проход даёт XP", r1["ok"] and r1["xp"] > 0, str(r1["xp"]))
    check("QR: повтор не даёт XP", r2["xp"] == 0, str(r2["xp"]))

    # ── 9. Пользовательский контент ──
    c = core.submit_contribution(400, "author", "R0001", "R0001_P01",
                                 "photo", "красивый вид", "FILE123")
    check("контент: создан со статусом pending", c["status"] == "pending")
    check("контент: публично не виден", core.public_contributions("R0001") == [])
    check("контент: в очереди модерации", len(core.pending_contributions()) == 1)
    core.approve_contribution(c["contribution_id"], 900)
    check("контент: после одобрения виден",
          len(core.public_contributions("R0001")) == 1)
    c2 = core.submit_contribution(401, "bad", "R0001", None, "note", "текст")
    core.reject_contribution(c2["contribution_id"], 900)
    check("контент: отклонённый не виден",
          len(core.public_contributions("R0001")) == 1)
    check("контент: неверный тип отклонён",
          core.submit_contribution(402, "x", "R0001", None, "hack", "")["ok"] is False)

    # ── 10. Ошибка сохранения не даёт XP ──
    store3, core3 = fresh()
    seed(store3)

    class BrokenStore(type(store3)):
        def add_xp_log(self, *a, **k):
            raise RuntimeError("диск недоступен")

    broken = BrokenStore(store3.path)
    core_b = routes20.RoutesCore(broken)
    p3 = core_b.point("R0001", "R0001_P01")
    try:
        core_b.checkin_gps(500, "u", "R0001", "R0001_P01", p3["lat"], p3["lon"])
        crashed = False
    except RuntimeError:
        crashed = True
    check("сбой сохранения не маскируется", crashed)
    check("сбой сохранения: XP в журнале нет",
          sum(1 for e in broken.data["xp_log"] if e["user_id"] == 500) == 0)

    # ── 11. XP пропорционально вкладу ──
    check("XP: лёгкий маршрут = база",
          routes20.xp_for_point({"difficulty": "лёгкий"}, 5) == routes20.XP_POINT_BASE)
    check("XP: сложный маршрут дороже лёгкого",
          routes20.xp_for_point({"difficulty": "сложный"}, 5)
          > routes20.xp_for_point({"difficulty": "лёгкий"}, 5))
    check("XP: длинный маршрут даёт больше за точку",
          routes20.xp_for_point({"difficulty": ""}, 15)
          > routes20.xp_for_point({"difficulty": ""}, 5))
    check("XP: за фото после одобрения > 0",
          routes20.xp_for_contribution("photo") > 0)
    check("XP: за правку больше, чем за заметку",
          routes20.xp_for_contribution("correction") > routes20.xp_for_contribution("note"))
    check("XP: неизвестный тип = 0", routes20.xp_for_contribution("hack") == 0)

    # ── 12. Одобрение даёт XP автору ──
    store4, core4 = fresh()
    seed(store4)
    c3 = core4.submit_contribution(700, "author", "R0001", "R0001_P01",
                                   "photo", "вид", "FILE")
    before = store4.user_xp(700)
    res_ap = core4.approve_contribution(c3["contribution_id"], 900)
    check("одобрение: XP начислен автору", store4.user_xp(700) > before,
          f"{before} → {store4.user_xp(700)}")
    check("одобрение: сумма совпадает с моделью",
          res_ap["xp"] == routes20.xp_for_contribution("photo"), str(res_ap["xp"]))
    check("повторное одобрение XP не даёт",
          core4.approve_contribution(c3["contribution_id"], 900)["ok"] is False)

    # ── 13. Дневной кап ──
    store5, core5 = fresh()
    seed(store5)
    granted = 0
    for i in range(60):
        granted += store5.grant_xp(800, "R0001", None, "TEST", 20,
                                   routes20.DAILY_XP_CAP)
    check("кап: больше дневного лимита не начислить",
          granted <= routes20.DAILY_XP_CAP, f"начислено {granted}")
    check("кап: ровно по лимиту", granted == routes20.DAILY_XP_CAP, str(granted))

    # ── Итог ──
    print()
    print("=" * 64)
    print(f"  ИТОГ: {len(PASS)} прошло, {len(FAIL)} упало")
    if FAIL:
        for f in FAIL:
            print(f"    ❌ {f}")
    print("=" * 64)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
