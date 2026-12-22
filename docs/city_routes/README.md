# Sevastopol AI · City Routes 2.0

## Что находится здесь

- `route_store.py` — SQLite слой durable storage (check-ins, progress, XP ledger, contributions, QR tokens, analytics).
- `route_core.py` — pure core (Haversine, spreadsheet row parsing, mandatory-point progress and QR parsing).
- `sevastopolaibot.py` — интеграция в существующий primary bot: каталог, point view, GPS/QR flow, user contributions and moderation callbacks.
- `tools/prepare_routes20_workbook.py` — подготовка отдельной XLSX-копии с расширенными редакционными колонками и schema tabs; не редактирует исходник и не загружает Google Sheet.
- `docs/МАРШРУТЫ-ТОЧКИ.md` — пошаговая работа редактора и администратора.

`citycode_clone/` остаётся отдельным TEST-ботом. Этот релиз — для корневого основного бота и сохраняет существующий `install.sh` deployment contract. Основные разделы еды, локаций и событий не переписаны.

## Быстрый запуск локальных проверок

```bash
python -m py_compile sevastopolaibot.py route_core.py route_store.py
python tests/test_routes_core.py
python -m unittest discover -s tests -p 'test_route_store.py' -v
```

## Подготовка копии XLSX

```bash
python tools/prepare_routes20_workbook.py "Sevastopol AI База.xlsx" \
  --out "Sevastopol AI База_CITY_ROUTES_2.0.xlsx"
```

Нужен `openpyxl` из `requirements.txt`. Скрипт сохраняет исходник, проверяет первые семь колонок `Маршруты`, создаёт постоянные ID один раз, помечает старые строки как `published` для обратной совместимости и создаёт пустые schema tabs. Просмотрите копию, вручную заполните RoutePoints и только затем импортируйте/загрузите её в рабочую таблицу владельцем. Секреты и пользовательские данные в копию не экспортируются.

ID для нового маршрута генерируется из пары «Категория + Название» только на подготовительном этапе; после создания считается постоянным и его нельзя менять при переименовании. При дубликатах скрипт прерывается, чтобы редакция назначила уникальные ID вручную.

## Данные и бэкапы

`ROUTE_DB_FILE` переопределяет путь. По умолчанию SQLite создаётся рядом с `STATE_FILE`; systemd installer задаёт `/var/lib/sevastopol-ai-bot/route_data.sqlite3`, Docker хранит её в `/data/route_data.sqlite3`. Эти пути переживают замену кода и должны входить в штатный backup. Не удаляйте SQLite при деплое. Старый JSON-прогресс остаётся читаемым, пока накопленная история постепенно зеркалируется в новую БД.

Никаких production Google Sheets, секретов, production данных или server services в этой рабочей копии не меняли. Подготовка workbook — локальный файл. До отдельно одобренного rollout нужен владелец, который проверит копию и перенесёт её в Google Sheets.
