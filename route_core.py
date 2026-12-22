# -*- coding: utf-8 -*-
"""Маршруты 2.0 — точки, чек-ины, прогресс, XP, QR.

Модуль самодостаточный: не знает про Telegram и не трогает паспорта
напрямую. Всё, что нужно снаружи — три функции-крючка, которые передаёт
основной бот:

    save_state()        — сохранить состояние на диск
    grant_xp(uid, n)    — начислить XP (с учётом дневного капа бота)
    xp_today(uid)       — сколько XP человек уже взял сегодня

Так модуль можно тестировать отдельно и нельзя случайно сломать
основную логику бота.

Данные живут в STATE_FILE под ключами:
    route_points   — {тысячи строк} точки маршрутов из таблицы
    route_progress — прогресс людей: кто какие точки прошёл
    route_qr       — QR-коды, привязанные к точкам
"""

from __future__ import annotations

import math
import re
import secrets
from datetime import datetime, timezone

# ────────────────────── геометрия ──────────────────────

EARTH_RADIUS_M = 6_371_000.0

# Радиус по умолчанию. 100 м в городе мало: GPS между домами врёт на 30–50 м,
# человек стоит у точки и получает отказ. 150 м — запас, но не «через дорогу».
DEFAULT_RADIUS_M = 150
MIN_RADIUS_M = 30
MAX_RADIUS_M = 1000


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Расстояние между двумя точками на земле, в метрах (формула Haversine)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (math.sin(dphi / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2)
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


# ────────────────────── XP ──────────────────────

XP_START_ROUTE = 5          # начал маршрут (один раз)
XP_POINT_BASE = 20          # подтверждённая точка до коэффициентов
XP_POINT_PER_EXTRA = 2      # +2 XP за каждую точку сверх 10 в маршруте
XP_ROUTE_DONE = 50          # прошёл все обязательные точки
XP_QR_BONUS = 0             # за QR отдельно не платим

DIFFICULTY_MULT = {
    "лёгкий": 1.0, "легкий": 1.0, "easy": 1.0,
    "средний": 1.3, "medium": 1.3,
    "сложный": 1.6, "hard": 1.6,
    "очень сложный": 2.0,
}
DEFAULT_DIFFICULTY = 1.0


def difficulty_mult(route: dict) -> float:
    """Сложность из таблицы: колонка «Сложность» (рус) или difficulty (англ).

    Раньше читался только английский ключ — коэффициент никогда не срабатывал,
    все маршруты считались лёгкими. Теперь понимаем оба варианта.
    """
    route = route or {}
    raw = route.get("Сложность") or route.get("difficulty") or ""
    return DIFFICULTY_MULT.get(str(raw).strip().lower(), DEFAULT_DIFFICULTY)


def xp_for_point(route: dict, points_total: int) -> int:
    """Сколько даёт одна точка: сложность маршрута + размер маршрута."""
    base = XP_POINT_BASE
    if points_total > 10:
        base += (points_total - 10) * XP_POINT_PER_EXTRA
    return int(round(base * difficulty_mult(route)))


# ────────────────────── QR ──────────────────────

def make_qr_token() -> str:
    """Случайный непредсказуемый токен QR-кода."""
    return secrets.token_urlsafe(16)


def qr_deep_link(bot_username: str, token: str) -> str:
    return f"https://t.me/{bot_username}?start=qr_{token}"


def parse_qr_payload(payload: str) -> str | None:
    """Достаёт токен из /start qr_<TOKEN>. Всё остальное — None."""
    text = (payload or "").strip()
    if not text.startswith("qr_"):
        return None
    token = text[3:].strip()
    return token or None


# ────────────────────── чтение таблицы ──────────────────────

def _s(row: dict, *keys, default: str = "") -> str:
    """Первое непустое значение из перечисленных колонок."""
    for k in keys:
        if k in row:
            v = row.get(k)
            if v is None:
                continue
            t = str(v).strip()
            if t and t.lower() not in ("nan", "none", "nat"):
                return t
    return default


def _f(row: dict, *keys, default: float = 0.0) -> float:
    """Число из колонки. Запятая как разделитель тоже понимается."""
    for k in keys:
        if k in row:
            raw = str(row.get(k) or "").strip().replace(",", ".")
            if not raw or raw.lower() in ("nan", "none", "nat"):
                continue
            try:
                return float(raw)
            except ValueError:
                continue
    return default


def _bool(row: dict, *keys, default: bool = True) -> bool:
    for k in keys:
        if k in row:
            raw = str(row.get(k) or "").strip().lower()
            if raw in ("", "nan", "none", "nat"):
                continue
            return raw in ("1", "да", "yes", "true", "y", "+", "обязательная")
    return default


def _latlon(raw: str) -> tuple[float | None, float | None]:
    """«44.610761, 33.542573» → (44.610761, 33.542573)."""
    nums = re.findall(r"-?\d+(?:[.,]\d+)?", raw or "")
    if len(nums) < 2:
        return None, None
    try:
        return float(nums[0].replace(",", ".")), float(nums[1].replace(",", "."))
    except ValueError:
        return None, None


def load_points(rows: list[dict]) -> dict[str, list[dict]]:
    """Лист RoutePoints → {route_id: [точки]}.

    Понимает и колонки с подчёркиванием (Route_ID), и с пробелом (Route ID),
    потому что в таблице люди пишут по-разному.
    """
    by_route: dict[str, list[dict]] = {}
    seen_point_ids: set[str] = set()
    for row in rows or []:
        rid = _s(row, "Route_ID", "Route ID", "Маршрут_ID", "Маршрут")
        title = _s(row, "Название", "Наименование", "Точка")
        point_id = _s(row, "Point_ID", "Point ID")
        point_status = _s(row, "Статус", "Status").lower()
        if point_status and point_status not in {"published", "active", "опубликована", "активна"}:
            continue
        # Never derive identifiers from row order: moving a spreadsheet row must not
        # change a point's identity or detach progress/check-ins.
        if not rid or not title or not point_id or len(point_id.encode("utf-8")) > 40:
            continue

        lat_raw = _s(row, "Широта", "Latitude", "Lat")
        lon_raw = _s(row, "Долгота", "Longitude", "Lon", "Lng")
        lat = _f(row, "Широта", "Latitude", "Lat", default=0.0)
        lon = _f(row, "Долгота", "Longitude", "Lon", "Lng", default=0.0)
        coordinates_present = bool(lat_raw and lon_raw)
        if not coordinates_present:
            # запасной путь: одна колонка «Координаты» через запятую
            lat2, lon2 = _latlon(_s(row, "Координаты", "Координаты_точки"))
            if lat2 is not None and lon2 is not None:
                lat, lon = lat2, lon2
                coordinates_present = True
        if not coordinates_present or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            # Некорректные координаты нельзя публиковать для GPS-check-in.
            continue
        if point_id in seen_point_ids:
            continue
        seen_point_ids.add(point_id)

        radius = int(_f(row, "Радиус_Checkin_м", "Радиус", "Радиус_м",
                        default=DEFAULT_RADIUS_M) or DEFAULT_RADIUS_M)
        radius = max(MIN_RADIUS_M, min(MAX_RADIUS_M, radius))

        by_route.setdefault(rid, []).append({
            "point_id": point_id,
            "route_id": rid,
            "order": int(_f(row, "Порядок", "Номер", default=0) or 0),
            "title": title,
            "description": _s(row, "Описание"),
            "lat": lat,
            "lon": lon,
            "radius_m": radius,
            "mandatory": _bool(row, "Обязательная_точка", "Обязательная", default=True),
            "photo": _s(row, "Фото", "Ссылка на фото"),
        })

    for pts in by_route.values():
        pts.sort(key=lambda p: (int(p.get("order") or 0), str(p.get("point_id"))))
    return by_route


# ────────────────────── прогресс и ответы ──────────────────────

def empty_route_state() -> dict:
    """Схема для нового человека. Ничего лишнего, только то, что нужно."""
    return {}


def ensure_entry(progress: dict, user_id: int, route_id: str) -> dict:
    """Запись прогресса человека по маршруту. Создаётся при первом касании."""
    user = progress.setdefault(str(user_id), {})
    entry = user.setdefault(route_id, {
        "visited": [],          # [point_id]
        "started_at": None,
        "completed_awarded": False,
        "last_at": None,
    })
    if not isinstance(entry.get("visited"), list):
        entry["visited"] = []
    return entry


def route_progress(points: list[dict], entry: dict) -> dict:
    """Сколько обязательных точек пройдено. QR и GPS считаются одинаково."""
    mandatory = [p for p in points if p.get("mandatory", True)]
    total = len(mandatory)
    visited = set(entry.get("visited") or [])
    done = len({p["point_id"] for p in mandatory} & visited)
    percent = int(round(done / total * 100)) if total else 0
    if not total:
        status = "no_points"
    elif done == 0:
        status = "not_started"
    elif done >= total:
        status = "completed"
    else:
        status = "in_progress"
    return {
        "points_total": total,
        "points_done": done,
        "percent": percent,
        "status": status,
    }


def next_point(points: list[dict], entry: dict) -> dict | None:
    """Первая непройденная обязательная точка — «куда идти дальше»."""
    visited = set(entry.get("visited") or [])
    for p in points:
        if p.get("mandatory", True) and p["point_id"] not in visited:
            return p
    return None


def check_gps(point: dict, lat: float, lon: float) -> dict:
    """Проверка «человек действительно у точки».

    Возвращает {ok, distance_m, radius_m, reason}. Ничего не пишет —
    решение о начислении принимает бот.
    """
    try:
        plat = float(point["lat"])
        plon = float(point["lon"])
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "reason": "point_broken", "distance_m": None, "radius_m": None}

    radius = float(point.get("radius_m") or DEFAULT_RADIUS_M)
    distance = haversine(float(lat), float(lon), plat, plon)
    if distance > radius:
        return {
            "ok": False,
            "reason": "out_of_radius",
            "distance_m": round(distance, 1),
            "radius_m": radius,
        }
    return {"ok": True, "reason": "accepted", "distance_m": round(distance, 1), "radius_m": radius}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
