# -*- coding: utf-8 -*-
"""Обслуживание таблицы «Sevastopol AI База.xlsx».

Приводит базу в порядок, не теряя данные: создаёт копию-бэкап, склеивает
дубликаты (одно заведение в разных районах), достраивает категории там,
где строка осталась без неё, вычищает пустые строки-хвосты.

Запуск:
    python tools/clean_base.py            # показать, что будет сделано
    python tools/clean_base.py --apply    # сделать и сохранить бэкап

Бэкап: «Sevastopol AI База.backup-YYYYMMDD-HHMM.xlsx» рядом с файлом.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

import openpyxl

BASE = Path("Sevastopol AI База.xlsx")
SHEETS = ["Где поесть", "Локации", "События", "Маршруты"]


def norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def header_index(ws) -> dict[str, int]:
    return {norm(c.value): i for i, c in enumerate(ws[1]) if c.value}


def last_data_row(ws) -> int:
    last = 1
    for i, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if any(v not in (None, "") for v in row):
            last = i
    return last


def merge_duplicates(ws, name_col: int) -> tuple[list[str], int]:
    """Склеивает строки с одинаковым названием: одна строка — одно место.

    Координаты и адрес остаются первыми (у основного филиала),
    во «Адрес» дописывается перечень остальных точек.
    Склеенные строки удаляются.
    """
    hdr = header_index(ws)
    addr_col = hdr.get("адрес")
    news_col = next((hdr[k] for k in hdr if k.startswith("ссылк") and "фото" in k), None)

    groups: dict[str, list[int]] = {}
    for i in range(2, last_data_row(ws) + 1):
        value = ws.cell(row=i, column=name_col + 1).value
        key = norm(value)
        if not key:
            continue
        groups.setdefault(key, []).append(i)

    duplicates = {k: v for k, v in groups.items() if len(v) > 1}
    if not duplicates:
        return [], 0

    report = []
    to_delete: list[int] = []
    for key, rows in duplicates.items():
        keep, extra = rows[0], rows[1:]
        name = ws.cell(row=keep, column=name_col + 1).value
        report.append(f"«{name}»: {len(rows)} строки -> 1 (стр. {keep})")
        to_delete.extend(extra)

        if addr_col is not None:
            branches = []
            for r in rows:
                a = str(ws.cell(row=r, column=addr_col + 1).value or "").strip()
                if a and a not in branches:
                    branches.append(a)
            if len(branches) > 1:
                ws.cell(row=keep, column=addr_col + 1).value = " · ".join(branches)

        if news_col is not None:
            for r in rows[1:]:
                extra_photo = ws.cell(row=r, column=news_col + 1).value
                if extra_photo and not ws.cell(row=keep, column=news_col + 1).value:
                    ws.cell(row=keep, column=news_col + 1).value = extra_photo

    for row_index in sorted(set(to_delete), reverse=True):
        ws.delete_rows(row_index, 1)
    return report, len(set(to_delete))


def fill_category(ws) -> list[str]:
    """Достраивает категорию сверху вниз там, где она потерялась."""
    fixed = []
    current = ""
    for i in range(2, last_data_row(ws) + 1):
        cat = ws.cell(row=i, column=1).value
        name = ws.cell(row=i, column=3).value if ws.title == "Где поесть" else ws.cell(row=i, column=2).value
        if cat:
            current = cat
        elif name and current:
            ws.cell(row=i, column=1).value = current
            fixed.append(f"стр. {i}: «{str(name)[:28]}» -> {current}")
    return fixed


def trim_empty_tail(ws) -> int:
    """Удаляет пустые строки в конце листа (Excel насчитывает до 1000)."""
    last = last_data_row(ws)
    if ws.max_row > last:
        removed = ws.max_row - last
        ws.delete_rows(last + 1, removed)
        return removed
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="сохранить изменения (по умолчанию только показать)")
    args = parser.parse_args()

    if not BASE.exists():
        print(f"Нет файла {BASE}")
        return 1

    wb = openpyxl.load_workbook(BASE)
    changed = False

    for sheet in SHEETS:
        if sheet not in wb.sheetnames:
            print(f"— листа «{sheet}» нет, пропускаю")
            continue
        ws = wb[sheet]
        print(f"\n=== {sheet} ===")

        name_col = 2 if sheet == "Где поесть" else 1
        merged, deleted = merge_duplicates(ws, name_col)
        for line in merged:
            print("  дубль:", line)
        if deleted:
            changed = True
            print(f"  удалено лишних строк: {deleted}")

        for line in fill_category(ws):
            print("  категория:", line)
            changed = True

        tail = trim_empty_tail(ws)
        if tail:
            changed = True
            print(f"  очищено пустых строк в конце: {tail}")

        rows = last_data_row(ws) - 1
        print(f"  осталось строк с данными: {rows}")

    if not changed:
        print("\nБаза уже в порядке — менять нечего.")
        return 0

    if not args.apply:
        print("\nЭто был пробный прогон. Чтобы применить: python tools/clean_base.py --apply")
        return 0

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    backup = BASE.with_name(f"Sevastopol AI База.backup-{stamp}.xlsx")
    shutil.copy2(BASE, backup)
    wb.save(BASE)
    print(f"\nГотово. Бэкап: {backup.name}")
    print("Загрузи новый файл в Google Sheets вместо старого (Файл → Импорт → Заменить лист).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
