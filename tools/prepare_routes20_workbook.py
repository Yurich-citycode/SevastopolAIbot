#!/usr/bin/env python3
"""Prepare a NON-DESTRUCTIVE City Routes 2.0 workbook copy.

The source is never overwritten. Existing route columns A:G and all existing
sheets are retained; new editorial columns and empty schema tabs are appended.
User event history remains in the bot's SQLite repository.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from openpyxl import load_workbook

ROUTE_HEADERS = [
    "Категория", "Название", "Длина/Время", "Сложность", "Описание",
    "Ссылка на фото", "Ссылка на карту",
]
ROUTE_EXTRA = [
    "Route_ID", "Статус", "Тип_передвижения", "Старт", "Финиш", "Сезонность",
    "Время_проверки", "Автор", "Источник", "XP_за_маршрут", "Порядок",
    "Обложка_URL", "Обновлено", "Предупреждения",
]
SHEETS = {
    "RoutePoints": ["Point_ID", "Route_ID", "Порядок", "Название", "Описание", "Широта", "Долгота", "Радиус_Checkin_м", "QR_Code_ID", "Обязательная_точка", "Фото_URL", "Статус"],
    "RouteCheckins": ["Checkin_ID", "Timestamp", "User_ID", "Username", "Route_ID", "Point_ID", "Method", "Latitude_User", "Longitude_User", "Distance_M", "Verified", "XP_Awarded", "Status"],
    "RouteContributions": ["Contribution_ID", "Created_At", "User_ID", "Username", "Route_ID", "Point_ID", "Type", "Text", "Telegram_File_ID", "Photo_URL", "Moderation_Status", "Moderator_ID", "Moderated_At", "Public"],
    "RouteProgress": ["User_ID", "Route_ID", "Started_At", "Completed_At", "Points_Total", "Points_Visited", "Progress_Percent", "Status", "XP_Total"],
    "RouteQR": ["QR_Code_ID", "Route_ID", "Point_ID", "Deep_Link", "Secret_Token", "Status", "Created_At", "Installed_At"],
    "XP_Log": ["XP_Event_ID", "User_ID", "Route_ID", "Point_ID", "Event_Type", "XP", "Created_At", "Source_ID"],
}


def clean(value) -> str:
    return " ".join(str(value or "").strip().split())


def route_id(category: str, title: str) -> str:
    # Deterministic for a one-time migration; once written, editors must keep it
    # even when title/category change. Duplicated names must be assigned manually.
    key = f"{clean(category).casefold()}\0{clean(title).casefold()}".encode("utf-8")
    return "R" + hashlib.sha256(key).hexdigest()[:10].upper()


def prepare(source: Path, destination: Path, *, force=False) -> None:
    source = source.resolve()
    destination = destination.resolve()
    if source == destination:
        raise ValueError("refusing to overwrite the source workbook")
    if not source.is_file():
        raise FileNotFoundError(source)
    if destination.exists() and not force:
        raise FileExistsError(f"{destination} exists; choose another --out or pass --force")

    wb = load_workbook(source)
    if "Маршруты" not in wb.sheetnames:
        raise ValueError("source workbook has no sheet named 'Маршруты'")
    ws = wb["Маршруты"]
    existing = [clean(ws.cell(row=1, column=i).value) for i in range(1, 8)]
    if existing != ROUTE_HEADERS:
        raise ValueError(f"Маршруты A:G must remain unchanged. Expected {ROUTE_HEADERS!r}; got {existing!r}")

    header_to_col = {clean(cell.value): cell.column for cell in ws[1] if clean(cell.value)}
    for name in ROUTE_EXTRA:
        if name not in header_to_col:
            col = ws.max_column + 1
            ws.cell(row=1, column=col, value=name)
            header_to_col[name] = col

    seen: dict[str, int] = {}
    for row in range(2, ws.max_row + 1):
        title = clean(ws.cell(row=row, column=2).value)
        if not title:
            continue
        id_cell = ws.cell(row=row, column=header_to_col["Route_ID"])
        rid = clean(id_cell.value) or route_id(clean(ws.cell(row=row, column=1).value), title)
        if rid in seen:
            raise ValueError(f"duplicate Route_ID {rid!r} at rows {seen[rid]} and {row}; assign unique permanent IDs")
        seen[rid] = row
        id_cell.value = rid
        status_cell = ws.cell(row=row, column=header_to_col["Статус"])
        if not clean(status_cell.value):
            status_cell.value = "published"  # preserves legacy public routes

    for name, headers in SHEETS.items():
        if name not in wb.sheetnames:
            tab = wb.create_sheet(name)
            tab.append(headers)
        else:
            tab = wb[name]
            current = [clean(tab.cell(row=1, column=i).value) for i in range(1, len(headers) + 1)]
            if any(current) and current != headers:
                raise ValueError(f"existing {name} tab has a different schema; migrate it manually, no cells changed in source")
            if not any(current):
                for col, header in enumerate(headers, 1):
                    tab.cell(row=1, column=col, value=header)

    destination.parent.mkdir(parents=True, exist_ok=True)
    wb.save(destination)
    print(f"Prepared copy: {destination}")
    print(f"Routes assigned/preserved: {len(seen)}")
    print("Original workbook unchanged. Review IDs/statuses before uploading the copy to Google Sheets.")
    print("RouteCheckins/RouteProgress/RouteContributions/RouteQR/XP_Log tabs are schema templates; runtime events are stored in SQLite.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, default=Path("Sevastopol AI База.xlsx"))
    parser.add_argument("--out", type=Path, help="Destination copy (default: <source>_CITY_ROUTES_2.0.xlsx)")
    parser.add_argument("--force", action="store_true", help="Replace only the destination copy, never the source")
    args = parser.parse_args()
    out = args.out or args.source.with_name(args.source.stem + "_CITY_ROUTES_2.0.xlsx")
    try:
        prepare(args.source, out, force=args.force)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
