"""Проверка базы мест: пустые строки, дубли, закрытые места.

Идея простая: таблица — это живой список. Кто-то уехал, кого-то снесли,
где-то забыли адрес. Модуль находит такие записи и показывает владельцу
списком, чтобы тот одной кнопкой отправил место в архив.

Архив лежит в bot_state.json в разделе "db_archive":
    {"Название из таблицы": {"reason": "закрыто", "date": "2026-12-04"}}

Бот читает этот раздел и такие строки просто не показывает людям.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone

MSK = timezone.utc


def _text(value) -> str:
    if value is None:
        return ""
    s = str(value).strip()
    return "" if s.lower() in ("nan", "none", "nat", "null") else s


def _norm(name: str) -> str:
    """Нормализует название: «Кофе в Окнах» и «кофе в окнах » -> одно и то же."""
    s = unicodedata.normalize("NFKC", _text(name)).lower()
    s = s.replace("ё", "е")
    s = re.sub(r"[«»\"'`]", "", s)
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _archive_key(sheet: str, name: str) -> str:
    return f"{sheet}::{_norm(name)}"


def make_archive(sheet: str, name: str, reason: str = "закрыто") -> dict:
    return {
        "sheet": sheet,
        "name": _text(name),
        "reason": reason,
        "date": datetime.now(MSK).strftime("%Y-%m-%d"),
    }


def is_archived(archive: dict, sheet: str, row: dict) -> bool:
    """Строка в архиве? Смотрим по названию, если название пустое — по адресу."""
    if not archive:
        return False
    name = _text(row.get("Название"))
    if name:
        return _archive_key(sheet, name) in archive
    address = _text(row.get("Адрес") or row.get("Ориентир") or row.get("Место"))
    if address:
        return _archive_key(sheet, address) in archive
    return False


def filter_rows(rows: list[dict], sheet: str, archive: dict) -> list[dict]:
    """Убирает из выдачи всё, что в архиве."""
    return [r for r in rows if not is_archived(archive, sheet, r)]


# ────────────────────── проверка таблицы ──────────────────────

def _row_label(sheet: str, row: dict, index: int) -> str:
    name = _text(row.get("Название"))
    if name:
        return name
    address = _text(row.get("Адрес") or row.get("Ориентир") or row.get("Место"))
    if address:
        return f"(без названия) {address}"
    return f"строка {index + 2}"


def audit_table(sheet: str, rows: list[dict], archive: dict | None = None) -> dict:
    """Ищет проблемы в одном листе.

    Возвращает:
        empty       — пустые строки (нет названия и нет адреса)
        no_address  — есть название, но негде искать (нет координат и адреса)
        no_photo    — нет фотографии
        duplicates  — повторы одного и того же места
        archived    — уже убранные из выдачи
    """
    archive = archive or {}
    empty: list[dict] = []
    no_address: list[dict] = []
    no_photo: list[dict] = []
    duplicates: list[dict] = []
    archived_rows: list[dict] = []
    seen: dict[str, dict] = {}

    for i, row in enumerate(rows or []):
        if not isinstance(row, dict):
            continue
        name = _text(row.get("Название"))
        address = _text(row.get("Адрес") or row.get("Ориентир") or row.get("Место"))
        coords = _text(row.get("Координаты"))
        photo = _text(row.get("Ссылка на фото"))

        if not name and not address:
            empty.append({"label": _row_label(sheet, row, i), "index": i})
            continue

        if is_archived(archive, sheet, row):
            archived_rows.append({"label": _row_label(sheet, row, i), "index": i})
            continue

        if not coords and not address:
            no_address.append({"label": _row_label(sheet, row, i), "index": i})

        if not photo:
            no_photo.append({"label": _row_label(sheet, row, i), "index": i})

        key = _norm(name) if name else _norm(f"{address}|{_text(row.get('Категория'))}")
        if not key:
            continue
        if sheet == "Где поесть":
            # Сеть кофеен — это не дубль, у неё разные адреса.
            key = f"{key}|{_norm(address)}"
        if key in seen:
            duplicates.append({"label": _row_label(sheet, row, i), "index": i,
                               "same_as": seen[key]["label"]})
        else:
            seen[key] = {"label": _row_label(sheet, row, i), "index": i}

    total = len([r for r in (rows or []) if isinstance(r, dict)])
    return {
        "sheet": sheet,
        "total": total,
        "empty": empty,
        "no_address": no_address,
        "no_photo": no_photo,
        "duplicates": duplicates,
        "archived": archived_rows,
    }


def audit_all(sheets: dict[str, list[dict]], archive: dict | None = None) -> dict:
    """Проверяет все листы разом и считает общую картину."""
    reports = {name: audit_table(name, rows, archive) for name, rows in (sheets or {}).items()}
    total = sum(r["total"] for r in reports.values())
    problems = sum(
        len(r["empty"]) + len(r["no_address"]) + len(r["duplicates"])
        for r in reports.values()
    )
    filled = 0
    for r in reports.values():
        filled += r["total"] - len(r["empty"]) - len(r["archived"])
    return {
        "reports": reports,
        "total": total,
        "alive": filled,
        "problems": problems,
        "archived": sum(len(r["archived"]) for r in reports.values()),
    }


def format_audit(report: dict, limit: int = 6) -> str:
    """Короткий отчёт владельцу человеческим языком."""
    lines = ["🧹 <b>Проверка базы</b>", ""]
    lines.append(
        f"Всего строк: <b>{report['total']}</b>, "
        f"в работе: <b>{report['alive']}</b>, "
        f"в архиве: <b>{report['archived']}</b>"
    )
    lines.append("")

    for sheet, r in report["reports"].items():
        bad = len(r["empty"]) + len(r["no_address"]) + len(r["duplicates"])
        if not bad and not r["archived"]:
            continue
        lines.append(f"<b>{sheet}</b> — {r['total']} строк, проблем: {bad}")
        if r["empty"]:
            lines.append(f"  ⬜ пустых строк: {len(r['empty'])}")
        if r["duplicates"]:
            lines.append(f"  ♻️ повторов: {len(r['duplicates'])}")
            for d in r["duplicates"][:limit]:
                lines.append(f"     • {d['label']} = {d['same_as']}")
        if r["no_address"]:
            lines.append(f"  📍 без адреса и координат: {len(r['no_address'])}")
            for d in r["no_address"][:limit]:
                lines.append(f"     • {d['label']}")
        if r["archived"]:
            lines.append(f"  🗄 в архиве: {len(r['archived'])}")
        lines.append("")

    if report["problems"] == 0:
        lines.append("✅ Явных проблем нет, база чистая.")
    else:
        lines.append(
            f"Всего проблем: <b>{report['problems']}</b>.\n"
            "Убрать место из выдачи: /archive Название\n"
            "Вернуть обратно: /unarchive Название"
        )
    return "\n".join(lines).strip()


def format_archived(archive: dict, limit: int = 30) -> str:
    if not archive:
        return "🗄 Архив пуст — из выдачи ничего не убрано."
    lines = [f"🗄 <b>В архиве {len(archive)} мест</b>", ""]
    for key, meta in list(archive.items())[:limit]:
        name = meta.get("name") or key
        reason = meta.get("reason") or "закрыто"
        date = meta.get("date") or ""
        lines.append(f"• {name} — {reason} {date}".strip())
    if len(archive) > limit:
        lines.append(f"\n…и ещё {len(archive) - limit}")
    lines.append("\nВернуть: /unarchive Название")
    return "\n".join(lines)


def find_in_sheets(sheets: dict[str, list[dict]], query: str) -> list[tuple[str, dict]]:
    """Ищет строки по части названия во всех листах."""
    q = _norm(query)
    if not q:
        return []
    found: list[tuple[str, dict]] = []
    for sheet, rows in (sheets or {}).items():
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            name = _text(row.get("Название"))
            if q and q in _norm(name):
                found.append((sheet, row))
    return found


def archive_add(archive: dict, sheet: str, name: str, reason: str = "закрыто") -> dict:
    entry = make_archive(sheet, name, reason)
    archive[_archive_key(sheet, name)] = entry
    return archive


def archive_remove(archive: dict, query: str) -> int:
    """Убирает из архива всё, где встречается название. Возвращает сколько убрал."""
    q = _norm(query)
    if not q:
        return 0
    doomed = [k for k, meta in archive.items()
              if q in _norm(meta.get("name") or k) or q in k]
    for k in doomed:
        archive.pop(k, None)
    return len(doomed)
