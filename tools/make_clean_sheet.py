# -*- coding: utf-8 -*-
"""Собирает чистую, упорядоченную таблицу для Google Sheets.

Что делает:
  • оставляет только 4 рабочих листа (Где поесть, Локации, События, Маршруты)
    в правильном порядке — первым идёт «Где поесть», бот его читает как главный;
  • выкидывает пустые строки-хвосты (в Событиях их было 990);
  • убирает мёртвые листы: Passport, Analytics, People, Лист9 —
    бот их не читает (паспорта живут в bot_state.json на сервере);
  • добавляет лист «Инструкция» с правилами заполнения;
  • закрепляет шапку, включает фильтры, ставит выпадающие списки категорий;
  • проставляет ширину колонок и переносы текста.

Исходный файл НЕ меняется — результат пишется рядом отдельным файлом.

Запуск:
    python tools/make_clean_sheet.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

SRC = Path("Sevastopol AI База.xlsx")
DST = Path("Sevastopol AI База — чистая.xlsx")

# Порядок и правила: (лист, колонки в нужном порядке, словарь выпадающих списков)
# колонка -> список значений для выпадающего списка
CATEGORIES = {
    "Где поесть": ["Кофе", "Рестораны", "Кафе", "Пекарни", "Кондитерские", "Доставки"],
    "Локации": ["Пляжи", "Достопримечательности", "Музеи", "Прогулки",
                "Смотровые", "Hidden Gems", "Закаты"],
    "События": ["Концерты", "Выставки", "Фестивали", "Мастер-классы",
                "Вечеринки", "Винодельни", "Рестораны"],
    "Маршруты": ["Пешие", "Авто", "Велосипед", "Вода"],
}

# Ширина колонок по имени
WIDTHS = {
    "Категория": 18, "Подкатегория": 16, "Название": 30, "Описание": 60,
    "Адрес": 34, "Район": 18, "Координаты": 22, "Ссылка на фото": 30,
    "Вконтакте": 26, "Telegram": 24, "Instagram": 24, "Сайт": 24,
    "Телефон": 20, "Время работы": 30, "Меню Справочник": 20,
    "Ориентир": 30, "Дата": 14, "Место": 30, "Ссылка на афишу": 28,
    "Купить": 24, "Длина/Время": 18, "Сложность": 14,
    "Ссылка на карту": 28, "Фото": 28,
}

# Колонки, которые бот обязан видеть (порядок внутри листа сохраняем исходный)
KEEP_SHEETS = ["Где поесть", "Локации", "События", "Маршруты"]

HEADER_FILL = PatternFill("solid", fgColor="1F3B36")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
BORDER = Border(bottom=Side(style="thin", color="C9C2B4"))
WRAP = Alignment(wrap_text=True, vertical="top")


def _is_blank_column(ws, col: int, header_value) -> bool:
    """Колонка без названия и без данных — её не переносим."""
    if str(header_value or "").strip():
        return False
    for row in range(2, min(ws.max_row, 2000) + 1):
        v = ws.cell(row=row, column=col).value
        if v is not None and str(v).strip():
            return False
    return True


def sheet_rows(ws) -> tuple[list[str], list[list]]:
    """Шапка и содержательные строки. Пустые безымянные колонки выкидываются."""
    raw_header = [c.value for c in ws[1]]

    # обрезаем пустые колонки справа
    while raw_header and (raw_header[-1] is None or str(raw_header[-1]).strip() == ""):
        raw_header.pop()

    keep = []
    for i, h in enumerate(raw_header, 1):
        if _is_blank_column(ws, i, h):
            continue
        keep.append(i)

    header = [str(raw_header[i - 1]).strip() for i in keep]

    rows = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        values = []
        for i in keep:
            v = row[i - 1] if i - 1 < len(row) else None
            # служебные объекты формул не переносим
            if type(v).__name__ in ("ArrayFormula", "DataTableFormula"):
                v = None
            values.append(v)
        if any(v is not None and str(v).strip() for v in values):
            rows.append(values)
    return header, rows


def build_instruction_sheet(wb):
    ws = wb.create_sheet("Инструкция", 0)
    ws.column_dimensions["A"].width = 4
    ws.column_dimensions["B"].width = 100

    lines = [
        ("", ""),
        ("title", "Севастополь AI — рабочая таблица"),
        ("", ""),
        ("h", "Как пользоваться"),
        ("t", "• Данные живые: что здесь написано — то бот и показывает. Обновление раз в 10 минут."),
        ("t", "• Меняем только листы: Где поесть, Локации, События, Маршруты. Остальные не трогаем."),
        ("t", "• Заполняем только мы с Вадиком. Жители присылают идеи через кнопку «Предложить место»."),
        ("", ""),
        ("h", "Правила, которые реально влияют на вид бота"),
        ("t", "1. Категория — строго из выпадающего списка. Иначе место не появится в меню."),
        ("t", "2. Сеть = много строк, по одной на точку (у Т.Д. 29 адресов — это 29 строк)."),
        ("t", "   Повтор — только когда совпадают и название, и адрес."),
        ("t", "3. Фото — прямая ссылка на картинку (.jpg / .png / ...XXXL), не страница заведения."),
        ("t", "4. Координаты — формат «44.604957, 33.528082» (через запятую, точка в дробях)."),
        ("t", "5. Время работы — одной строкой: «Пн–Пт 7:30–20:00 · Сб–Вс 8:30–20:00»."),
        ("t", "6. Дата события — строго ДД.ММ.ГГГГ, например 12.12.2026."),
        ("t", "7. Прошедшие события удалять не нужно — бот их сам не показывает."),
        ("", ""),
        ("h", "Что где лежит"),
        ("t", "• Где поесть — заведения с адресами. 16 колонок, обязательны 8."),
        ("t", "• Локации — пляжи, музеи, смотровые, закаты."),
        ("t", "• События — афиша на ближайший месяц."),
        ("t", "• Маршруты — пешие, авто, вело, вода."),
        ("", ""),
        ("h", "Чего здесь нет и почему"),
        ("t", "• Паспорта, XP и уровни жителей — не в таблице, а в bot_state.json на сервере."),
        ("t", "• Аналитика (кто что нажимал) — тоже на сервере, смотрится командой /admin в боте."),
        ("t", "  Старые листы Passport / Analytics / People удалены: бот их никогда не читал,"),
        ("t", "  они только путали и хранили устаревшие копии."),
        ("", ""),
        ("h", "Проверка раз в неделю"),
        ("t", "Открой бот и напиши /check_base — он покажет пустые поля и настоящие повторы."),
        ("t", "/what_to_add — подскажет, чего в базе не хватает в первую очередь."),
    ]

    row = 1
    for kind, text in lines:
        cell = ws.cell(row=row, column=2, value=text)
        if kind == "title":
            cell.font = Font(size=20, bold=True, color="1F3B36")
        elif kind == "h":
            cell.font = Font(size=12, bold=True, color="B05236")
            row += 0
        else:
            cell.font = Font(size=10, color="333333")
        cell.alignment = Alignment(wrap_text=False, vertical="center")
        row += 1

    ws.sheet_view.showGridLines = False
    return ws


def main() -> int:
    if not SRC.exists():
        print(f"Нет файла: {SRC}")
        return 1

    src = openpyxl.load_workbook(SRC)
    out = openpyxl.Workbook()
    out.remove(out.active)

    build_instruction_sheet(out)

    report = []
    for name in KEEP_SHEETS:
        if name not in src.sheetnames:
            print(f"  ! листа «{name}» нет в исходнике, пропускаю")
            continue

        header, rows = sheet_rows(src[name])

        # «Меню Справочник» — отдельная тема, в карточках мест она не используется
        if name == "Где поесть" and "Меню Справочник" in header:
            drop = header.index("Меню Справочник")
            header = header[:drop] + header[drop + 1:]
            rows = [r[:drop] + r[drop + 1:] for r in rows]

        ws = out.create_sheet(name)

        for col, title in enumerate(header, 1):
            cell = ws.cell(row=1, column=col, value=title)
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
            ws.column_dimensions[get_column_letter(col)].width = WIDTHS.get(title, 22)

        for r, values in enumerate(rows, 2):
            for c, value in enumerate(values, 1):
                if value is None:
                    continue
                cell = ws.cell(row=r, column=c, value=value)
                cell.alignment = WRAP
                cell.border = BORDER

        ws.row_dimensions[1].height = 34
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(header))}{max(len(rows) + 1, 2)}"

        # выпадающий список категорий
        if name in CATEGORIES and header and header[0] == "Категория":
            dv = DataValidation(
                type="list",
                formula1='"' + ",".join(CATEGORIES[name]) + '"',
                allow_blank=True,
                showDropDown=False,
            )
            dv.error = "Выбери категорию из списка — иначе бот не покажет место в меню"
            dv.errorTitle = "Категория не из списка"
            ws.add_data_validation(dv)
            dv.add(f"A2:A{max(len(rows) + 200, 300)}")

        report.append((name, len(rows), len(header)))

    out.save(DST)

    print("\n=== Чистая таблица собрана ===\n")
    print(f"{'Лист':22} {'строк':>7} {'колонок':>9}")
    for name, rows, cols in report:
        print(f"{name:22} {rows:>7} {cols:>9}")
    print(f"\nФайл: {DST}")
    print("\nКак загрузить в Google Sheets:")
    print("  1. Открой свою таблицу -> Файл -> Импорт -> Загрузить")
    print("  2. Перетащи этот файл")
    print("  3. Тип импорта: «Заменить таблицу»")
    print("  4. Импорт данных")
    print("\nСтарые листы Passport / Analytics / People / Лист9 в новый файл не попали:")
    print("  бот их никогда не читал, а паспорта живут в bot_state.json на сервере.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
