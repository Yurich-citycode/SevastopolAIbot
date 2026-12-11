# -*- coding: utf-8 -*-
"""Тесты ядра маршрутов 2.0. Без Telegram — только логика."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import route_core as rc  # noqa: E402

passed = 0
failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✅ {name}")
    else:
        failed += 1
        print(f"  ❌ {name} {extra}")


print("== 1. Геометрия ==")

# Москва — Питер, известное расстояние ~635 км
d = rc.haversine(55.7558, 37.6173, 59.9343, 30.3351)
check("haversine Москва→Питер ≈ 635 км", 620_000 < d < 650_000, f"{d/1000:.0f} км")

# одна и та же точка — 0 м
check("haversine точка в себя = 0", rc.haversine(44.6, 33.5, 44.6, 33.5) < 1)

# 150 м по широте ≈ 0.00135°
d150 = rc.haversine(44.600000, 33.500000, 44.601350, 33.500000)
check("150 м по широте", 145 < d150 < 155, f"{d150:.1f}")

print("== 2. XP за точку ==")

easy = {"difficulty": "лёгкий"}
mid = {"difficulty": "средний"}
hard = {"difficulty": "сложный"}
vhard = {"difficulty": "очень сложный"}
unknown = {"difficulty": "какая-то хрень"}

check("лёгкий = 20", rc.xp_for_point(easy, 2) == 20, rc.xp_for_point(easy, 2))
check("средний = 26", rc.xp_for_point(mid, 2) == 26, rc.xp_for_point(mid, 2))
check("сложный = 32", rc.xp_for_point(hard, 2) == 32, rc.xp_for_point(hard, 2))
check("очень сложный = 40", rc.xp_for_point(vhard, 2) == 40, rc.xp_for_point(vhard, 2))
check("неизвестная сложность = лёгкий", rc.xp_for_point(unknown, 2) == 20)
check("15 точек сложный = 48", rc.xp_for_point(hard, 15) == 48, rc.xp_for_point(hard, 15))
check("10 точек — надбавки нет", rc.xp_for_point(easy, 10) == 20)

print("== 3. Чтение RoutePoints ==")

rows = [
    {"Route_ID": "R1", "Point_ID": "P1", "Порядок": "2", "Название": "Вторая",
     "Широта": "44.61", "Долгота": "33.52"},
    {"Route_ID": "R1", "Point_ID": "P2", "Порядок": "1", "Название": "Первая",
     "Координаты": "44.60, 33.51"},
    {"Route_ID": "R1", "Point_ID": "P3", "Порядок": "3", "Название": "Без координат"},
    {"Route_ID": "R2", "Point_ID": "Q1", "Порядок": "1", "Название": "Другой маршрут",
     "Широта": 44.5, "Долгота": 33.4, "Радиус_Checkin_м": "300"},
]
by_route = rc.load_points(rows)

check("маршрутов найдено 2", len(by_route) == 2, list(by_route))
check("R1: 2 точки (без координат отброшена)", len(by_route.get("R1", [])) == 2)
check("сортировка по порядку", [p["title"] for p in by_route["R1"]] == ["Первая", "Вторая"])
check("координаты из одной колонки", by_route["R1"][0]["lat"] == 44.60)
check("радиус по умолчанию 150", by_route["R1"][0]["radius_m"] == 150,
      by_route["R1"][0]["radius_m"])
check("свой радиус 300", by_route["R2"][0]["radius_m"] == 300)

print("== 4. Прогресс ==")

pts = by_route["R1"]
entry = rc.ensure_entry({}, 111, "R1")
check("новый человек: 0 из 2", rc.route_progress(pts, entry)["points_done"] == 0)
check("новый: статус not_started", rc.route_progress(pts, entry)["status"] == "not_started")
check("следующая точка — первая", rc.next_point(pts, entry)["point_id"] == "P2")

entry["visited"] = ["P2"]
check("1 из 2 = 50%", rc.route_progress(pts, entry)["percent"] == 50)
check("следующая — P1", rc.next_point(pts, entry)["point_id"] == "P1")

entry["visited"] = ["P1", "P2"]
pr = rc.route_progress(pts, entry)
check("все точки: completed", pr["status"] == "completed")
check("следующей нет", rc.next_point(pts, entry) is None)

check("маршрут без точек не падает", rc.route_progress([], {})["status"] == "no_points")
check("next_point на пустом = None", rc.next_point([], {}) is None)

print("== 5. Проверка GPS ==")

point = {"lat": 44.6000, "lon": 33.5000, "radius_m": 150}

ok = rc.check_gps(point, 44.6005, 33.5000)   # ~55 м
check("55 м — принято", ok["ok"] is True, ok)
check("расстояние посчитано", 50 < ok["distance_m"] < 60, ok["distance_m"])

far = rc.check_gps(point, 44.6100, 33.5000)  # ~1.1 км
check("1 км — отказ", far["ok"] is False)
check("причина out_of_radius", far["reason"] == "out_of_radius")

edge = rc.check_gps(point, 44.60136, 33.5000)  # ~151 м
check("151 м — отказ (граница)", edge["ok"] is False, edge)

near = rc.check_gps(point, 44.60130, 33.5000)  # ~144 м
check("144 м — принято", near["ok"] is True, near)

broken = rc.check_gps({"lat": "нет", "lon": "числа"}, 44.6, 33.5)
check("битые координаты — отказ, не падение", broken["ok"] is False and broken["reason"] == "point_broken")

# радиус по умолчанию, если в точке не указан
no_radius = {"lat": 44.6000, "lon": 33.5000}
check("без радиуса берётся 150", rc.check_gps(no_radius, 44.60130, 33.5)["ok"] is True)

print("== 6. QR ==")

token = rc.make_qr_token()
check("токен не пустой", len(token) > 10)
check("токены разные", rc.make_qr_token() != rc.make_qr_token())
link = rc.qr_deep_link("SevastopolAiBot", token)
check("ссылка правильная", link == f"https://t.me/SevastopolAiBot?start=qr_{token}", link)
check("parse_qr находит токен", rc.parse_qr_payload(f"qr_{token}") == token)
check("parse_qr чужое — None", rc.parse_qr_payload("src_vk") is None)
check("parse_qr пустое — None", rc.parse_qr_payload("qr_") is None)
check("parse_qr пробелы", rc.parse_qr_payload(f"  qr_{token}  ") == token)

print("== 7. Устойчивость к мусору в таблице ==")

junk = [
    {"Route_ID": "", "Название": "без маршрута", "Широта": 1, "Долгота": 1},
    {"Route_ID": "R3", "Название": "nan", "Широта": "nan", "Долгота": "nan"},
    {"Route_ID": "R3", "Point_ID": "A", "Название": "норм", "Широта": "44,61", "Долгота": "33,52"},
    {"Route_ID": "R3", "Point_ID": "B", "Название": "радиус-бред", "Широта": 44.6, "Долгота": 33.5,
     "Радиус_Checkin_м": "999999"},
]
res = rc.load_points(junk)
check("мусорные строки отброшены", len(res.get("R3", [])) == 2, len(res.get("R3", [])))
check("запятая в координатах понята", any(p["lat"] == 44.61 for p in res["R3"]))
check("радиус зажат до 1000", max(p["radius_m"] for p in res["R3"]) == 1000)

print("== 8. Сложность из таблицы ==")

# Колонка в листе «Маршруты» называется «Сложность» (по-русски).
# Раньше ядро читало только английский "difficulty" — множитель не срабатывал.
for word, xp in {"лёгкий": 20, "средний": 26, "сложный": 32, "очень сложный": 40}.items():
    check(f"сложность «{word}» → {xp} XP", rc.xp_for_point({"Сложность": word}, 3) == xp,
          rc.xp_for_point({"Сложность": word}, 3))
check("пустая сложность = лёгкий", rc.xp_for_point({"Сложность": ""}, 3) == 20)
check("мусорная сложность = лёгкий", rc.xp_for_point({"Сложность": "неизвестно"}, 3) == 20)
check("английский ключ понят", rc.xp_for_point({"difficulty": "hard"}, 3) == 32)
check("длинный маршрут дороже", rc.xp_for_point({"Сложность": "сложный"}, 11) == 35)

print("== 9. Сценарии маршрута целиком ==")

# Как это будет в боте: точки из таблицы, человек идёт, отмечается.
rows = [
    {"Route_ID": "KRUG", "Point_ID": "k1", "Порядок": 1, "Название": "Памятник",
     "Широта": 44.6135, "Долгота": 33.5225},
    {"Route_ID": "KRUG", "Point_ID": "k2", "Порядок": 2, "Название": "Бухта",
     "Широта": 44.6180, "Долгота": 33.5260},
    {"Route_ID": "KRUG", "Point_ID": "k3", "Порядок": 3, "Название": "Маяк",
     "Широта": 44.6210, "Долгота": 33.5290},
]
routes = rc.load_points(rows)
pts = routes["KRUG"]
check("3 точки загружены", len(pts) == 3, len(pts))
check("порядок соблюдён", [p["title"] for p in pts] == ["Памятник", "Бухта", "Маяк"])
check("радиус по умолчанию 150", all(p["radius_m"] == 150 for p in pts))

prog = {}
entry = rc.ensure_entry(prog, 555, "KRUG")
check("старт: 0 из 3", rc.route_progress(pts, entry)["points_done"] == 0)
check("старт: идём к первой", rc.next_point(pts, entry)["point_id"] == "k1")

# человек стоит на первой точке
ok = rc.check_gps(pts[0], 44.6136, 33.5226)
check("на точке — пускает", ok["ok"] is True, ok.get("distance_m"))
entry["visited"].append("k1")
check("после первой: 1 из 3", rc.route_progress(pts, entry)["points_done"] == 1)
check("дальше вторая", rc.next_point(pts, entry)["point_id"] == "k2")

# человек в 2 км — отказ
far = rc.check_gps(pts[1], 44.630, 33.545)
check("в 2 км — отказ", far["ok"] is False and far["reason"] == "out_of_radius")
check("в отказе есть метры", isinstance(far["distance_m"], float))

# повторная отметка той же точки не двигает прогресс
before = rc.route_progress(pts, entry)["points_done"]
entry["visited"].append("k1")
check("повтор не двигает прогресс", rc.route_progress(pts, entry)["points_done"] == before)

# доходим до конца
entry["visited"] += ["k2", "k3"]
fin = rc.route_progress(pts, entry)
check("финиш: 3 из 3", fin["points_done"] == 3)
check("финиш: статус completed", fin["status"] == "completed", fin["status"])
check("на финише идти некуда", rc.next_point(pts, entry) is None)

# необязательная точка не мешает финишу
rows2 = [dict(r) for r in rows]
rows2[2]["Обязательная_точка"] = "нет"
pts2 = rc.load_points(rows2)["KRUG"]
entry2 = rc.ensure_entry({}, 777, "KRUG2")
entry2["visited"] = ["k1", "k2"]
p2 = rc.route_progress(pts2, entry2)
check("необязательная не блокирует финиш", p2["status"] == "completed", p2["status"])


print()
print(f"ИТОГ: {passed} прошло, {failed} упало")
sys.exit(1 if failed else 0)
