# -*- coding: utf-8 -*-
"""City Routes 2.0 — ядро.

Здесь нет Telegram: только маршруты, точки, check-in, прогресс, XP и QR.
Так проще тестировать и так же проще перенести в основной бот, когда
обкатаем в песочнице.

ТЗ: разделы 4.3 (GPS), 4.4 (контент), 4.6 (XP), 4.7 (QR).
"""

from __future__ import annotations

import math
import secrets
import time
from datetime import datetime, timezone
from typing import Any

# ────────────────────── геометрия ──────────────────────

EARTH_RADIUS_M = 6_371_000.0


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Расстояние между двумя точками на земле, в метрах.

    ТЗ 4.3: «Рассчитать расстояние от координат пользователя до точки по Haversine».
    """
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (math.sin(dphi / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2)
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


# ────────────────────── XP ──────────────────────
# Награда пропорциональна вкладу: чем сложнее маршрут и чем больше человек
# принёс пользы, тем больше XP. Награда за «просто прошёл точку» — базовая,
# награда за контент — отдельная и только после одобрения.

XP_START_ROUTE = 5        # начал маршрут
XP_POINT_BASE = 20        # подтверждённая точка (до коэффициентов)
XP_POINT_PER_EXTRA = 2    # +2 XP за каждую точку сверх 10 в маршруте
XP_ROUTE_DONE = 50        # завершил все обязательные точки
XP_QR_BONUS = 0           # за QR пока не отдельная награда

# Сложность маршрута умножает награду за точку
DIFFICULTY_MULT = {
    "лёгкий": 1.0, "легкий": 1.0, "easy": 1.0,
    "средний": 1.3, "medium": 1.3,
    "сложный": 1.6, "hard": 1.6,
    "очень сложный": 2.0,
}
DEFAULT_DIFFICULTY = 1.0

# Награда за пользовательский контент — только после одобрения
XP_CONTRIBUTION = {
    "photo": 10,       # принёс кадр точки
    "note": 5,         # полезная заметка
    "condition": 8,    # состояние маршрута: грязь, закрыто, вода
    "correction": 15,  # исправил ошибку в данных
}
DAILY_XP_CAP = 300   # защита от накрутки: больше 300 XP в день не даём


def difficulty_mult(route: dict) -> float:
    """Коэффициент сложности маршрута. Неизвестная сложность = 1.0."""
    raw = str((route or {}).get("difficulty") or "").strip().lower()
    return DIFFICULTY_MULT.get(raw, DEFAULT_DIFFICULTY)


def xp_for_point(route: dict, points_total: int) -> int:
    """Сколько даёт одна точка с учётом сложности и размера маршрута."""
    base = XP_POINT_BASE
    if points_total > 10:
        base += (points_total - 10) * XP_POINT_PER_EXTRA
    return int(round(base * difficulty_mult(route)))


def xp_for_contribution(kind: str) -> int:
    """Награда за одобренный материал. Неизвестный тип — 0."""
    return int(XP_CONTRIBUTION.get(kind, 0))


# ────────────────────── время ──────────────────────


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ────────────────────── QR ──────────────────────


def make_qr_token() -> str:
    """ТЗ 3.6: токены случайные, непредсказуемые, отзываемые."""
    return secrets.token_urlsafe(16)


def qr_deep_link(bot_username: str, token: str) -> str:
    """ТЗ 4.7: https://t.me/<bot>?start=qr_<TOKEN>"""
    return f"https://t.me/{bot_username}?start=qr_{token}"


def parse_qr_payload(payload: str) -> str | None:
    """Достаёт токен из payload /start. Возвращает None, если это не QR."""
    text = (payload or "").strip()
    if not text.startswith("qr_"):
        return None
    token = text[3:].strip()
    return token or None


# ────────────────────── данные ──────────────────────


class RoutesCore:
    """Логика поверх хранилища.

    Хранилище передаётся снаружи (см. storage.py), поэтому ядро не знает,
    JSON это сейчас или SQLite потом — ТЗ 5 требует слой доступа к данным.
    """

    def __init__(self, store):
        self.store = store

    # ---------- каталог ----------

    def published_routes(self) -> list[dict]:
        """ТЗ 4.1: пользователям показываем только published."""
        items = [r for r in self.store.routes() if r.get("status") == "published"]
        items.sort(key=lambda r: (int(r.get("order") or 9999), str(r.get("route_id"))))
        return items

    def route(self, route_id: str) -> dict | None:
        return self.store.route(route_id)

    def points(self, route_id: str, *, mandatory_only: bool = False) -> list[dict]:
        pts = self.store.points(route_id)
        if mandatory_only:
            pts = [p for p in pts if p.get("mandatory", True)]
        pts.sort(key=lambda p: int(p.get("order") or 0))
        return pts

    def point(self, route_id: str, point_id: str) -> dict | None:
        for p in self.store.points(route_id):
            if p.get("point_id") == point_id:
                return p
        return None

    # ---------- прогресс ----------

    def progress(self, user_id: int, route_id: str) -> dict:
        """Статус пользователя по маршруту. Считается по уникальным точкам."""
        total = len(self.points(route_id, mandatory_only=True))
        visited = self.store.visited_point_ids(user_id, route_id)
        visited_mandatory = {p.get("point_id") for p in self.points(route_id, mandatory_only=True)}
        done = len(visited & visited_mandatory)
        percent = int(round(done / total * 100)) if total else 0
        if done == 0:
            status = "not_started"
        elif done >= total:
            status = "completed"
        else:
            status = "in_progress"
        return {
            "route_id": route_id,
            "points_total": total,
            "points_visited": done,
            "progress_percent": percent,
            "status": status,
        }

    def start_route(self, user_id: int, route_id: str) -> dict:
        """Отметка «начал маршрут». XP даётся один раз за маршрут.

        Флаг старта живёт в прогрессе, а не в статусе: статус меняется
        после первой точки, и по нему повторно начислить было бы легко.
        """
        if not self.store.has_started(user_id, route_id):
            self.store.start_progress(user_id, route_id)
            self.store.add_xp_log(user_id, route_id, None, "ROUTE_START", XP_START_ROUTE)
        return self.progress(user_id, route_id)

    # ---------- GPS check-in ----------

    def checkin_gps(self, user_id: int, username: str, route_id: str,
                    point_id: str, lat: float, lon: float,
                    accuracy_m: float | None = None) -> dict:
        """ТЗ 4.3: полный путь проверки с записью результата.

        Возвращает dict с полями ok, reason, distance_m, xp, progress.
        Любая ошибка — отказ, но попытка сохраняется в журнал.
        """
        route = self.route(route_id)
        if not route or route.get("status") != "published":
            return self._reject(user_id, username, route_id, point_id, lat, lon,
                                accuracy_m, "route_not_found")
        point = self.point(route_id, point_id)
        if not point:
            return self._reject(user_id, username, route_id, point_id, lat, lon,
                                accuracy_m, "point_not_found")
        try:
            p_lat = float(point["lat"])
            p_lon = float(point["lon"])
        except (KeyError, TypeError, ValueError):
            return self._reject(user_id, username, route_id, point_id, lat, lon,
                                accuracy_m, "point_broken")
        radius = float(point.get("radius_m") or 100)

        distance = haversine(lat, lon, p_lat, p_lon)
        if distance > radius:
            res = self._reject(user_id, username, route_id, point_id, lat, lon,
                               accuracy_m, "out_of_radius", distance)
            res["distance_m"] = round(distance, 1)
            res["radius_m"] = radius
            return res

        points_total = len(self.points(route_id))
        already = point_id in self.store.visited_point_ids(user_id, route_id)
        # Сначала записываем, потом начисляем: ТЗ 7 требует, чтобы ошибка
        # сохранения не приводила к XP.
        self.store.add_checkin(user_id, username, route_id, point_id, "gps",
                               lat, lon, distance, "accepted")
        gained = 0
        if not already:
            self.store.mark_point_visited(user_id, route_id, point_id)
            gained = self.store.grant_xp(user_id, route_id, point_id,
                                        "ROUTE_CHECKIN_SUCCESS",
                                        xp_for_point(route, points_total), DAILY_XP_CAP)
        pr = self.progress(user_id, route_id)
        if pr["status"] == "completed" and not self.store.route_completed_awarded(user_id, route_id):
            gained += self.store.grant_xp(user_id, route_id, None,
                                          "ROUTE_COMPLETED", XP_ROUTE_DONE, DAILY_XP_CAP)
            self.store.mark_route_completed(user_id, route_id)
        return {
            "ok": True,
            "reason": "accepted",
            "distance_m": round(distance, 1),
            "radius_m": radius,
            "already": already,
            "xp": gained,
            "progress": pr,
        }

    def checkin_qr(self, user_id: int, username: str, token: str) -> dict:
        """ТЗ 4.7: QR должен существовать, быть активным и не повторяться."""
        qr = self.store.qr_by_token(token)
        if not qr:
            return {"ok": False, "reason": "unknown_token", "xp": 0}
        if qr.get("status") != "active":
            return {"ok": False, "reason": "disabled_token", "xp": 0}
        route_id, point_id = qr["route_id"], qr["point_id"]
        points_total = len(self.points(route_id))
        route = self.route(route_id) or {}
        already = point_id in self.store.visited_point_ids(user_id, route_id)
        self.store.add_checkin(user_id, username, route_id, point_id, "qr",
                               None, None, None, "accepted")
        gained = 0
        if not already:
            self.store.mark_point_visited(user_id, route_id, point_id)
            gained = self.store.grant_xp(user_id, route_id, point_id,
                                        "ROUTE_CHECKIN_SUCCESS",
                                        xp_for_point(route, points_total) + XP_QR_BONUS,
                                        DAILY_XP_CAP)
        pr = self.progress(user_id, route_id)
        if pr["status"] == "completed" and not self.store.route_completed_awarded(user_id, route_id):
            gained += self.store.grant_xp(user_id, route_id, None,
                                          "ROUTE_COMPLETED", XP_ROUTE_DONE, DAILY_XP_CAP)
            self.store.mark_route_completed(user_id, route_id)
        return {"ok": True, "reason": "accepted", "already": already,
                "xp": gained, "progress": pr,
                "route_id": route_id, "point_id": point_id}

    def _reject(self, user_id, username, route_id, point_id, lat, lon,
                accuracy_m, reason: str, distance: float | None = None) -> dict:
        self.store.add_checkin(user_id, username, route_id, point_id, "gps",
                               lat, lon, distance, "rejected", reason=reason)
        return {"ok": False, "reason": reason, "xp": 0}

    # ---------- пользовательский контент ----------

    def submit_contribution(self, user_id: int, username: str, route_id: str,
                            point_id: str | None, kind: str, text: str = "",
                            file_id: str = "") -> dict:
        """ТЗ 4.4: материал создаётся со статусом pending и не виден публично."""
        if kind not in ("photo", "note", "condition", "correction"):
            return {"ok": False, "reason": "bad_type"}
        cid = self.store.add_contribution(user_id, username, route_id, point_id,
                                          kind, text, file_id)
        return {"ok": True, "contribution_id": cid, "status": "pending"}

    def approve_contribution(self, cid: str, moderator_id: int) -> dict:
        """Одобрение даёт автору XP пропорционально его вкладу.

        ТЗ: материал не виден до одобрения, значит и XP — только после.
        Отклонение XP не даёт, но попытка остаётся в журнале.
        """
        item = self.store.contribution(cid)
        if not item:
            return {"ok": False, "xp": 0}
        if item.get("status") != "pending":
            return {"ok": False, "xp": 0, "reason": "already_decided"}
        ok = self.store.set_contribution_status(cid, "approved", moderator_id)
        if not ok:
            return {"ok": False, "xp": 0}
        amount = xp_for_contribution(item.get("type", ""))
        gained = self.store.grant_xp(item["user_id"], item.get("route_id") or "",
                                     item.get("point_id"), "ROUTE_CONTRIBUTION_APPROVED",
                                     amount, DAILY_XP_CAP)
        return {"ok": True, "xp": gained, "user_id": item["user_id"]}

    def reject_contribution(self, cid: str, moderator_id: int) -> dict:
        ok = self.store.set_contribution_status(cid, "rejected", moderator_id)
        return {"ok": ok}

    def public_contributions(self, route_id: str, point_id: str | None = None) -> list[dict]:
        """ТЗ 4.4: публично показываем только approved."""
        items = [c for c in self.store.contributions(route_id)
                 if c.get("status") == "approved"]
        if point_id:
            items = [c for c in items if c.get("point_id") == point_id]
        return items

    def pending_contributions(self) -> list[dict]:
        return [c for c in self.store.all_contributions() if c.get("status") == "pending"]
