# -*- coding: utf-8 -*-
"""Связь с Google Таблицей: читаем маршруты и точки из xlsx.

Зачем нужно: редактор правит таблицу руками, а бот просто читает её.
Ни одна строка кода не меняется, когда появляется новый маршрут.

Важно: в песочнице это ТОЛЬКО ЧТЕНИЕ. Бот никогда не пишет в таблицу —
паспорта и XP живут в своей базе. Так основную таблицу не сломать.

Формат листов — как в ТЗ (раздел 3):

  Маршруты:
    Route_ID | Название | Статус | Тип_передвижения | Сложность | Описание |
    Длина/Время | Категория | Порядок | Ссылка на фото | Ссылка на карту

  RoutePoints:
    Point_ID | Route_ID | Порядок | Название | Описание | Широта | Долгота |
    Радиус_Checkin_м | Обязательная_точка
"""

from __future__ import annotations

import csv
import io
from pathlib import Path


def _s(row: dict, *keys, default: str = "") -> str:
    """Достаёт значение по первому непустому ключу. Терпит пробелы и регистр."""
    lowered = {str(k).strip().lower(): v for k, v in row.items()}
    for key in keys:
        val = lowered.get(key.strip().lower())
        if val is None:
            continue
        text = str(val).strip()
        if text and text.lower() not in ("nan", "none", "nat"):
            return text
    return default


def _f(row: dict, *keys, default: float | None = None) -> float | None:
    raw = _s(row, *keys)
    if not raw:
        return default
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return default


def _bool(row: dict, *keys, default: bool = True) -> bool:
    raw = _s(row, *keys).lower()
    if not raw:
        return default
    return raw not in ("0", "нет", "no", "false", "ложь")


def _rows_from_xlsx(path: Path, sheet: str) -> list[dict]:
    """Читает лист xlsx. Без pandas — чтобы не тянуть тяжёлое в песочницу."""
    try:
        from openpyxl import load_workbook
    except ImportError:
        return []
    if not path.exists():
        return []
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet not in wb.sheetnames:
            return []
        ws = wb[sheet]
        rows = ws.iter_rows(values_only=True)
        try:
            header = [str(c).strip() if c is not None else "" for c in next(rows)]
        except StopIteration:
            return []
        out = []
        for values in rows:
            if not values or all(v is None for v in values):
                continue
            out.append({header[i]: values[i] for i in range(min(len(header), len(values)))})
        return out
    finally:
        wb.close()


def _rows_from_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_from_table(path: str | Path) -> tuple[list[dict], dict[str, list[dict]]]:
    """Возвращает (маршруты, {route_id: [точки]}).

    Понимает .xlsx с листами «Маршруты» и «RoutePoints»,
    а также .csv (полезно, когда таблица выгружена в Google Colab).
    """
    path = Path(path)
    if path.suffix.lower() == ".csv":
        route_rows = _rows_from_csv(path)
        point_rows = []
    else:
        route_rows = _rows_from_xlsx(path, "Маршруты")
        point_rows = _rows_from_xlsx(path, "RoutePoints")

    routes = []
    for r in route_rows:
        rid = _s(r, "Route_ID", "ID", "Код")
        title = _s(r, "Название", "Наименование")
        if not rid or not title:
            continue
        routes.append({
            "route_id": rid,
            "title": title,
            "status": (_s(r, "Статус", default="published") or "published").lower(),
            "move_type": _s(r, "Тип_передвижения", "Тип передвижения"),
            "difficulty": _s(r, "Сложность"),
            "description": _s(r, "Описание"),
            "length": _s(r, "Длина/Время", "Длина", "Время"),
            "category": _s(r, "Категория"),
            "order": int(_f(r, "Порядок", default=9999) or 9999),
            "photo": _s(r, "Ссылка на фото", "Обложка_URL"),
            "map_url": _s(r, "Ссылка на карту"),
            "start": _s(r, "Старт"),
            "finish": _s(r, "Финиш"),
            "season": _s(r, "Сезонность"),
            "author": _s(r, "Автор"),
            "xp_route": int(_f(r, "XP_за_маршрут", default=0) or 0),
        })

    points: dict[str, list[dict]] = {}
    for p in point_rows:
        pid = _s(p, "Point_ID", "ID")
        rid = _s(p, "Route_ID")
        title = _s(p, "Название")
        if not pid or not rid or not title:
            continue
        points.setdefault(rid, []).append({
            "point_id": pid,
            "route_id": rid,
            "order": int(_f(p, "Порядок", default=0) or 0),
            "title": title,
            "description": _s(p, "Описание"),
            "lat": _f(p, "Широта", "Latitude", "Lat"),
            "lon": _f(p, "Долгота", "Longitude", "Lon", "Lng"),
            "radius_m": int(_f(p, "Радиус_Checkin_м", "Радиус", default=100) or 100),
            "mandatory": _bool(p, "Обязательная_точка", default=True),
            "photo": _s(p, "Фото", "Ссылка на фото"),
        })
    return routes, points


def sync_to_store(store, table_path: str | Path) -> dict:
    """Заливает маршруты и точки из таблицы в базу бота.

    Идемпотентно: повторный вызов не плодит дубли, а обновляет записи.
    Возвращает сводку — что загружено, чтобы показать админу.
    """
    routes, points = load_from_table(table_path)
    for r in routes:
        store.upsert_route(r)
    for rid, pts in points.items():
        for p in pts:
            store.upsert_point(rid, p)
    missing_points = [r["route_id"] for r in routes if not points.get(r["route_id"])]
    broken_coords = [p["point_id"] for pts in points.values() for p in pts
                     if p.get("lat") is None or p.get("lon") is None]
    return {
        "routes": len(routes),
        "points": sum(len(v) for v in points.values()),
        "routes_without_points": missing_points,
        "points_without_coords": broken_coords,
    }
