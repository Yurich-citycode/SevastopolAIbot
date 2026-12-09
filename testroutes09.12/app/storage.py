# -*- coding: utf-8 -*-
"""Слой данных для City Routes 2.0.

Сейчас — один JSON-файл: просто, видно глазами, легко ломать в песочнице.
Когда поедем в бой — меняем только этот файл на SQLite, ядро не трогаем
(ТЗ 5: «предусмотреть слой доступа к данным»).
"""

from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

# База всегда рядом с папкой проекта, а не «где запустили».
# Иначе из Colab или cron файл уедет в случайную директорию.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ.get("TEST_DB") or (PROJECT_ROOT / "test_db.json")).resolve()


def now_iso() -> str:
    """Время в ISO. Своя копия — чтобы не тянуть routes20 и не плодить циклы."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _empty() -> dict:
    return {
        "routes": {},        # route_id -> {route_id, title, status, ...}
        "points": {},        # route_id -> [ {point_id, order, title, lat, lon, radius_m, mandatory} ]
        "checkins": [],      # все попытки, включая rejected
        "progress": {},      # "user_id:route_id" -> {started_at, points:[...], completed_awarded}
        "xp_log": [],        # неизменяемый журнал
        "contributions": {},  # contribution_id -> {...}
        "qr": {},            # token -> {route_id, point_id, status, created_at}
        "seq": {"contribution": 0},
    }


class JsonStore:
    """Хранилище в JSON. Методы — только то, что нужно ядру."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path or DB_PATH)
        self.data = self._load()

    # ---------- файл ----------

    def _load(self) -> dict:
        if self.path.exists():
            try:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
                base = _empty()
                base.update(data)
                return base
            except Exception:
                return _empty()
        return _empty()

    def save(self) -> None:
        tmp = str(self.path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def reset(self) -> None:
        self.data = _empty()
        self.save()

    # ---------- маршруты ----------

    def routes(self) -> list[dict]:
        return list(self.data["routes"].values())

    def route(self, route_id: str) -> dict | None:
        return self.data["routes"].get(route_id)

    def upsert_route(self, route: dict) -> None:
        self.data["routes"][route["route_id"]] = route
        self.save()

    # ---------- точки ----------

    def points(self, route_id: str) -> list[dict]:
        return list(self.data["points"].get(route_id) or [])

    def upsert_point(self, route_id: str, point: dict) -> None:
        bucket = self.data["points"].setdefault(route_id, [])
        for i, existing in enumerate(bucket):
            if existing.get("point_id") == point["point_id"]:
                bucket[i] = point
                self.save()
                return
        bucket.append(point)
        self.save()

    # ---------- check-in ----------

    def add_checkin(self, user_id: int, username: str, route_id: str,
                    point_id: str | None, method: str, lat, lon,
                    distance, status: str, reason: str = "") -> None:
        from routes20 import now_iso
        self.data["checkins"].append({
            "checkin_id": secrets.token_hex(6),
            "ts": now_iso(),
            "user_id": int(user_id),
            "username": username or "",
            "route_id": route_id,
            "point_id": point_id,
            "method": method,
            "lat": lat,
            "lon": lon,
            "distance_m": round(distance, 1) if isinstance(distance, (int, float)) else None,
            "status": status,
            "reason": reason,
        })
        self.save()

    def visited_point_ids(self, user_id: int, route_id: str) -> set[str]:
        key = f"{int(user_id)}:{route_id}"
        pr = self.data["progress"].get(key) or {}
        return set(pr.get("points") or [])

    # ---------- прогресс ----------

    def _pr(self, user_id: int, route_id: str) -> dict:
        key = f"{int(user_id)}:{route_id}"
        return self.data["progress"].setdefault(key, {
            "user_id": int(user_id), "route_id": route_id,
            "started_at": None, "points": [], "completed_awarded": False,
        })

    def start_progress(self, user_id: int, route_id: str) -> None:
        from routes20 import now_iso
        pr = self._pr(user_id, route_id)
        if not pr.get("started_at"):
            pr["started_at"] = now_iso()
            self.save()

    def has_started(self, user_id: int, route_id: str) -> bool:
        return bool(self._pr(user_id, route_id).get("started_at"))

    def mark_point_visited(self, user_id: int, route_id: str, point_id: str) -> None:
        pr = self._pr(user_id, route_id)
        if point_id not in pr["points"]:
            pr["points"].append(point_id)
            self.save()

    def route_completed_awarded(self, user_id: int, route_id: str) -> bool:
        return bool(self._pr(user_id, route_id).get("completed_awarded"))

    def mark_route_completed(self, user_id: int, route_id: str) -> None:
        from routes20 import now_iso
        pr = self._pr(user_id, route_id)
        pr["completed_awarded"] = True
        pr["completed_at"] = now_iso()
        self.save()

    def progress_rows(self) -> list[dict]:
        return list(self.data["progress"].values())

    # ---------- XP ----------

    def add_xp_log(self, user_id: int, route_id: str | None, point_id: str | None,
                   event: str, amount: int) -> int:
        """ТЗ 3.6: неизменяемый журнал. Исправления — отдельными событиями."""
        from routes20 import now_iso
        if amount <= 0:
            return 0
        self.data["xp_log"].append({
            "xp_event_id": secrets.token_hex(6),
            "ts": now_iso(),
            "user_id": int(user_id),
            "route_id": route_id,
            "point_id": point_id,
            "event": event,
            "xp": amount,
        })
        self.save()
        return int(amount)

    def grant_xp(self, user_id: int, route_id: str | None, point_id: str | None,
                 event: str, amount: int, daily_cap: int | None = None) -> int:
        """Начисление с дневным капом: защита от накрутки.

        Кап считается по сегодняшним записям журнала, поэтому переживает
        перезапуск и не зависит от памяти процесса.
        """
        if amount <= 0:
            return 0
        if daily_cap:
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            spent = sum(int(e.get("xp") or 0) for e in self.data["xp_log"]
                        if int(e.get("user_id") or 0) == int(user_id)
                        and str(e.get("ts") or "").startswith(today))
            left = max(0, daily_cap - spent)
            amount = min(int(amount), left)
            if amount <= 0:
                return 0
        return self.add_xp_log(user_id, route_id, point_id, event, amount)

    def xp_today(self, user_id: int) -> int:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return sum(int(e.get("xp") or 0) for e in self.data["xp_log"]
                   if int(e.get("user_id") or 0) == int(user_id)
                   and str(e.get("ts") or "").startswith(today))

    def user_xp(self, user_id: int) -> int:
        return sum(int(e.get("xp") or 0) for e in self.data["xp_log"]
                   if int(e.get("user_id") or 0) == int(user_id))

    def xp_log(self) -> list[dict]:
        return list(self.data["xp_log"])

    # ---------- пользовательский контент ----------

    def add_contribution(self, user_id: int, username: str, route_id: str,
                         point_id: str | None, kind: str, text: str,
                         file_id: str) -> str:
        from routes20 import now_iso
        self.data["seq"]["contribution"] += 1
        cid = f"C{self.data['seq']['contribution']:04d}"
        self.data["contributions"][cid] = {
            "contribution_id": cid,
            "created_at": now_iso(),
            "user_id": int(user_id),
            "username": username or "",
            "route_id": route_id,
            "point_id": point_id,
            "type": kind,
            "text": text,
            "file_id": file_id,
            "status": "pending",
            "moderator_id": None,
        }
        self.save()
        return cid

    def contribution(self, cid: str) -> dict | None:
        return self.data["contributions"].get(cid)

    def set_contribution_status(self, cid: str, status: str, moderator_id: int) -> bool:
        item = self.data["contributions"].get(cid)
        if not item:
            return False
        item["status"] = status
        item["moderator_id"] = int(moderator_id)
        self.save()
        return True

    def contributions(self, route_id: str) -> list[dict]:
        return [c for c in self.data["contributions"].values()
                if c.get("route_id") == route_id]

    def all_contributions(self) -> list[dict]:
        return list(self.data["contributions"].values())

    # ---------- QR ----------

    def add_qr(self, token: str, route_id: str, point_id: str) -> None:
        from routes20 import now_iso
        self.data["qr"][token] = {
            "token": token, "route_id": route_id, "point_id": point_id,
            "status": "active", "created_at": now_iso(),
        }
        self.save()

    def qr_by_token(self, token: str) -> dict | None:
        return self.data["qr"].get(token)

    def disable_qr(self, token: str) -> bool:
        item = self.data["qr"].get(token)
        if not item:
            return False
        item["status"] = "disabled"
        self.save()
        return True
