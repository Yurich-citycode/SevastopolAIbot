# -*- coding: utf-8 -*-
"""Sevastopol AI Bot — телеграм-гид по Севастополю. Данные из Google Sheets, кэш в памяти."""

import asyncio
import hashlib
import html
import io
import json
import logging
import math
import os
import random
import time
import re
import sys
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import requests
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv

import alive_map
import card_art
import city_intel
import db_health
import events_hub
import route_core
import passport_rules as passport_rules
import citycode_core as cc
import citycode_ui as ccui

# ────────────────────── конфигурация ──────────────────────

BASE_DIR = Path(__file__).resolve().parent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_SPREADSHEET_ID = "1ye3K2PuppKgmRtKdS6RHJLw3xOPKpwRv"
# Таблица переезжала: старый ID ещё может лежать в .env на сервере (или у Вадика
# в Colab). Скачиваем по старому адресу — молча берём новый, чтобы база не
# оставалась пустой.
OLD_SPREADSHEET_IDS = {"1Pg6js5B9VvZ00c-VPW_QNK9cvY12hRgM", "1bVwYo6LzUhQlbxHPV2SMxdyVLFEPXySh"}
DEFAULT_NEWS_CHANNEL_URL = "https://t.me/Sevastopol_AI"
DEFAULT_SUGGEST_FORM_URL = "https://yurich-citycode.github.io/YuRichHUB/suggest.html"


def load_env() -> None:
    for candidate in (os.getenv("ENV_FILE"), BASE_DIR / ".env", Path.cwd() / ".env"):
        if candidate:
            load_dotenv(candidate)


def env_str(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


def env_int(name: str, default: int | None = None) -> int | None:
    raw = env_str(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("%s=%r не число — беру %s", name, raw, default)
        return default


def env_ids(name: str) -> list[int]:
    """Список Telegram ID через запятую или пробел. Мусор молча пропускаем."""
    raw = env_str(name)
    if not raw:
        return []
    found: list[int] = []
    for chunk in raw.replace(";", ",").replace(" ", ",").split(","):
        chunk = chunk.strip().lstrip("@")
        if not chunk:
            continue
        try:
            value = int(chunk)
        except ValueError:
            continue
        if value and value not in found:
            found.append(value)
    return found


load_env()

TEST_MODE = (env_str("TEST_MODE", "0") == "1")
TG_TOKEN = env_str("TG_TOKEN") or env_str("BOT_TOKEN")
# Never point an isolated TEST bot at the live spreadsheet by implicit default.
# TEST without an explicit test sheet uses only the bundled read-only XLSX snapshot.
if TEST_MODE:
    SPREADSHEET_ID = os.getenv("SPREADSHEET_ID", "").strip()
    if SPREADSHEET_ID == DEFAULT_SPREADSHEET_ID or SPREADSHEET_ID in OLD_SPREADSHEET_IDS:
        logger.error("TEST_MODE refused a known live spreadsheet ID; using bundled local snapshot")
        SPREADSHEET_ID = ""
else:
    SPREADSHEET_ID = env_str("SPREADSHEET_ID", DEFAULT_SPREADSHEET_ID)
    if SPREADSHEET_ID in OLD_SPREADSHEET_IDS:
        logger.info("SPREADSHEET_ID в настройках устарел — читаю новую таблицу %s", DEFAULT_SPREADSHEET_ID)
        SPREADSHEET_ID = DEFAULT_SPREADSHEET_ID

# Владельцы — полные права, их может быть несколько (OWNER_IDS через запятую).
# Старые одиночные OWNER_ID и ADMIN_ID тоже понимаем.
OWNER_IDS: list[int] = []
for _oid in env_ids("OWNER_IDS") + env_ids("OWNER_ID") + env_ids("ADMIN_ID"):
    if _oid not in OWNER_IDS:
        OWNER_IDS.append(_oid)
# Первый владелец — «главный» для старых мест в коде.
OWNER_ID = OWNER_IDS[0] if OWNER_IDS else None
# Код приглашения: пока в настройках не появился ни один владелец,
# любой, кто пришлёт этот код, становится владельцем. Дальше код гаснет.
OWNER_INVITE = env_str("OWNER_INVITE")
# Админы: ADMIN_IDS (несколько через запятую) + все владельцы.
ADMIN_IDS: list[int] = []
for _aid in env_ids("ADMIN_IDS") + OWNER_IDS:
    if _aid not in ADMIN_IDS:
        ADMIN_IDS.append(_aid)
# Старый код обращается к ADMIN_ID — оставляем как «первый админ».
ADMIN_ID = ADMIN_IDS[0] if ADMIN_IDS else None
NEWS_CHANNEL_URL = env_str("NEWS_CHANNEL_URL", DEFAULT_NEWS_CHANNEL_URL)
if not NEWS_CHANNEL_URL.startswith(("http://", "https://")):
    NEWS_CHANNEL_URL = DEFAULT_NEWS_CHANNEL_URL
SUGGEST_FORM_URL = env_str("SUGGEST_FORM_URL", DEFAULT_SUGGEST_FORM_URL)
REFRESH_SECONDS = env_int("REFRESH_SECONDS", 600)
STATE_FILE = env_str("STATE_FILE", "bot_state.json")

# ────────────────────── CITY CODE 2.0: конфигурация ──────────────────────
# Тестовая копия обязана быть изолирована от рабочего бота. Эти переменные
# читаются здесь и печатаются в диагностике при старте — чтобы не было
# сюрпризов вида «тестовый бот писал в рабочую таблицу».
BOT_LABEL = env_str("BOT_LABEL", "Sevastopol AI")
PAYMENTS_ENABLED = (env_str("PAYMENTS_ENABLED", "0") == "1")
CHANNEL_PUBLISH_ENABLED = (env_str("CHANNEL_PUBLISH_ENABLED", "0") == "1")

# Выключатели новых функций: по умолчанию CITY CODE выключен целиком,
# чтобы клон вёл себя ровно как основной бот, пока не включим.
CITYCODE_ENABLED = (env_str("CITYCODE_ENABLED", "0") == "1")
CITYCODE_ADMIN_ONLY = (env_str("CITYCODE_ADMIN_ONLY", "0") == "1")

# Адрес Mini App (этап A — прототипы концепций). Пусто = кнопки нет.
# Telegram открывает web_app только по HTTPS, поэтому http-адрес не примем.
MINIAPP_URL = env_str("MINIAPP_URL", "").strip()
if MINIAPP_URL and not MINIAPP_URL.startswith("https://"):
    log_line = f"MINIAPP_URL без https — кнопка Mini App отключена: {MINIAPP_URL}"
    MINIAPP_URL = ""
else:
    log_line = ""
MINIAPP_URL_WARNING = log_line

CITYCODE: dict = cc.empty_state()   # коммерческий контур, кладётся в state

# ────────────────────── кэш ──────────────────────

TABLE_CACHE = {"Где поесть": [], "Локации": [], "Маршруты": [], "События": []}
ANALYTICS_ROWS: list[dict] = []
DAILY_STATS: dict = {}
EVENTS_HUB: dict = events_hub.ensure_events_store({})
SETTINGS: dict = {}  # то, что владелец меняет командами: seats_open, founders_open
DB_ARCHIVE: dict = {}  # убранные из выдачи места: ключ "Лист::название" -> причина
DB_REPORTS: list[dict] = []  # жалобы жителей «этого больше нет» на проверке у владельцев

# ── маршруты 2.0: точки, прогресс, QR ──
ROUTE_POINTS: dict[str, list[dict]] = {}  # {route_id: [точки из листа RoutePoints]}
ROUTE_PROGRESS: dict[str, dict] = {}      # {"uid": {route_id: {visited, started_at, ...}}}
ROUTE_QR: dict[str, dict] = {}            # {token: {route_id, point_id, status}}
CHANNEL_ID = env_str("CHANNEL_ID", "@Sevastopol_AI")
LAST_CACHE_UPDATE = None
CACHE_LOCK = asyncio.Lock()

FOOD_CATEGORIES = ["Кофе", "Рестораны", "Кафе", "Пекарни", "Кондитерские", "Доставки"]
CAT_MAP = {
    "coffee": "Кофе",
    "rest": "Рестораны",
    "cafe": "Кафе",
    "bakery": "Пекарни",
    "sweets": "Кондитерские",
    "delivery": "Доставки",
}


def pick(row: dict, *keys, default: str = "") -> str:
    for k in keys:
        if k not in row:
            continue
        v = row[k]
        if v is None:
            continue
        s = str(v).strip()
        if s and s.lower() not in ("nan", "none", "nat"):
            return s
    return default


def valid_rows(rows: list, require_date: bool = False) -> list[dict]:
    out: list[dict] = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        if not pick(r, "Название"):
            continue
        if require_date and not pick(r, "Дата"):
            continue
        out.append(r)
    return out


def _download_xlsx(url: str) -> bytes:
    resp = requests.get(url, timeout=60, headers={"User-Agent": "SevastopolAIbot/1.0"})
    resp.raise_for_status()
    content = resp.content
    if not content.startswith(b"PK"):
        raise ValueError(
            "Google вернул не XLSX. Проверь доступ к таблице: Файл → Настройки доступа → «Все, у кого есть ссылка» → Читатель."
        )
    return content


def _default_local_xlsx_path() -> Path:
    state_path = Path(STATE_FILE).expanduser()
    if not state_path.is_absolute():
        state_path = BASE_DIR / state_path
    return state_path.resolve().parent / "Sevastopol AI База.xlsx"


_local_xlsx_value = Path(env_str("LOCAL_XLSX_PATH", str(_default_local_xlsx_path()))).expanduser()
if not _local_xlsx_value.is_absolute():
    _local_xlsx_value = (BASE_DIR / _local_xlsx_value).resolve()
LOCAL_XLSX = _local_xlsx_value


async def _open_excel():
    """Open the configured sheet or an external read-only workbook outside the Git repository."""
    loop = asyncio.get_running_loop()
    if not SPREADSHEET_ID:
        if not LOCAL_XLSX.exists():
            raise FileNotFoundError(f"No isolated spreadsheet configured and external fallback is missing: {LOCAL_XLSX}. Set LOCAL_XLSX_PATH or configure a separate test sheet.")
        logger.info("TEST/local mode: reading external read-only snapshot %s", LOCAL_XLSX)
        return await loop.run_in_executor(None, pd.ExcelFile, LOCAL_XLSX)
    url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/export?format=xlsx"
    logger.info("🔄 Кэш: обновление из configured spreadsheet")
    try:
        content = await loop.run_in_executor(None, _download_xlsx, url)
        return await loop.run_in_executor(None, pd.ExcelFile, io.BytesIO(content))
    except Exception as e:
        if not LOCAL_XLSX.exists():
            raise
        logger.warning("Google Sheets недоступен (%s) — беру внешнюю локальную копию %s", e, LOCAL_XLSX)
        return await loop.run_in_executor(None, pd.ExcelFile, LOCAL_XLSX)


async def refresh_cache_once():
    global LAST_CACHE_UPDATE
    loop = asyncio.get_running_loop()
    excel_file = await _open_excel()
    try:
        sheets = {name.strip(): name for name in excel_file.sheet_names}

        async with CACHE_LOCK:
            food_key = next((n for n in ("Где поесть?", "Где поесть") if n in sheets), next(iter(sheets), None))
            if food_key:
                df = await loop.run_in_executor(
                    None,
                    lambda s=sheets[food_key]: pd.read_excel(excel_file, sheet_name=s).astype(object).where(lambda d: d.notna(), ""),
                )
                rows = valid_rows(df.to_dict(orient="records"))
                TABLE_CACHE["Где поесть"] = rows
                logger.info("Кэш '%s': %d строк", food_key, len(rows))

            for key in ("Локации", "Маршруты", "События"):
                if key in sheets:
                    df = await loop.run_in_executor(
                        None,
                        lambda s=sheets[key]: pd.read_excel(excel_file, sheet_name=s).astype(object).where(lambda d: d.notna(), ""),
                    )
                    rows = valid_rows(df.to_dict(orient="records"), require_date=(key == "События"))
                    TABLE_CACHE[key] = rows
                    logger.info("Кэш '%s': %d строк", key, len(rows))
                else:
                    logger.warning("Кэш: вкладка '%s' не найдена", key)

            # ── маршруты 2.0: точки чек-инов ──
            # Лист необязательный: нет его или он пустой — бот работает как раньше,
            # только без кнопки «Идти по маршруту». Ничего не падает.
            global ROUTE_POINTS
            points_key = next((n for n in sheets if n.lower() == "routepoints"), None)
            if points_key:
                dfp = await loop.run_in_executor(
                    None,
                    lambda s=sheets[points_key]: pd.read_excel(excel_file, sheet_name=s).astype(object).where(lambda d: d.notna(), ""),
                )
                loaded = route_core.load_points(dfp.to_dict(orient="records"))
                async with CACHE_LOCK:
                    ROUTE_POINTS.clear()
                    ROUTE_POINTS.update(loaded)
                total_pts = sum(len(v) for v in loaded.values())
                logger.info("Кэш 'RoutePoints': %d точек на %d маршрутах", total_pts, len(loaded))
                if total_pts:
                    # у скольких маршрутов есть Route_ID — иначе точки не привязать
                    route_ids = {str(pick(r, "Route_ID", "Route ID", "Маршрут_ID")) for r in TABLE_CACHE.get("Маршруты", [])}
                    route_ids.discard("")
                    missing = [rid for rid in loaded if rid not in route_ids]
                    if missing:
                        logger.warning(
                            "RoutePoints: %d маршрутов в точках не найдены в листе «Маршруты» "
                            "(нет колонки Route_ID?): %s", len(missing), ", ".join(missing[:5]),
                        )
            else:
                logger.info("Лист RoutePoints не найден — чек-ины по маршрутам выключены")

            LAST_CACHE_UPDATE = datetime.now()
        logger.info("✅ Кэш обновлён")
    finally:
        await loop.run_in_executor(None, excel_file.close)


async def update_sheets_cache():
    while True:
        await asyncio.sleep(REFRESH_SECONDS)
        try:
            await refresh_cache_once()
        except Exception as e:
            logger.error("Ошибка обновления кэша: %s", e)


def get_places_from_sheet(target_name: str) -> list[dict]:
    """Отдаёт строки листа без того, что убрано в архив."""
    sheet = "Где поесть" if target_name in FOOD_CATEGORIES else target_name
    if target_name in FOOD_CATEGORIES:
        rows = [r for r in TABLE_CACHE.get("Где поесть", []) if str(r.get("Категория", "")).strip() == target_name]
    else:
        rows = list(TABLE_CACHE.get(target_name, []))
    return db_health.filter_rows(rows, sheet, DB_ARCHIVE)


def get_sheet_rows_raw(target_name: str) -> list[dict]:
    """Всё как есть, без фильтра архива — нужно для проверки базы."""
    if target_name in FOOD_CATEGORIES:
        return [r for r in TABLE_CACHE.get("Где поесть", []) if str(r.get("Категория", "")).strip() == target_name]
    return list(TABLE_CACHE.get(target_name, []))


def all_sheets_raw() -> dict[str, list[dict]]:
    return {name: list(rows) for name, rows in TABLE_CACHE.items()}


# ────────────────────── маршруты 2.0: тексты ответов ──────────────────────

def route_checkin_reply(res: dict, route_key: str) -> str:
    """Ответ на чек-ин. Всегда объясняет, что произошло и что делать."""
    item = find_route_by_key(route_key) or {}
    points = route_points_for(item)
    rid = route_key_of(item) or route_key

    point = res.get("point") or {}
    title = clean_field(point.get("title") or "точка")

    if not res.get("ok"):
        reason = res.get("reason")
        if reason == "out_of_radius":
            dist = res.get("distance_m") or 0
            radius = res.get("radius_m") or route_core.DEFAULT_RADIUS_M
            return (
                f"📴 <b>До точки {int(dist)} м</b>\n\n"
                f"Нужно быть в радиусе {int(radius)} м.\n"
                "Подойди ближе и попробуй снова — или отсканируй QR на месте."
            )
        if reason == "point_not_found":
            return "🤔 Не нашёл эту точку. Открой маршрут заново."
        if reason == "route_not_found":
            return "🤔 Маршрут обновился. Открой его заново."
        return "Не получилось отметиться. Попробуй ещё раз."

    gained = int(res.get("xp") or 0)
    already = res.get("already")
    pr = res.get("progress") or {}

    if already:
        head = f"✅ <b>{esc(title)}</b> — уже отмечена"
    elif gained:
        head = f"✅ <b>{esc(title)}</b> засчитано\n\n⚡ <b>+{gained} XP</b>"
    else:
        head = f"✅ <b>{esc(title)}</b> засчитано\n\n<i>Дневной лимит XP исчерпан — точка всё равно зачтена.</i>"

    lines = [head]
    if pr:
        bar = progress_bar(pr.get("points_done", 0), pr.get("points_total", 0))
        lines += ["", f"{bar}  <b>{pr.get('points_done', 0)} из {pr.get('points_total', 0)}</b>"]
    return "\n".join(lines)


# ────────────────────── маршруты 2.0: связка с таблицей ──────────────────────

def route_tag(item: dict) -> str:
    """Короткий неизменный тег маршрута (6 hex) для кнопок.

    Названия в таблице длинные — до 112 байт, а в callback влезает 64.
    Если два маршрута начинаются одинаково («Автокольцо: Севастополь — Ласпи…»
    и «Автокольцо: Севастополь — Байдарские…»), обрезанный ключ их не различит
    и человек попадёт не в тот маршрут. Тег это исключает.
    """
    key = route_key_of(item)
    if not key:
        return ""
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:6]


def find_route_by_tag(tag: str) -> dict | None:
    """Маршрут по короткому тегу из кнопки."""
    if not tag:
        return None
    for item in get_places_from_sheet("Маршруты"):
        if route_tag(item) == tag:
            return item
    return None


def route_key_of(item: dict) -> str:
    """Ключ маршрута для поиска точек.

    В листе «Маршруты» колонки Route_ID может не быть — люди правят таблицу
    руками. Поэтому берём ID, если он есть, иначе точное название.
    Название в RoutePoints должно совпадать с «Маршруты» один в один.
    """
    rid = str(pick(item, "Route_ID", "Route ID", "Маршрут_ID", "ID") or "").strip()
    if rid:
        return rid
    return str(pick(item, "Название") or "").strip()


def route_points_for(item: dict) -> list[dict]:
    """Точки конкретного маршрута. Пустой список = чек-инов нет."""
    key = route_key_of(item)
    if not key:
        return []
    return list(ROUTE_POINTS.get(key) or [])


def has_route_points(item: dict) -> bool:
    return bool(route_points_for(item))


def find_route_by_key(route_key: str) -> dict | None:
    """Маршрут из кэша по Route_ID или названию.

    Ключ в callback_data может быть обрезан (лимит 64 байта), поэтому
    допускаем поиск по префиксу — но только если он однозначный:
    два маршрута на «Морской» не должны молча подменять друг друга.
    """
    if not route_key:
        return None
    items = get_places_from_sheet("Маршруты")
    for item in items:
        if route_key_of(item) == route_key:
            return item
    hits = [it for it in items if key_matches(route_key_of(it), route_key)]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        logger.warning("Ключ %r подходит к %d маршрутам — нужен точный", route_key, len(hits))
    return None


def key_matches(key: str, probe: str) -> bool:
    """Совпадает ли ключ с (возможно обрезанным по байтам) значением из кнопки."""
    if not key or not probe:
        return False
    return key.startswith(probe) or probe.startswith(key)


# ────────────────────── маршруты 2.0: XP и прогресс ──────────────────────

def route_user_progress(user_id: int, route_id: str) -> dict:
    """Запись прогресса человека по маршруту (создаётся при первом касании)."""
    return route_core.ensure_entry(ROUTE_PROGRESS, user_id, route_id)


def cb_trim(prefix: str, key: str, tail: str = "", limit: int = 64) -> str:
    """Собирает callback_data в 64 БАЙТА: хвост (ID точки) не режем никогда.

    Telegram считает байты, а кириллица — 2 байта на символ: «Морской круг»
    выглядит коротко, но съедает вдвое больше. Поэтому режем серединный ключ,
    а не хвост: без Point_ID чек-ин не найдёт точку.
    """
    sep = "|"
    fixed = len(prefix.encode()) + len(sep.encode())
    tail_b = len(tail.encode())
    if tail:
        fixed += tail_b + len(sep.encode())
    budget = limit - fixed
    if budget < 0:  # совсем экзотика: хвост сам длиннее лимита
        while len(tail.encode()) > max(0, limit - len(prefix.encode()) - 2 * len(sep)):
            tail = tail[:-1]
        budget = 0
    raw = str(key or "")
    while len(raw.encode("utf-8")) > budget and raw:
        raw = raw[:-1]
    return sep.join(p for p in (prefix, raw, tail) if p != "")


# Дневной кап на маршруты. Отдельный от кнопок: прогулка ≠ клик.
ROUTE_DAILY_XP_CAP = 300


def route_grant_xp(user_id: int, amount: int) -> int:
    """Начисляет XP за маршрут, уважая дневной кап маршрутов (300/день).

    Кап отдельный от кнопок (DAILY_ACTIVITY_CAP=10): маршрут — это прогулка
    по городу, а не клик по кнопке. Возвращает реально начисленное (0 = кап).
    """
    if amount <= 0:
        return 0
    passport = PASSPORTS.get(user_id)
    if not passport:
        return 0
    migrate_passport(passport)
    today = datetime.now().strftime("%Y-%m-%d")
    daily = passport.setdefault("daily_xp", {})
    for old_day in [d for d in list(daily.keys()) if d < today]:
        daily.pop(old_day, None)
    # в daily_xp лежат и кнопочные действия (сумма ≤10) — берём только маршрутные
    used = sum(v for k, v in (daily.get(today) or {}).items() if k.startswith("route:"))
    room = ROUTE_DAILY_XP_CAP - used
    if room <= 0:
        return 0
    give = min(int(amount), room)
    daily.setdefault(today, {})[f"route:{now_iso()}"] = give
    passport["xp"] += give
    log_action(user_id, passport.get("username") or "", f"ROUTE_XP:+{give}")
    maybe_unlock_citycode_grant(user_id)
    save_state()
    return give


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def progress_bar(done: int, total: int, width: int = 10) -> str:
    """Полоска ▓▓▓░░░ — без шрифтов и картинок, работает везде."""
    if total <= 0:
        return "░" * width
    filled = int(round(done / total * width))
    filled = max(0, min(width, filled))
    return "▓" * filled + "░" * (width - filled)


def route_progress_text(user_id: int, item: dict) -> str:
    """Экран «я иду по маршруту»: где я, сколько прошёл, что дальше."""
    rid = route_key_of(item)
    points = route_points_for(item)
    entry = route_user_progress(user_id, rid)
    pr = route_core.route_progress(points, entry)
    name = clean_field(pick(item, "Название", default="Маршрут"))

    lines = [f"🧭 <b>{esc(name)}</b>", ""]

    if not points:
        lines.append("Точек пока нет — маршрут появится позже.")
        return "\n".join(lines)

    bar = progress_bar(pr["points_done"], pr["points_total"])
    lines.append(f"{bar}  <b>{pr['points_done']} из {pr['points_total']}</b> точек")

    visited = set(entry.get("visited") or [])
    earned = sum(int(x.get("amount") or 0) for x in (entry.get("xp_log") or []))
    if earned:
        lines.append(f"⚡ Набрано: <b>{earned}</b> XP")
    lines.append("")

    for p in points:
        mark = "✅" if p["point_id"] in visited else "⬜"
        suffix = "" if p.get("mandatory", True) else " <i>(необязательная)</i>"
        lines.append(f"{mark} {esc(p['title'])}{suffix}")

    nxt = route_core.next_point(points, entry)
    lines.append("")
    if nxt:
        lines.append(f"📍 Дальше: <b>{esc(nxt['title'])}</b>")
        if nxt.get("description"):
            lines.append(f"<i>{esc(str(nxt['description'])[:200])}</i>")
    elif pr["status"] == "completed":
        lines.append("🎉 Маршрут пройден полностью.")

    return "\n".join(lines)


def route_progress_kb(user_id: int, item: dict):
    """Кнопки экрана маршрута: отметить точку, QR, карта, меню."""
    rid = route_key_of(item)
    points = route_points_for(item)
    entry = route_user_progress(user_id, rid)
    nxt = route_core.next_point(points, entry)

    rows = []
    if nxt:
        rows.append([InlineKeyboardButton(
            text="🎯 Отметиться здесь",
            callback_data=cb_trim(f"rt_ci|{route_tag(item)}", nxt["point_id"], limit=64),
        )])
    rows.append([InlineKeyboardButton(text="📷 У меня QR-код", callback_data=f"rt_qr|{route_tag(item)}")])
    map_url = clean_url(pick(item, "Ссылка на карту"))
    if map_url:
        rows.append([InlineKeyboardButton(text="🗺 Карта маршрута", url=map_url)])
    rows.append([
        InlineKeyboardButton(text="⬅️ К маршруту", callback_data=f"rt_back|{route_tag(item)}"),
        InlineKeyboardButton(text="🏠 Меню", callback_data="main_menu"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ────────────────────── маршруты 2.0: чек-ин ──────────────────────

def route_checkin(user_id: int, username: str, item: dict, point_id: str,
                  lat: float, lon: float) -> dict:
    """Проверяет геопозицию и засчитывает точку.

    Возвращает {ok, reason, distance_m, radius_m, xp, progress, point}.
    Ничего не начисляет при отказе — но попытку пишет в лог, чтобы было видно
    в аналитике, где люди буксуют.
    """
    points = route_points_for(item)
    point = next((p for p in points if p["point_id"] == point_id), None)
    if not point:
        return {"ok": False, "reason": "point_not_found", "xp": 0}

    check = route_core.check_gps(point, lat, lon)
    if not check["ok"]:
        log_action(user_id, username,
                   f"ROUTE_CHECKIN_FAIL:{route_key_of(item)}:{point_id}:{check['reason']}")
        return {**check, "xp": 0, "point": point}

    rid = route_key_of(item)
    entry = route_user_progress(user_id, rid)
    already = point_id in (entry.get("visited") or [])
    gained = 0

    if not already:
        entry.setdefault("visited", []).append(point_id)
        entry["last_at"] = now_iso()
        if not entry.get("started_at"):
            entry["started_at"] = now_iso()
        gained = route_grant_xp(user_id, route_core.xp_for_point(item, len(points)))
        entry.setdefault("xp_log", []).append(
            {"point": point_id, "amount": gained, "ts": now_iso()}
        )

    pr = route_core.route_progress(points, entry)
    if pr["status"] == "completed" and not entry.get("completed_awarded"):
        entry["completed_awarded"] = True
        gained += route_grant_xp(user_id, route_core.XP_ROUTE_DONE)
        log_action(user_id, username, f"ROUTE_COMPLETED:{rid}")

    log_action(user_id, username, f"ROUTE_CHECKIN:{rid}:{point_id}:{int(already)}:+{gained}")
    save_state()
    return {
        "ok": True, "reason": "accepted",
        "distance_m": check.get("distance_m"), "radius_m": check.get("radius_m"),
        "xp": gained, "progress": pr, "point": point, "already": already,
    }


def route_checkin_by_key(user_id: int, username: str, route_key: str, point_id: str,
                         lat: float, lon: float) -> dict:
    """То же, но маршрут ищется по ключу из callback_data (там нет всего объекта)."""
    item = find_route_by_key(route_key)
    if not item:
        return {"ok": False, "reason": "route_not_found", "xp": 0}
    return route_checkin(user_id, username, item, point_id, lat, lon)


# ────────────────────── CITY CODE 2.0: доступ и роли ──────────────────────

def cc_can_use(user_id: int) -> bool:
    """Фича включена и (если надо) человек в списке тестировщиков."""
    if not CITYCODE_ENABLED:
        return False
    if CITYCODE_ADMIN_ONLY and not is_admin(user_id):
        return False
    return True


def cc_blogger_of(user_id: int) -> dict | None:
    """Блогер, чей telegram_id совпадает с текущим пользователем."""
    for b in CITYCODE["bloggers"].values():
        if str(b.get("telegram_id") or "") == str(user_id):
            return b
    return None


def cc_partner_of(user_id: int) -> dict | None:
    for p in CITYCODE["partners"].values():
        if str(p.get("telegram_id") or "") == str(user_id):
            return p
    return None


def cc_save() -> None:
    """Сохраняет состояние после коммерческой операции."""
    save_state()


def cc_bot_username() -> str:
    try:
        return (bot.username or "").lstrip("@") or "SevastopolAIBot"
    except Exception:
        return "SevastopolAIBot"


# ────────────────────── CITY CODE: колбэки ──────────────────────

async def _citycode_callback(call: types.CallbackQuery, state: FSMContext, data: str) -> None:
    """Все кнопки ccx:*. Права проверяются здесь, а не только скрытием кнопок."""
    user_id = call.from_user.id

    if not cc_can_use(user_id):
        await call.answer("CITY CODE сейчас выключен", show_alert=True)
        return

    parts = data.split(":")
    action = parts[1] if len(parts) > 1 else "menu"
    arg = parts[2] if len(parts) > 2 else ""

    passport = PASSPORTS.get(user_id)
    is_blogger = cc_blogger_of(user_id) is not None
    is_partner = cc_partner_of(user_id) is not None

    async def show(text: str, kb) -> None:
        visual_titles = {
            "menu": "CITY CODE",
            "passport": "Паспорт",
            "rewards": "Вознаграждения",
            "partners": "Партнёры",
            "p": "Партнёр",
            "blogger": "Кабинет блогера",
            "partner": "Кабинет партнёра",
            "admin": "Администрирование",
            "adm_partners": "Партнёры",
            "adm_bloggers": "Блогеры",
            "adm_txns": "Покупки",
            "adm_finance": "Финансы",
        }
        await edit_or_reply_visual(
            call, text, kb, title=visual_titles.get(action, "CITY CODE"),
            kicker="CITY CODE · СЕВАСТОПОЛЬ",
        )

    # ── главное меню CITY CODE ──
    if action == "menu":
        await show(
            ccui.menu_text(CITYCODE, user_id, passport, is_admin(user_id)),
            ccui.menu_kb(is_blogger=is_blogger, is_partner=is_partner,
                         is_admin=is_admin(user_id), app_url=MINIAPP_URL),
        )
        await call.answer()

    elif action == "passport":
        await show(ccui.passport_text(passport, CITYCODE, user_id), ccui.back_kb("ccx:menu"))
        await call.answer()

    elif action == "rewards":
        await show(ccui.rewards_text(CITYCODE, passport), ccui.back_kb("ccx:menu"))
        await call.answer()

    elif action == "partners":
        active = [p for p in CITYCODE["partners"].values() if cc.partner_active(p)]
        await show(ccui.partners_text(CITYCODE), ccui.partners_kb(active))
        await call.answer()

    elif action == "p" and arg:
        partner = CITYCODE["partners"].get(arg)
        if not partner:
            await call.answer("Партнёр не найден", show_alert=True)
            return
        await show(ccui.partner_card_text(CITYCODE, partner), ccui.back_kb("ccx:partners"))
        await call.answer()

    # ── кабинет блогера ──
    elif action == "blogger":
        blogger = cc_blogger_of(user_id)
        if not blogger:
            await call.answer("Это раздел для блогеров", show_alert=True)
            return
        await show(ccui.blogger_cabinet_text(CITYCODE, blogger, cc_bot_username()),
                   ccui.back_kb("ccx:menu"))
        await call.answer()

    # ── кабинет партнёра ──
    elif action == "partner":
        partner = cc_partner_of(user_id)
        if not partner:
            await call.answer("Это раздел для партнёров", show_alert=True)
            return
        await show(ccui.partner_cabinet_text(CITYCODE, partner), ccui.back_kb("ccx:menu"))
        await call.answer()

    # ── подтверждение покупки партнёром ──
    elif action == "conf" and arg:
        partner = cc_partner_of(user_id)
        if not partner and not is_admin(user_id):
            await call.answer("Нет прав", show_alert=True)
            return
        txn = CITYCODE["transactions"].get(arg)
        if txn and partner and txn["partner_id"] != partner["partner_id"]:
            await call.answer("Это покупка другого партнёра", show_alert=True)
            return
        try:
            res = cc.confirm_purchase(CITYCODE, arg, actor_id=str(user_id))
        except KeyError:
            await call.answer("Покупка не найдена", show_alert=True)
            return
        cc_save()
        if not res["ok"]:
            await call.answer("Уже обработана", show_alert=True)
            return
        calc = res.get("calc")
        if calc:
            await call.answer(
                f"Подтверждено. Пул {cc.fmt_money(calc['pool'])}, "
                f"блогеру {cc.fmt_money(calc['parts']['blogger'])}",
                show_alert=True,
            )
        else:
            await call.answer("Подтверждено без начислений (программа не активна)", show_alert=True)
        await show(ccui.txns_text(CITYCODE), ccui.txns_kb(_cc_txns_list()))
        log_action(user_id, call.from_user.username or "", f"CC_CONFIRM:{arg}")

    elif action == "rej" and arg:
        if not is_admin(user_id) and not cc_partner_of(user_id):
            await call.answer("Нет прав", show_alert=True)
            return
        res = cc.reject_purchase(CITYCODE, arg, actor_id=str(user_id))
        cc_save()
        await call.answer("Отклонено" if res["ok"] else "Нельзя отклонить", show_alert=True)
        await show(ccui.txns_text(CITYCODE), ccui.txns_kb(_cc_txns_list()))

    elif action == "rev" and arg:
        if not is_admin(user_id):
            await call.answer("Отмена — только администратор", show_alert=True)
            return
        res = cc.reverse_purchase(CITYCODE, arg, actor_id=str(user_id), reason="из админки")
        cc_save()
        await call.answer("Отменено, проводки созданы" if res["ok"] else "Нельзя отменить",
                          show_alert=True)
        await show(ccui.txns_text(CITYCODE), ccui.txns_kb(_cc_txns_list()))

    # ── админка ──
    elif action == "admin":
        if not is_admin(user_id):
            await call.answer("Только для администратора", show_alert=True)
            return
        await show(ccui.admin_text(CITYCODE), ccui.admin_kb())
        await call.answer()

    elif action == "adm_partners":
        if not is_admin(user_id):
            await call.answer("Только для администратора", show_alert=True)
            return
        await show(ccui.partners_admin_kb(list(CITYCODE["partners"].values()))[1],  # noqa
                   ccui.partners_admin_kb(list(CITYCODE["partners"].values())))
        await call.answer()

    elif action == "padm" and arg:
        if not is_admin(user_id):
            await call.answer("Только для администратора", show_alert=True)
            return
        partner = CITYCODE["partners"].get(arg)
        if not partner:
            await call.answer("Не найден", show_alert=True)
            return
        await show(ccui.partner_card_text(CITYCODE, partner), ccui.partner_edit_kb(partner))
        await call.answer()

    elif action in ("ppause", "pact") and arg:
        if not is_admin(user_id):
            await call.answer("Только для администратора", show_alert=True)
            return
        status = "paused" if action == "ppause" else "active"
        try:
            cc.set_partner_status(CITYCODE, arg, status, actor_id=str(user_id))
            cc_save()
            await call.answer(f"Статус: {status}", show_alert=True)
        except (KeyError, ValueError) as e:
            await call.answer(f"Ошибка: {e}", show_alert=True)
        partner = CITYCODE["partners"].get(arg)
        await show(ccui.partner_card_text(CITYCODE, partner), ccui.partner_edit_kb(partner))

    elif action == "adm_bloggers":
        if not is_admin(user_id):
            await call.answer("Только для администратора", show_alert=True)
            return
        await show(ccui.bloggers_admin_text(CITYCODE),
                   ccui.bloggers_admin_kb(list(CITYCODE["bloggers"].values())))
        await call.answer()

    elif action == "bl" and arg:
        if not is_admin(user_id):
            await call.answer("Только для администратора", show_alert=True)
            return
        blogger = CITYCODE["bloggers"].get(arg)
        if not blogger:
            await call.answer("Не найден", show_alert=True)
            return
        await show(ccui.payout_report_text(CITYCODE, blogger),
                   ccui.back_kb("ccx:adm_bloggers"))
        await call.answer()

    elif action == "adm_txns":
        if not is_admin(user_id):
            await call.answer("Только для администратора", show_alert=True)
            return
        await show(ccui.txns_text(CITYCODE), ccui.txns_kb(_cc_txns_list()))
        await call.answer()

    elif action == "adm_finance":
        if not is_admin(user_id):
            await call.answer("Только для администратора", show_alert=True)
            return
        await show(ccui.finance_text(CITYCODE), ccui.back_kb("ccx:admin"))
        await call.answer()

    else:
        await call.answer()


def _cc_txns_list() -> list[dict]:
    return sorted(CITYCODE["transactions"].values(),
                  key=lambda t: t["created_at"], reverse=True)


# ────────────────────── состояние ──────────────────────

def save_state():
    try:
        if len(ANALYTICS_ROWS) > 2000:
            del ANALYTICS_ROWS[:-2000]
        payload = {
            "passports": {str(k): v for k, v in PASSPORTS.items()},
            "referrals": {str(k): v for k, v in REFERRALS.items()},
            "analytics": ANALYTICS_ROWS,
            "daily_stats": DAILY_STATS,
            "events_hub": EVENTS_HUB,
            "settings": SETTINGS,
            "db_archive": DB_ARCHIVE,
            "db_reports": DB_REPORTS[-300:],
            "route_points": ROUTE_POINTS,
            "route_progress": ROUTE_PROGRESS,
            "route_qr": ROUTE_QR,
            "citycode": CITYCODE,
        }
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, STATE_FILE)
        if os.name == "posix":
            os.chmod(STATE_FILE, 0o600)
    except Exception as e:
        logger.warning("Не удалось сохранить состояние: %s", e)


def migrate_passport(p: dict) -> dict:
    """Гарантирует полную схему паспорта: старые паспорта дополняются дефолтами."""
    try:
        xp = int(p.get("xp") or 0)
    except (TypeError, ValueError):
        xp = 0
    p["xp"] = max(0, xp)
    p.setdefault("name", "Гость")
    p.setdefault("username", "")
    p.setdefault("passport_id", "CC-000000")
    p.setdefault("daily_xp", {})  # {YYYY-MM-DD: {action: amount}} — кнопки, 1 раз в день
    p.setdefault("status", "GUEST")  # GUEST | MEMBER | PARTNER
    p.setdefault("member_source", None)  # None | paid | xp_grant | partner | mixed
    p.setdefault("member_until", None)  # isoformat или None
    p.setdefault("complimentary_granted", False)
    p.setdefault("complimentary_claimed", False)
    p.setdefault("complimentary_granted_at", None)
    p.setdefault("complimentary_claimed_at", None)
    p.setdefault("club_applied_at", None)
    p.setdefault("partner", False)
    p.setdefault("partner_nodes", [])  # [{node_id, connected_at, last_alive_award}]
    p.setdefault("checkins", [])  # [{event_id, ts}]
    p.setdefault("accepted_places", 0)
    p.setdefault("paid_member_referrals", 0)
    p.setdefault("xp_log", [])  # короткие записи, режем до 50
    p.setdefault("xp_revoked", [])  # [{ts, amount, reason}]
    p.setdefault("verified_once", [])  # одноразовые verified-действия
    p.setdefault("verified_daily", {})  # {YYYY-MM-DD: {action: count}} — свои лимиты verified
    p.setdefault("verified_last", {})  # {action: iso_ts} — кулдауны (месяц/год)
    p.setdefault("xp_reserve", 0)  # резерв под косметическое сжигание, в v1 не тратим
    p.setdefault("member_plan", None)  # None | basic | founder
    p.setdefault("member_referral_paid_ts", [])  # даты оплативших рефералов (лимит 6/год)
    p.setdefault("source", None)  # первая метка src_… из /start (QR, пост, партнёр)
    p.setdefault("active_days", [])  # [YYYY-MM-DD] последние 60 дней с действиями — для антифарма рефералов
    p.setdefault("real_action_days", [])  # дни, где было что-то кроме кнопки меню
    p.setdefault("cohort", "beta")  # метка волны (beta / alpha / public) для переноса без потерь
    p.setdefault("pd_notice_at", None)  # когда показали уведомление об обработке ПДн
    p.setdefault("created_at", datetime.now().isoformat())
    return p


def _normalize_passport(p) -> dict | None:
    if not isinstance(p, dict):
        return None
    return migrate_passport(p)


def load_state():
    global ANALYTICS_ROWS, DAILY_STATS, EVENTS_HUB
    try:
        if not os.path.exists(STATE_FILE):
            return
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("ожидался объект")
        for k, v in (data.get("passports") or {}).items():
            try:
                uid = int(k)
            except (TypeError, ValueError):
                continue
            fixed = _normalize_passport(v)
            if fixed:
                PASSPORTS[uid] = fixed
        for k, v in (data.get("referrals") or {}).items():
            try:
                REFERRALS[int(k)] = v
            except (TypeError, ValueError):
                continue
        if isinstance(data.get("settings"), dict):
            SETTINGS.update(data["settings"])
        if isinstance(data.get("citycode"), dict):
            restored = cc.ensure_state(data["citycode"])
            CITYCODE.clear()
            CITYCODE.update(restored)
        if isinstance(data.get("db_archive"), dict):
            DB_ARCHIVE.update(data["db_archive"])
        if isinstance(data.get("db_reports"), list):
            DB_REPORTS[:] = [r for r in data["db_reports"] if isinstance(r, dict)]
        if isinstance(data.get("route_points"), dict):
            ROUTE_POINTS.update(data["route_points"])
        if isinstance(data.get("route_progress"), dict):
            ROUTE_PROGRESS.update(data["route_progress"])
        if isinstance(data.get("route_qr"), dict):
            ROUTE_QR.update(data["route_qr"])
        rows = data.get("analytics") or []
        ANALYTICS_ROWS = [r for r in rows if isinstance(r, dict) and "action" in r]
        if isinstance(data.get("daily_stats"), dict):
            DAILY_STATS.update(data["daily_stats"])
        else:
            city_intel.backfill_daily_from_rows(DAILY_STATS, ANALYTICS_ROWS)
        if isinstance(data.get("events_hub"), dict):
            EVENTS_HUB.update(data["events_hub"])
        events_hub.ensure_events_store({"events_hub": EVENTS_HUB})
        swept = events_hub.sweep_past_events(EVENTS_HUB)
        if swept:
            logger.info("Отброшено прошедших событий: %d", swept)
        if CHANNEL_ID:
            EVENTS_HUB["channel"] = CHANNEL_ID
        dups = fix_duplicate_passport_ids()
        if dups:
            logger.info("Исправлено совпадающих номеров паспортов: %d", dups)
        logger.info("Восстановлено: %d паспортов, %d действий", len(PASSPORTS), len(ANALYTICS_ROWS))
    except Exception as e:
        logger.warning("Не удалось загрузить состояние: %s", e)


def warn_insecure_files():
    if os.name != "posix":
        return
    candidates = [BASE_DIR / ".env", Path.cwd() / ".env", Path(STATE_FILE)]
    env_file = os.getenv("ENV_FILE")
    if env_file:
        candidates.append(Path(env_file))
    for path in dict.fromkeys(candidates):
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            continue
        if mode & 0o077:
            logger.warning("%s: права %03o — рекомендую chmod 600", path, mode)


# ────────────────────── аналитика ──────────────────────

ACTIVE_DAYS_KEEP = 60
# Кнопки меню бонусом за «живость» реферала не считаются
REFERRAL_MENU_ACTIONS = {"BTN_MAIN_MENU", "MAIN_MENU"}


def touch_activity(user_id, action: str):
    """Пишет день активности в паспорт. Аналитика режется до 2000 строк, паспорт — нет."""
    passport = PASSPORTS.get(user_id)
    if not isinstance(passport, dict):
        return
    today = datetime.now().strftime("%Y-%m-%d")
    days = passport.setdefault("active_days", [])
    if today not in days:
        days.append(today)
        del days[:-ACTIVE_DAYS_KEEP]
    if str(action) not in REFERRAL_MENU_ACTIONS and not str(action).startswith("START"):
        real = passport.setdefault("real_action_days", [])
        if today not in real:
            real.append(today)
            del real[:-ACTIVE_DAYS_KEEP]


def log_action(user_id, username, action):
    try:
        touch_activity(user_id, action)
        now_dt = datetime.now()
        city_intel.record_daily_rollup(DAILY_STATS, user_id, action, ts=now_dt)
        if not city_intel.is_sub_event(action):
            ANALYTICS_ROWS.append(
                {"date": now_dt.strftime("%Y-%m-%d %H:%M:%S"), "user_id": user_id, "username": username or "", "action": action}
            )
            if len(ANALYTICS_ROWS) > 2500:
                del ANALYTICS_ROWS[:-2000]
        logger.info("LOG %s %s %s", user_id, username, action)
        save_state()
    except Exception as e:
        logger.warning("Analytics error: %s", e)


# ────────────────────── паспорт / XP ──────────────────────

PASSPORTS: dict[int, dict] = {}
REFERRALS: dict[int, dict] = {}

# Shared with the TEST Mini App API to avoid a second copy of rank economics.
XP_LEVELS = passport_rules.XP_LEVELS
XP_RANKS = passport_rules.XP_RANKS
calculate_level = passport_rules.calculate_level
get_rank = passport_rules.get_rank


def get_progress_bar(xp: int) -> str:
    previous = 0
    for threshold in XP_LEVELS:
        if xp < threshold:
            progress = max(0, min(10, int((xp - previous) / (threshold - previous) * 10)))
            return "▓" * progress + "░" * (10 - progress)
        previous = threshold
    return "▓" * 10


def xp_to_next(xp: int) -> int:
    for threshold in XP_LEVELS:
        if xp < threshold:
            return threshold - xp
    return 0


# ────────────────────── City Code: грант и членство ──────────────────────
# Членство ≠ ранг. Ранг считается из XP и не продаётся (за оплату XP не даём — v1.1).
# Оплата клуба не требует 7000 XP. 7000 XP открывает грант: 365 дней без оплаты.
# Квота грантов — 10% мест транша (30 из 300): грант занимает обычное место.

CITYCODE_GRANT_XP = 7000
CITYCODE_GRANT_DAYS = env_int("CITYCODE_GRANT_DAYS", 365) or 365
CITYCODE_GRANT_QUOTA = env_int("CITYCODE_GRANT_QUOTA", 30) or 30
CITYCODE_GRANT_BUTTON = "🔑 Активировать 12 месяцев City Code"

CITYCODE_GRANT_TEXT = (
    "🔑 <b>Ранг City Code.</b> Ты больше года вёл город в боте.\n"
    "Можно войти в City Code без оплаты на 12 месяцев.\n"
    "Это не скидка и не токен. Это ключ за работу с городом."
)


def grants_claimed_count() -> int:
    return sum(1 for p in PASSPORTS.values() if isinstance(p, dict) and p.get("complimentary_claimed"))


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _log_xp(passport: dict, action: str, amount: int, actor: str = "system", meta=None):
    entry = {"ts": datetime.now().isoformat(timespec="seconds"), "action": action, "amount": int(amount), "actor": actor}
    if meta:
        entry["meta"] = meta
    log = passport.setdefault("xp_log", [])
    log.append(entry)
    if len(log) > 50:
        del log[:-50]


def maybe_unlock_citycode_grant(user_id: int) -> bool:
    """Вызывать после любого начисления. Первый переход через 7000 XP открывает грант.

    Повторно грант не выдаётся, даже если XP потом упал и снова вырос."""
    passport = PASSPORTS.get(user_id)
    if not passport:
        return False
    migrate_passport(passport)
    if passport["complimentary_granted"]:
        return False
    if passport["xp"] < CITYCODE_GRANT_XP:
        return False
    passport["complimentary_granted"] = True
    passport["complimentary_granted_at"] = datetime.now().isoformat()
    _log_xp(passport, "CITYCODE_GRANT_UNLOCKED", 0)
    save_state()
    logger.info("Ранг City Code: %s достиг %d XP — открыт грант на %d дней", user_id, CITYCODE_GRANT_XP, CITYCODE_GRANT_DAYS)
    _notify_citycode_grant(user_id)
    return True


def _notify_citycode_grant(user_id: int):
    """Мягкое уведомление о гранте: членство молча не включаем, нужна кнопка."""
    if bot is None:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=CITYCODE_GRANT_BUTTON, callback_data="claim_citycode")]]
    )

    async def _send():
        try:
            await bot.send_message(user_id, CITYCODE_GRANT_TEXT, reply_markup=kb, parse_mode="HTML")
        except Exception as e:
            logger.warning("Не удалось уведомить о гранте %s: %s", user_id, e)

    loop.create_task(_send())


def claim_citycode_grant(user) -> tuple[bool, str]:
    """Активация гранта пользователем. Возвращает (ok, message)."""
    user_id = user.id if hasattr(user, "id") else int(user)
    passport = PASSPORTS.get(user_id)
    if not passport:
        return False, "Паспорт не найден. Нажми /start — и он появится."
    migrate_passport(passport)
    if not passport["complimentary_granted"]:
        return False, f"Грант ещё не открыт. Ранг City Code — это {CITYCODE_GRANT_XP} XP."
    if passport["complimentary_claimed"]:
        return False, "Грант уже активирован. Второй раз он не выдаётся."
    if grants_claimed_count() >= CITYCODE_GRANT_QUOTA:
        return False, (
            f"Квота грантов этого транша ({CITYCODE_GRANT_QUOTA} мест) занята. "
            "Ранг остаётся за тобой, грант сработает, когда откроется следующий транш."
        )
    now = datetime.now()
    until = _parse_dt(passport.get("member_until"))
    if until and until > now:
        # Уже оплаченный MEMBER: оплату не сбрасываем, добавляем дни гранта к текущему сроку
        new_until = until + timedelta(days=CITYCODE_GRANT_DAYS)
        if passport.get("member_source") and passport["member_source"] != "xp_grant":
            passport["member_source"] = "mixed"
        else:
            passport["member_source"] = "xp_grant"
    else:
        new_until = now + timedelta(days=CITYCODE_GRANT_DAYS)
        passport["member_source"] = "xp_grant"
    passport["member_until"] = new_until.isoformat()
    if passport.get("status") != "PARTNER":
        passport["status"] = "MEMBER"
    passport["complimentary_claimed"] = True
    passport["complimentary_claimed_at"] = now.isoformat()
    _log_xp(passport, "CITYCODE_GRANT_CLAIMED", 0, actor="user")
    save_state()
    logger.info("Грант City Code активирован: %s, членство до %s", user_id, new_until.date())
    return True, (
        f"🔑 City Code открыт. Членство до {new_until.strftime('%Y-%m-%d')}.\n"
        "Это ключ за работу с городом, не покупка."
    )


def is_member_active(user_id: int) -> bool:
    passport = PASSPORTS.get(user_id)
    if not passport:
        return False
    until = _parse_dt(passport.get("member_until"))
    return bool(until and until > datetime.now())


def expire_memberships():
    """Срок вышел и нет partner → статус обратно в GUEST. Ранг (XP) не трогаем."""
    now = datetime.now()
    changed = False
    for uid, passport in PASSPORTS.items():
        if passport.get("status") != "MEMBER":
            continue
        if passport.get("partner"):
            continue
        until = _parse_dt(passport.get("member_until"))
        if until and until > now:
            continue
        passport["status"] = "GUEST"
        changed = True
        logger.info("Членство истекло: %s — статус снова GUEST, ранг не тронут", uid)
    if changed:
        save_state()


def set_member(user_id: int, days: int, source: str = "paid") -> bool:
    """Ручное включение/продление членства (оплата, партнёрство). Ранг не трогаем."""
    passport = PASSPORTS.get(user_id)
    if not passport:
        return False
    migrate_passport(passport)
    now = datetime.now()
    until = _parse_dt(passport.get("member_until"))
    base = until if until and until > now else now
    passport["member_until"] = (base + timedelta(days=int(days))).isoformat()
    if source == "partner":
        passport["partner"] = True
        passport["status"] = "PARTNER"
    elif passport.get("status") != "PARTNER":
        passport["status"] = "MEMBER"
    current = passport.get("member_source")
    passport["member_source"] = source if current in (None, source) else "mixed"
    # Без member_plan forget_user не поймёт, что человек платил, и удалит
    # паспорт целиком вместо обезличивания → теряется след оплаты на 5 лет
    # (требование по ПДн). migrate_passport ставит None, поэтому setdefault молчит.
    if not passport.get("member_plan"):
        passport["member_plan"] = source if source in ("basic", "founder") else "basic"
    save_state()
    logger.info("Членство: %s +%s дней (source=%s) до %s", user_id, days, source, passport["member_until"])
    return True


def revoke_xp(user_id: int, amount: int, reason: str) -> bool:
    """Антифарм: админ снимает XP. Пишем в passport['xp_revoked']."""
    passport = PASSPORTS.get(user_id)
    if not passport:
        return False
    migrate_passport(passport)
    amount = max(0, int(amount))
    passport["xp"] = max(0, passport["xp"] - amount)
    passport["xp_revoked"].append({"ts": datetime.now().isoformat(), "amount": amount, "reason": reason})
    _log_xp(passport, "XP_REVOKED", -amount, actor="admin", meta={"reason": reason})
    save_state()
    logger.info("Снято %d XP у %s: %s", amount, user_id, reason)
    return True


def make_passport_id(user_id: int) -> str:
    """CC-последние 6 цифр ID; при совпадении с чужим паспортом — 8 цифр, затем полный ID."""
    taken = {p.get("passport_id") for uid, p in PASSPORTS.items() if uid != user_id and isinstance(p, dict)}
    digits = str(abs(int(user_id)))
    for n in (6, 8, len(digits)):
        candidate = f"CC-{digits[-n:].zfill(6)}"
        if candidate not in taken:
            return candidate
    return f"CC-{digits}"


def fix_duplicate_passport_ids() -> int:
    """Старые паспорта могли получить одинаковый CC-xxxxxx. Первый по дате создания сохраняет номер."""
    seen: dict[str, int] = {}
    fixed = 0
    for uid, p in sorted(PASSPORTS.items(), key=lambda kv: str(kv[1].get("created_at") or "")):
        pid = p.get("passport_id")
        if pid in seen or not pid or pid == "CC-000000":
            p["passport_id"] = make_passport_id(uid)
            fixed += 1
        seen[p["passport_id"]] = uid
    return fixed


def create_passport_if_not_exists(user):
    if user.id in PASSPORTS:
        migrate_passport(PASSPORTS[user.id])
        return
    passport = migrate_passport(
        {
            "name": user.full_name,
            "username": user.username or "",
            "xp": 10,
            "passport_id": make_passport_id(user.id),
            "cohort": SETTINGS.get("default_cohort", "beta"),
        }
    )
    _log_xp(passport, "PASSPORT_CREATED", 10)
    PASSPORTS[user.id] = passport
    save_state()
    logger.info("Паспорт создан: %s (+10 XP)", user.full_name)


def get_ref_link(user_id: int) -> str:
    """Реф-ссылка по номеру паспорта: t.me/SevastopolAIBot?start=CC-069921

    Номер паспорта человек видит у себя в City Passport, поэтому в ссылке
    понятно, чья она. Старые ссылки ref_<telegram_id> тоже работают.
    """
    passport = PASSPORTS.get(user_id)
    pid = (passport or {}).get("passport_id") if isinstance(passport, dict) else None
    if pid and pid != "CC-000000":
        return f"https://t.me/SevastopolAIBot?start={pid}"
    return f"https://t.me/SevastopolAIBot?start=ref_{user_id}"


def resolve_referrer(payload: str) -> int | None:
    """Находит Telegram ID по номеру паспорта из ссылки."""
    if not payload:
        return None
    key = payload.strip().upper()
    for uid, p in PASSPORTS.items():
        if isinstance(p, dict) and str(p.get("passport_id", "")).upper() == key:
            return uid
    return None


REFERRAL_XP = 25
REFERRAL_BONUS_XP = 40
REFERRAL_BONUS_DAYS = 7


async def process_referral(new_user_id: int, referrer_id: int, *, is_new_user: bool = True):
    """+25 рефереру — только если по ссылке пришёл НОВЫЙ человек (паспорта ещё не было)."""
    if not is_new_user or referrer_id == new_user_id or new_user_id in REFERRALS:
        return
    if referrer_id not in PASSPORTS:
        return
    REFERRALS[new_user_id] = {"referrer": referrer_id, "date": datetime.now().isoformat(), "bonus_given": False}
    if referrer_id in PASSPORTS:
        PASSPORTS[referrer_id]["xp"] += REFERRAL_XP
        _log_xp(migrate_passport(PASSPORTS[referrer_id]), "REFERRAL_JOIN", REFERRAL_XP)
        maybe_unlock_citycode_grant(referrer_id)
        logger.info("+%d XP рефералу %d", REFERRAL_XP, referrer_id)
    save_state()




def referral_activity_ok(new_id: int, ref_date: datetime) -> bool:
    """Антифарм: бонус +40 только если у реферала за первые 7 дней есть
    активность минимум в 3 разных календарных дня и не только кнопка меню."""
    window_end = ref_date + timedelta(days=REFERRAL_BONUS_DAYS)
    days: set[str] = set()
    has_real_action = False
    lo, hi = ref_date.strftime("%Y-%m-%d"), window_end.strftime("%Y-%m-%d")
    passport = PASSPORTS.get(new_id)
    if isinstance(passport, dict):
        days |= {d for d in passport.get("active_days", []) if lo <= d <= hi}
        has_real_action = any(lo <= d <= hi for d in passport.get("real_action_days", []))
    for row in ANALYTICS_ROWS:
        if row.get("user_id") != new_id:
            continue
        try:
            ts = datetime.strptime(str(row.get("date", "")), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if not (ref_date <= ts <= window_end):
            continue
        days.add(ts.strftime("%Y-%m-%d"))
        if str(row.get("action", "")) not in REFERRAL_MENU_ACTIONS:
            has_real_action = True
    return len(days) >= 3 and has_real_action


async def check_referral_bonuses():
    today = datetime.now()
    for new_id, info in list(REFERRALS.items()):
        if isinstance(info, int):
            continue
        if info.get("bonus_given"):
            continue
        try:
            ref_date = datetime.fromisoformat(info["date"])
        except Exception:
            continue
        if (today - ref_date).days < REFERRAL_BONUS_DAYS:
            continue
        if not referral_activity_ok(new_id, ref_date):
            logger.info("Реферал %d не прошёл антифарм: бонус +%d не выдан", new_id, REFERRAL_BONUS_XP)
            continue
        ref_id = info.get("referrer")
        if ref_id in PASSPORTS:
            PASSPORTS[ref_id]["xp"] += REFERRAL_BONUS_XP
            _log_xp(migrate_passport(PASSPORTS[ref_id]), "REFERRAL_ALIVE_7D", REFERRAL_BONUS_XP)
            info["bonus_given"] = True
            maybe_unlock_citycode_grant(ref_id)
            save_state()
            logger.info("+%d XP: реферал %d активен %d+ дней", REFERRAL_BONUS_XP, new_id, REFERRAL_BONUS_DAYS)
            try:
                await bot.send_message(
                    ref_id,
                    f"🎉 Твой друг в боте уже неделю и активно гуляет по городу! Тебе начислено <b>+{REFERRAL_BONUS_XP} XP</b>.",
                    parse_mode="HTML",
                )
            except Exception:
                pass


# v1.1: кнопки дают привычку, а не ранг. Каждая — раз в день, сумма за день ≤ DAILY_ACTIVITY_CAP.
# Сырое предложение места = 0: XP приходит, когда место принято (PLACE_ACCEPTED).
XP_ACTIVITY_REWARDS = {
    "BTN_MAIN_MENU": 1,
    "BTN_FOOD": 2,
    "BTN_LOCATIONS": 2,
    "BTN_ROUTES": 2,
    "BTN_EVENTS": 2,
    "NEARBY_FOOD": 1,
    "GEO_FIND": 1,
    "SUGGEST_PLACE": 0,
}
DAILY_ACTIVITY_CAP = 10


def award_activity_xp(user, action: str) -> int:
    amount = XP_ACTIVITY_REWARDS.get(action)
    if not amount:
        return 0
    create_passport_if_not_exists(user)
    passport = PASSPORTS[user.id]
    today = datetime.now().strftime("%Y-%m-%d")
    daily = passport.setdefault("daily_xp", {})
    for old_day in [d for d in list(daily.keys()) if d < today]:
        daily.pop(old_day, None)
    day_actions = daily.get(today, {})
    if action in day_actions:
        return 0
    amount = min(amount, DAILY_ACTIVITY_CAP - sum(day_actions.values()))
    if amount <= 0:
        return 0
    day_actions[action] = amount
    daily[today] = day_actions
    passport["xp"] += amount
    maybe_unlock_citycode_grant(user.id)
    save_state()
    logger.info("+%d XP %s (%s) → %d", amount, user.full_name, action, passport["xp"])
    return amount


def xp_today(user_id: int) -> int:
    passport = PASSPORTS.get(user_id)
    if not passport:
        return 0
    today = datetime.now().strftime("%Y-%m-%d")
    return sum(passport.get("daily_xp", {}).get(today, {}).values())


# ────────────────────── verified XP: подтверждённые действия ──────────────────────
# Эти действия НЕ сидят в дневном лимите кнопок, но имеют свои лимиты.
# Крупные начисления — только за подтверждённые (модерация/админ) действия.
# XP не конвертируется в рубли, долю, ЦФА или скидку партнёра.

XP_VERIFIED_REWARDS = {
    # Слой города / UGC (сырой саджест SUGGEST_PLACE=5 живёт в XP_ACTIVITY_REWARDS, 1/день)
    "PLACE_ACCEPTED": 100,  # за место, после модерации (v1.2: регулярный вкладчик берёт 7000 XP примерно за год)
    "PLACE_FIX_ACCEPTED": 15,  # правка фото/координат, max 3/день
    "ROUTE_ACCEPTED": 150,  # за принятый маршрут
    "REVIEW_ACCEPTED": 15,  # отзыв с фактом, max 2/день
    # Слой City Code
    "CLUB_APPLY": 20,  # 1 раз, заявка отправлена
    # v1.1: CLUB_PAID_MONTH удалён (членство только годовое), за оплату XP не даём — ранг не продаётся
    "CLUB_PAID_YEAR": 0,
    "EVENT_CHECKIN": 100,  # 1/событие, только чекин хостом
    "MEMBER_REFERRAL_PAID": 120,  # привёл человека, который оплатил клуб; max 6 за 365 дней
    "PARTNER_NODE_CONNECTED": 200,  # 1 раз на точку, админ подтвердил
    "PARTNER_NODE_30D": 80,  # раз в 30 дней, если узел жив
    # Слой курса
    "BOOK_PURCHASED": 0,  # v1.1: покупка — не вклад, XP не даём
    # Слой ЦФА — только админ/ручной вызов, суммы в паспорте не светим
    "CFA_CALL": 30,
    "CFA_REVIEW_PAID": 0,  # v1.1: оплата — не XP
    "CFA_ISSUED": 0,
    "CFA_COUPON_PAID": 0,
}

VERIFIED_DAILY_LIMITS = {"PLACE_FIX_ACCEPTED": 3, "REVIEW_ACCEPTED": 2}
VERIFIED_ONCE_ACTIONS = {"CLUB_APPLY", "BOOK_PURCHASED"}
VERIFIED_COOLDOWN_DAYS = {"CLUB_PAID_YEAR": 365}
MEMBER_REFERRAL_PAID_MAX_PER_YEAR = 6
MEMBER_REFERRAL_PAID_DAYS = 30  # +30 дней членства рефереру за каждого оплатившего (если он сам участник)
CFA_ACTIONS = {"CFA_CALL", "CFA_REVIEW_PAID", "CFA_ISSUED", "CFA_COUPON_PAID"}


def _verified_cooldown_ok(passport: dict, action: str, days: int) -> bool:
    last = passport.setdefault("verified_last", {}).get(action)
    if last:
        parsed = _parse_dt(last)
        if parsed and (datetime.now() - parsed).days < days:
            return False
    passport["verified_last"][action] = datetime.now().isoformat()
    return True


def award_verified_xp(user, action: str, *, actor: str = "system", meta=None) -> int:
    """Начисление за подтверждённые действия (модерация, оплата, чекин, узлы).

    `user` — объект с .id (создаём паспорт при необходимости) или голый user_id
    (паспорт должен уже существовать). Возвращает начисленную сумму (0 = отказ)."""
    amount = XP_VERIFIED_REWARDS.get(action)
    if amount is None:
        logger.warning("Неизвестное verified-действие: %s", action)
        return 0
    if amount == 0:
        logger.info("Действие %s в v1.1 не даёт XP", action)
        return 0
    meta = meta or {}
    if action in CFA_ACTIONS and actor != "admin":
        logger.warning("ЦФА-действие %s начисляет только админ", action)
        return 0
    if hasattr(user, "id"):
        create_passport_if_not_exists(user)
        user_id = user.id
    else:
        user_id = int(user)
    passport = PASSPORTS.get(user_id)
    if not passport:
        logger.warning("Паспорта %s нет — XP за %s не начислен", user_id, action)
        return 0
    migrate_passport(passport)
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")

    # одноразовые действия
    if action in VERIFIED_ONCE_ACTIONS and action in passport["verified_once"]:
        logger.info("Действие %s у %s уже было — повторно не начисляем", action, user_id)
        return 0
    # свои дневные лимиты (не общий лимит кнопок)
    daily_limit = VERIFIED_DAILY_LIMITS.get(action)
    vdaily = passport["verified_daily"]
    for old_day in [d for d in list(vdaily.keys()) if d < today]:
        vdaily.pop(old_day, None)
    if daily_limit is not None and vdaily.get(today, {}).get(action, 0) >= daily_limit:
        logger.info("Лимит %s/день по %s у %s исчерпан", daily_limit, action, user_id)
        return 0
    # кулдауны: оплаченный цикл / год
    cooldown = VERIFIED_COOLDOWN_DAYS.get(action)
    if cooldown is not None and not _verified_cooldown_ok(passport, action, cooldown):
        logger.info("Кулдаун по %s у %s ещё не прошёл", action, user_id)
        return 0
    # оплативший реферал: не больше 6 за 365 дней
    if action == "MEMBER_REFERRAL_PAID":
        year_ago = now - timedelta(days=365)
        stamps = passport.setdefault("member_referral_paid_ts", [])
        stamps[:] = [t for t in stamps if (_parse_dt(t) or now) > year_ago]
        if len(stamps) >= MEMBER_REFERRAL_PAID_MAX_PER_YEAR:
            logger.info("Лимит %d оплативших рефералов за год у %s", MEMBER_REFERRAL_PAID_MAX_PER_YEAR, user_id)
            return 0
    # чекин: одно событие — один раз, только чекин хостом
    if action == "EVENT_CHECKIN":
        event_id = str(meta.get("event_id") or "").strip()
        if not event_id:
            logger.info("EVENT_CHECKIN без event_id — 0")
            return 0
        if any(c.get("event_id") == event_id for c in passport["checkins"]):
            return 0
        passport["checkins"].append({"event_id": event_id, "ts": now.isoformat()})
    # партнёрский узел: 1 раз на точку
    if action == "PARTNER_NODE_CONNECTED":
        node_id = str(meta.get("node_id") or "").strip()
        if not node_id:
            logger.info("PARTNER_NODE_CONNECTED без node_id — 0")
            return 0
        if any(n.get("node_id") == node_id for n in passport["partner_nodes"]):
            return 0
        passport["partner_nodes"].append({"node_id": node_id, "connected_at": now.isoformat(), "last_alive_award": None})
        passport["partner"] = True
        passport["status"] = "PARTNER"
    # живой узел: раз в 30 дней на точку
    if action == "PARTNER_NODE_30D":
        node_id = str(meta.get("node_id") or "").strip()
        node = next((n for n in passport["partner_nodes"] if n.get("node_id") == node_id), None)
        if node is None:
            logger.info("PARTNER_NODE_30D: узел %s не подключён — 0", node_id)
            return 0
        # отсчёт с последней награды, а если её не было — с подключения узла
        last = _parse_dt(node.get("last_alive_award")) or _parse_dt(node.get("connected_at"))
        if last and (now - last).days < 30:
            return 0
        node["last_alive_award"] = now.isoformat()

    if action == "CLUB_APPLY":
        passport["club_applied_at"] = now.isoformat()
    if action == "PLACE_ACCEPTED":
        passport["accepted_places"] = int(passport.get("accepted_places") or 0) + 1
    if action == "MEMBER_REFERRAL_PAID":
        passport["paid_member_referrals"] = int(passport.get("paid_member_referrals") or 0) + 1
        passport.setdefault("member_referral_paid_ts", []).append(now.isoformat())

    if action in VERIFIED_ONCE_ACTIONS:
        passport["verified_once"].append(action)
    if daily_limit is not None:
        day = vdaily.setdefault(today, {})
        day[action] = day.get(action, 0) + 1

    passport["xp"] += amount
    _log_xp(passport, action, amount, actor=actor, meta=meta or None)
    maybe_unlock_citycode_grant(user_id)
    save_state()
    logger.info("+%d XP (verified %s, actor=%s) → %d у %s", amount, action, actor, passport["xp"], user_id)
    return amount


def handle_book_purchased(user_id: int) -> int:
    """Хук слоя курса. Вызовов из хаба пока нет — оставлен как точка интеграции."""
    return award_verified_xp(user_id, "BOOK_PURCHASED", actor="system")


# ────────────────────── вспомогательное ──────────────────────

bot: Bot | None = None
cache_task: asyncio.Task | None = None
maintenance_task: asyncio.Task | None = None
dp = Dispatcher()


@dp.errors()
async def global_error_handler(event: types.ErrorEvent):
    """Ловит любую необработанную ошибку: бот живёт дальше, человек видит ответ."""
    exc = event.exception
    logger.exception("Необработанная ошибка: %s", exc)
    update = event.update
    try:
        msg = update.message or (update.callback_query.message if update.callback_query else None)
        if update.callback_query:
            await update.callback_query.answer(
                "Упс, что-то пошло не так. Попробуй ещё раз 🙏", show_alert=True)
        elif msg:
            await msg.answer("Упс, что-то пошло не так. Попробуй ещё раз 🙏")
    except Exception:
        pass
    return True


@dp.update.outer_middleware()
async def flood_middleware(handler, event, data):
    """Режет флуд до того, как он дойдёт до логики: бот не тратит силы зря."""
    user = getattr(event, "from_user", None)
    if user is not None:
        admins = all_admin_ids()
        if not admins or user.id not in admins:
            if flood_limited(user.id):
                logger.warning("Флуд от %s — апдейт отброшен", user.id)
                return None
    return await handler(event, data)

# живая карта: свои маршруты «быстрый» и «живой» из локального сервиса.
# Регистрирую сразу после создания dp — до обработчиков, которые ловят всё подряд.
alive_map.register(dp, get_places=get_places_from_sheet, pick=pick)

main_reply_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🏠 Главное меню"), KeyboardButton(text="💬 Связь")],
        [KeyboardButton(text="🛂 City Passport")],
        [KeyboardButton(text="👥 Пригласить друга")],
    ],
    resize_keyboard=True,
    is_persistent=True,
)


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def strip_html(text) -> str:
    return re.sub(r"<[^>]+>", "", str(text))


def clean_url(value) -> str:
    s = str(value).strip()
    if not s or s.lower() in ("nan", "none", "nat"):
        return ""
    if not s.startswith(("http://", "https://")):
        if "." in s.split("/")[0]:
            s = "https://" + s
        else:
            return ""
    return s


def is_direct_image_url(url: str) -> bool:
    if not url:
        return False
    host = url.split("/")[2].lower() if url.count("/") >= 2 else url.lower()
    if any(d in host for d in ("t.me", "telegram.me", "telegram.dog")):
        return False
    return True


def calculate_distance(lat1, lon1, lat2, lon2):
    R = 6371000
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def parse_cat_index(data: str):
    parts = data.split("_")
    return "_".join(parts[2:-1]), int(parts[-1])


def parse_foodnear(data: str):
    parts = data.split("_")
    return parts[1], "_".join(parts[2:-1]), int(parts[-1])


def style_inline_markup(markup):
    """Добавляет нативные стили Bot API 9.4, не меняя текст и действие кнопки."""
    if not isinstance(markup, InlineKeyboardMarkup):
        return markup
    rows = []
    for row in markup.inline_keyboard:
        styled_row = []
        for button in row:
            if button.style:
                styled_row.append(button)
                continue
            label = (button.text or "").strip().lower()
            if any(word in label for word in ("удалить", "отклонить", "отмена", "✖", "убрать")):
                style = "danger"
            elif any(word in label for word in ("проверить", "подтвердить", "сохранить", "принять", "✅")):
                style = "success"
            elif any(word in label for word in ("назад", "меню", "списком", "◀", "▶", "вперед", "вперёд")):
                style = None
            elif button.callback_data or button.url or button.web_app:
                style = "primary"
            else:
                style = None
            styled_row.append(button.model_copy(update={"style": style}) if style else button)
        rows.append(styled_row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _edit_or_reply_plain(call: types.CallbackQuery, text: str, reply_markup):
    reply_markup = style_inline_markup(reply_markup)
    msg = call.message
    try:
        if msg.photo:
            await msg.delete()
            await msg.answer(text=text, reply_markup=reply_markup, parse_mode="HTML")
        else:
            await msg.edit_text(text=text, reply_markup=reply_markup, parse_mode="HTML")
    except Exception as e:
        logger.warning("edit_or_reply_text failed: %s", e)
        try:
            await msg.answer(text=strip_html(text)[:1000], reply_markup=reply_markup)
        except Exception:
            pass


async def edit_or_reply_visual(call: types.CallbackQuery, text: str, reply_markup,
                               *, title: str, kicker: str = "ГОРОДСКОЙ ГИД"):
    """Карточный вариант существующего экрана; текст и keyboard остаются прежними.

    Визуал — только обложка. При длинной подписи, ошибке рендера или ошибке
    Telegram возвращаемся к прежнему текстовому экрану.
    """
    reply_markup = style_inline_markup(reply_markup)
    if len(text) > 980:
        await _edit_or_reply_plain(call, text, reply_markup)
        return
    try:
        data = card_art.render_banner(title=title, kicker=kicker, plate_seed=title)
        if not data:
            await _edit_or_reply_plain(call, text, reply_markup)
            return
        photo = BufferedInputFile(data, filename="city-card.jpg")
        msg = call.message
        if msg.photo:
            await msg.edit_media(
                media=InputMediaPhoto(media=photo, caption=text, parse_mode="HTML"),
                reply_markup=reply_markup,
            )
        else:
            await msg.answer_photo(photo=photo, caption=text, reply_markup=reply_markup,
                                   parse_mode="HTML")
            await msg.delete()
    except Exception as e:
        logger.warning("visual card failed (%s) — text fallback", e)
        await _edit_or_reply_plain(call, text, reply_markup)


async def edit_or_reply_text(call: types.CallbackQuery, text: str, reply_markup):
    """Общий путь экранов: карточная обложка + тот же текст + те же кнопки."""
    plain = strip_html(text).strip()
    heading = next((line.strip() for line in plain.splitlines() if line.strip()), "Севастополь")
    heading = heading[:48].strip()
    await edit_or_reply_visual(
        call, text, reply_markup, title=heading,
        kicker="ГОРОДСКОЙ ГИД · СЕВАСТОПОЛЬ",
    )


async def send_visual_message(message: types.Message, text: str, reply_markup,
                              *, title: str, kicker: str = "ГОРОДСКОЙ ГИД",
                              rows: list[tuple[str, str]] | None = None):
    """Отправляет карточку с исходным сообщением; при сбое — исходный текст."""
    reply_markup = style_inline_markup(reply_markup)
    if len(text) <= 980:
        try:
            if rows:
                data = card_art.render_widget_card(title, kicker, rows, plate_seed=title)
            else:
                data = card_art.render_banner(title=title, kicker=kicker, plate_seed=title)
            if data:
                return await message.answer_photo(
                    photo=BufferedInputFile(data, filename="city-card.jpg"),
                    caption=text, reply_markup=reply_markup, parse_mode="HTML",
                )
        except Exception as e:
            logger.warning("visual message failed (%s) — text fallback", e)
    return await message.answer(text, reply_markup=reply_markup, parse_mode="HTML")


def yandex_maps_url(coords: str) -> str:
    return f"https://yandex.ru/maps/?text={urllib.parse.quote(coords.replace(' ', ''))}"


def _truncate_for_caption(text: str, limit: int = 1000) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


# Эмодзи и мусор, которые люди ставят прямо в ячейки таблицы.
# Бот рисует свои иконки, поэтому чужие надо убрать — иначе «📍 📍 Адрес».
_FIELD_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u2460-\u24FF"
    "\u2500-\u27BF\u2900-\u297F\u2B00-\u2BFF\u3030\u303D\u3297\u3299"
    "\uFE0F\u20E3\u2122\u2139]+"
)


def clean_field(value, *, multiline: bool = False) -> str:
    """Убирает эмодзи и лишние пробелы из ячейки.

    multiline=True — сохраняет переводы строк (график работы, описания).
    """
    text = str(value or "")
    if text.strip().lower() in ("nan", "none", "nat"):
        return ""
    text = _FIELD_EMOJI_RE.sub(" ", text).replace("\u00a0", " ")
    if multiline:
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
        return "\n".join(ln for ln in lines if ln).strip()
    return re.sub(r"\s+", " ", text).strip()


def clean_bullets(value) -> str:
    """Описание списком: снимает маркеры-галочки, делает аккуратные «•»."""
    text = str(value or "")
    if text.strip().lower() in ("nan", "none", "nat"):
        return ""
    lines = []
    for raw in text.replace("\u00a0", " ").split("\n"):
        ln = re.sub(r"^[\s\u2705\u2714\u2611\u2713\u2022\-–—*·.\uFE0F]+", "", raw)
        ln = re.sub(r"^[\s\uFE0F]+", "", ln)  # хвост от снятой галочки
        ln = re.sub(r"\s+", " ", ln).strip()
        if ln:
            lines.append(ln)
    if not lines:
        return ""
    if len(lines) == 1:
        return lines[0]
    return "\n".join(f"• {ln}" for ln in lines)


WORK_TIME_KEYS = ("Время работы", "Bремя работы")
VK_KEYS = ("Вконтакте", "Bконтакте")

CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096


def fit_caption(head: str, description: str, desc_prefix: str) -> str:
    body = head + desc_prefix + esc(description) if description else head
    if len(body) <= CAPTION_LIMIT:
        return body
    budget = CAPTION_LIMIT - len(head) - len(desc_prefix) - 1
    if budget <= 30:
        return _truncate_for_caption(head, CAPTION_LIMIT)
    return head + desc_prefix + esc(description[:budget]).rstrip() + "…"


# ────────────────────── карусели ──────────────────────

# ────────────────────── ПЕРЕСЫЛКА КАРТОЧКИ ──────────────────────
# Кнопка «Скинуть другу» не может отдать фото: Telegram через share/url
# передаёт только текст. Поэтому бот присылает ОТДЕЛЬНУЮ карточку —
# с фото, описанием и реф-ссылкой человека. Её и пересылают.

def _short_hash(text: str) -> str:
    """Короткий код записи: чтобы открыть именно эту точку, а не тёзку."""
    return hashlib.sha1(str(text).encode("utf-8")).hexdigest()[:8]


def _card_key(item: dict) -> str:
    return _short_hash(f"{pick(item, 'Название')}|{pick(item, 'Адрес')}")


def _share_button(kind: str, item: dict) -> InlineKeyboardButton:
    key = _card_key(item) if kind != "e" else str(item.get("id", ""))[:10]
    return InlineKeyboardButton(text="📤 Скинуть другу", callback_data=f"shr_{kind}_{key}")


def share_card_text(kind: str, item: dict, user_id: int) -> str:
    """Текст карточки для пересылки. Ровно, с отступами, с реф-ссылкой внизу."""
    name = clean_field(pick(item, "Название", default="Место"))
    address = clean_field(pick(item, "Адрес"))
    district = clean_field(pick(item, "Район"))
    coords = pick(item, "Координаты")
    phone = clean_field(pick(item, "Телефон"))
    work_time = clean_field(pick(item, *WORK_TIME_KEYS), multiline=True)
    description = clean_bullets(pick(item, "Описание"))
    orientir = clean_field(pick(item, "Ориентир"))
    duration = clean_field(pick(item, "Длительность", "Длина", "Длина/Время"))
    difficulty = clean_field(pick(item, "Сложность"))

    blocks = []
    if kind == "f":
        head = f"☕️ {name}"
        where = f"{address} ({district})" if district else address
        if where:
            blocks.append(f"📍 {where}")
        if phone:
            blocks.append(f"📞 {phone}")
        if work_time:
            blocks.append(f"🕒 {work_time}")
    elif kind == "l":
        head = f"📍 {name}"
        if orientir:
            blocks.append(f"🗺 {orientir}")
    else:
        head = f"🗺 {name}"
        meta = " · ".join(x for x in (duration, difficulty) if x)
        if meta:
            blocks.append(f"⏱ {meta}")

    if description:
        blocks.append(f"💬 {description}")

    body = head
    if blocks:
        body += "\n\n" + "\n\n".join(blocks)
    body += f"\n\n👉 Открыть в боте: {get_ref_link(user_id)}"
    return body


def create_carousel_card(places, index: int, category_key: str, user_id=None):
    if not places or index < 0 or index >= len(places):
        return "Заведение не найдено", None, None
    item = places[index]
    total = len(places)
    name = clean_field(pick(item, "Название", default="Без названия"))
    raw_photo = clean_url(pick(item, "Ссылка на фото"))
    photo_url = raw_photo if is_direct_image_url(raw_photo) else ""
    description = clean_bullets(pick(item, "Описание"))
    address = clean_field(pick(item, "Адрес")) or "Адрес не указан"
    district = clean_field(pick(item, "Район"))
    coords = pick(item, "Координаты")
    phone = clean_field(pick(item, "Телефон"))
    work_time = clean_field(pick(item, *WORK_TIME_KEYS), multiline=True)

    distance_block = ""
    if "distance" in item:
        dist = item["distance"]
        if dist < 1000:
            distance_block = f"\n📍 <b>Расстояние до вас:</b> ~{int(dist)} м"
        else:
            distance_block = f"\n📍 <b>Расстояние до вас:</b> ~{dist / 1000:.1f} км"

    address_text = f"{address} ({district})" if district else address
    if coords:
        address_block = f"📍 <b>Адрес:</b> {esc(address_text)} — <a href='{yandex_maps_url(coords)}'>🗺 Показать на карте</a>{distance_block}"
    else:
        address_block = f"📍 <b>Адрес:</b> {esc(address_text)}{distance_block}"

    head = f"<b>{esc(name)}</b>\n\n{address_block}\n\n"
    if work_time:
        head += f"🕒 <b>Время работы:</b> {esc(work_time)}\n\n"
    if phone:
        head += f"📞 <b>Телефон:</b> {esc(phone)}\n\n"

    desc_prefix = "💬 <b>О заведении:</b>\n"
    if photo_url:
        text = fit_caption(head, description, desc_prefix)
    else:
        text = head + (desc_prefix + esc(description) if description else "")

    inline_keyboard = []
    site_url = clean_url(pick(item, "Сайт"))
    if site_url:
        inline_keyboard.append([InlineKeyboardButton(text="🌐 Еще и сайт есть", url=site_url)])

    social_row = []
    for label, value in (
        ("👥 ВКонтакте", clean_url(pick(item, *VK_KEYS))),
        ("📱 Telegram", clean_url(pick(item, "Telegram"))),
        ("📸 Instagram", clean_url(pick(item, "Instagram"))),
    ):
        if value:
            social_row.append(InlineKeyboardButton(text=label, url=value))
    if social_row:
        inline_keyboard.append(social_row)

    inline_keyboard.append([_share_button("f", item)])

    prev_index = (index - 1) % total
    next_index = (index + 1) % total
    inline_keyboard.append(
        [
            InlineKeyboardButton(text="⬅️ Назад", callback_data=f"page_{category_key}_{prev_index}"),
            InlineKeyboardButton(text=f"🔹 {index + 1} / {total} 🔹", callback_data="keep_calm"),
            InlineKeyboardButton(text="Вперед ➡️", callback_data=f"page_{category_key}_{next_index}"),
        ]
    )
    inline_keyboard.append([InlineKeyboardButton(text="🎲 Случайное место", callback_data=f"rnd_{category_key}")])
    _report_name = name[:52]
    inline_keyboard.append([InlineKeyboardButton(
        text="🚫 Этого больше нет",
        callback_data=check_callback_data(f"report_place|{_report_name}"),
    )])
    if category_key == "nearfood":
        inline_keyboard.append([InlineKeyboardButton(text="🔙 Назад", callback_data="nearfood_back")])
    else:
        inline_keyboard.append([InlineKeyboardButton(text="🔙 Вернуться к фильтрам", callback_data=f"back_to_cat_{category_key}")])

    return text, InlineKeyboardMarkup(inline_keyboard=inline_keyboard), photo_url


def create_location_carousel(places, index: int, category_key: str, user_id=None):
    if not places or index < 0 or index >= len(places):
        return "Локация не найдена", None, None
    item = places[index]
    total = len(places)
    name = clean_field(pick(item, "Название", default="Без названия"))
    raw_photo = clean_url(pick(item, "Ссылка на фото"))
    photo_url = raw_photo if is_direct_image_url(raw_photo) else ""
    description = clean_bullets(pick(item, "Описание"))
    orientir = clean_field(pick(item, "Ориентир")) or "Не указан"
    coords = pick(item, "Координаты")

    head = f"📍 <b>{esc(name)}</b>\n\n🗺 <b>Ориентир:</b> {esc(orientir)}\n\n"
    desc_prefix = "💬 <b>Описание:</b>\n"
    if photo_url:
        text = fit_caption(head, description, desc_prefix)
    else:
        text = head + (desc_prefix + esc(description) if description else "")

    inline_keyboard = []
    if coords:
        inline_keyboard.append([InlineKeyboardButton(text="🗺 Открыть карту", url=yandex_maps_url(coords))])
        inline_keyboard.append([InlineKeyboardButton(text="🍔 Съестное рядом", callback_data=f"foodnear_loc_{category_key}_{index}")])

    inline_keyboard.append([_share_button("l", item)])

    prev_index = (index - 1) % total
    next_index = (index + 1) % total
    inline_keyboard.append(
        [
            InlineKeyboardButton(text="⬅️ Назад", callback_data=f"loc_page_{category_key}_{prev_index}"),
            InlineKeyboardButton(text=f"🔹 {index + 1} / {total} 🔹", callback_data="keep_calm"),
            InlineKeyboardButton(text="Вперед ➡️", callback_data=f"loc_page_{category_key}_{next_index}"),
        ]
    )
    inline_keyboard.append([InlineKeyboardButton(text="🎲 Случайная локация", callback_data=f"rnd_loc_{category_key}")])
    inline_keyboard.append([InlineKeyboardButton(text="🔙 К категориям локаций", callback_data="loc_menu")])

    return text, InlineKeyboardMarkup(inline_keyboard=inline_keyboard), photo_url


def create_route_carousel(places, index: int, category_key: str, user_id=None):
    if not places or index < 0 or index >= len(places):
        return "Маршрут не найден", None, None
    item = places[index]
    total = len(places)
    name = clean_field(pick(item, "Название", default="Без названия"))
    raw_photo = clean_url(pick(item, "Ссылка на фото"))
    photo_url = raw_photo if is_direct_image_url(raw_photo) else ""
    description = clean_bullets(pick(item, "Описание"))
    duration = clean_field(pick(item, "Длина/Время")) or "Не указано"
    difficulty = clean_field(pick(item, "Сложность")) or "Не указана"
    map_url = clean_url(pick(item, "Ссылка на карту"))
    coords = pick(item, "Координаты")

    head = f"🗺 <b>{esc(name)}</b>\n\n⏱ <b>Длина/Время:</b> {esc(duration)}\n📊 <b>Сложность:</b> {esc(difficulty)}\n\n"
    desc_prefix = "📝 <b>Маршрут:</b>\n"
    if photo_url:
        text = fit_caption(head, description, desc_prefix)
    else:
        text = head + (desc_prefix + esc(description) if description else "")

    inline_keyboard = []
    # Кнопка чек-инов — только если в листе RoutePoints для этого маршрута есть точки.
    # Нет точек — кнопки нет: пустой экран хуже, чем его отсутствие.
    if user_id and has_route_points(item):
        pts = route_points_for(item)
        inline_keyboard.append([InlineKeyboardButton(
            text=f"🧭 Идти по маршруту · {len(pts)} точек",
            callback_data=f"rt_go|{route_tag(item)}",
        )])
    if map_url:
        inline_keyboard.append([InlineKeyboardButton(text="🗺 Открыть карту маршрута", url=map_url)])
    if coords:
        inline_keyboard.append([InlineKeyboardButton(text="🍔 Съестное рядом", callback_data=f"foodnear_rt_{category_key}_{index}")])

    inline_keyboard.append([_share_button("r", item)])

    prev_index = (index - 1) % total
    next_index = (index + 1) % total
    inline_keyboard.append(
        [
            InlineKeyboardButton(text="⬅️ Назад", callback_data=f"route_page_{category_key}_{prev_index}"),
            InlineKeyboardButton(text=f"🔹 {index + 1} / {total} 🔹", callback_data="keep_calm"),
            InlineKeyboardButton(text="Вперед ➡️", callback_data=f"route_page_{category_key}_{next_index}"),
        ]
    )
    inline_keyboard.append([InlineKeyboardButton(text="🎲 Случайный маршрут", callback_data=f"rnd_rt_{category_key}")])
    inline_keyboard.append([InlineKeyboardButton(text="🔙 К категориям маршрутов", callback_data="routes_menu")])

    return text, InlineKeyboardMarkup(inline_keyboard=inline_keyboard), photo_url


# ────────────────────── меню ──────────────────────

def get_main_inline_kb():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🍽 Где поесть", callback_data="food_menu"), InlineKeyboardButton(text="📍 Локации", callback_data="loc_menu")],
            [InlineKeyboardButton(text="📅 События", callback_data="events_menu"), InlineKeyboardButton(text="🗺 Маршруты", callback_data="routes_menu")],
            [InlineKeyboardButton(text="🗺 Живая карта", callback_data="alive:panel")],
            *([[InlineKeyboardButton(text="🏙 CITY CODE", callback_data="ccx:menu")]]
              if CITYCODE_ENABLED else []),
            [InlineKeyboardButton(text="📰 Новости города", url=NEWS_CHANNEL_URL)],
            [InlineKeyboardButton(text="✍️ Предложить место", url=SUGGEST_FORM_URL)],
        ]
    )


async def show_food_menu(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="☕ Кофе", callback_data="cat_coffee"), InlineKeyboardButton(text="🍽 Рестораны", callback_data="cat_rest")],
            [InlineKeyboardButton(text="🍕 Кафе", callback_data="cat_cafe"), InlineKeyboardButton(text="🥐 Пекарни", callback_data="cat_bakery")],
            [InlineKeyboardButton(text="🍰 Кондитерские", callback_data="cat_sweets"), InlineKeyboardButton(text="📦 Доставки", callback_data="cat_delivery")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="main_menu")],
        ]
    )
    await edit_or_reply_visual(
        call, "Шо именно мы ищем? Выбирай категорию: 👇", kb,
        title="Где поесть", kicker="МЕСТА · КАТАЛОГ",
    )


async def show_locations_menu(call: types.CallbackQuery):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🏖 Пляжи", callback_data="locselect_Пляжи"), InlineKeyboardButton(text="🔭 Смотровые", callback_data="locselect_Смотровые")],
            [InlineKeyboardButton(text="🌅 Закаты", callback_data="locselect_Закаты"), InlineKeyboardButton(text="💎 Hidden Gems", callback_data="locselect_Hidden Gems")],
            [InlineKeyboardButton(text="🚶 Прогулки", callback_data="locselect_Прогулки"), InlineKeyboardButton(text="🏛 Достопримечательности", callback_data="locselect_Достопримечательности")],
            [InlineKeyboardButton(text="🖼 Музеи", callback_data="locselect_Музеи")],
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="main_menu")],
        ]
    )
    await edit_or_reply_visual(
        call, "Выбери интересующую категорию локаций: 👇", kb,
        title="Локации", kicker="ГОРОД · МЕСТА",
    )
    await call.answer()


async def show_routes_menu(call: types.CallbackQuery):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🥾 Пешие", callback_data="rtselect_Пешие"), InlineKeyboardButton(text="🚲 Вело", callback_data="rtselect_Велосипед")],
            [InlineKeyboardButton(text="🚗 Авто", callback_data="rtselect_Авто"), InlineKeyboardButton(text="🌊 Вода", callback_data="rtselect_Вода")],
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="main_menu")],
        ]
    )
    await edit_or_reply_visual(
        call, "Выбери формат твоего трипа: 👇", kb,
        title="Маршруты", kicker="ПУТЬ · ГОРОД · ПОБЕРЕЖЬЕ",
    )
    await call.answer()


async def show_food_filter_menu(call: types.CallbackQuery, state: FSMContext, category: str):
    messages_map = {
        "coffee": "Отлично, ищем лучший кофе в городе! ☕ Как тебе удобнее выбрать?",
        "rest": "Хочется изысканной кухни и классной атмосферы? 🍽 Выбирай вариант:",
        "cafe": "Ищешь уютное место посидеть и перекусить? 🍕 Как смотрим?",
        "bakery": "За свежей выпечкой и хрустящими круассанами сюда! 🥐 С чего начнем поиски?",
        "sweets": "Время побаловать себя сладеньким! 🍰 Где ищем кондитерскую?",
        "delivery": "Чилл дома, а еда сама едет к тебе? 📦 Выбирай формат:",
    }
    await state.update_data(filtered_places=None, current_category=None)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📍 Рядом со мной", callback_data=f"filter_near_{category}")],
            [InlineKeyboardButton(text="🗺 НА РАЙОНЕ", callback_data=f"filter_dist_{category}")],
            [InlineKeyboardButton(text="📋 Все списком", callback_data=f"filter_all_{category}")],
        ]
    )
    sheet_cat = CAT_MAP.get(category, "Кофе")
    cat_places = get_places_from_sheet(sheet_cat)
    has_subs = any(str(p.get("Подкатегория", "")).strip() for p in cat_places)
    if has_subs:
        kb.inline_keyboard.append([InlineKeyboardButton(text="🏷 По подкатегории", callback_data=f"filter_sub_{category}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="food_menu")])
    await edit_or_reply_text(call, messages_map.get(category, "Выбирай вариант поиска: 👇"), kb)


def parse_event_date(raw):
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return None
    if isinstance(raw, (datetime, pd.Timestamp)):
        return raw.date()
    s = str(raw).strip()
    if s.lower() in ("none", "nan", "nat", ""):
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def _day_label(d):
    today = datetime.now().date()
    if d == today:
        return f"Сегодня, {d.strftime('%d.%m')}"
    if d == today + timedelta(days=1):
        return f"Завтра, {d.strftime('%d.%m')}"
    return f"{d.strftime('%A').capitalize()}, {d.strftime('%d.%m')}"


def build_events_message(events):
    header = "📅 <b>Ближайшие события Севастополя:</b>\n"
    markers = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    limit = TEXT_LIMIT - 300
    parts = [header]
    used = len(header)
    rows = []
    included = 0
    for i, (event_date, event) in enumerate(events):
        name = pick(event, "Название", default="Без названия")
        place = pick(event, "Место", default="Локация не указана")
        desc = pick(event, "Описание")
        if len(desc) > 220:
            desc = desc[:219].rstrip() + "…"
        marker = markers[i] if i < len(markers) else "•"
        block = f"{marker} 📅 <b>{esc(_day_label(event_date))}</b>\n📍 <b>{esc(place)}</b>\n🎭 <b>{esc(name)}</b>"
        if desc:
            block += f"\n{esc(desc)}"
        if used + len(block) + 2 > limit:
            break
        parts.append(block)
        used += len(block) + 2
        included += 1
        buy_url = clean_url(pick(event, "Купить"))
        if buy_url:
            label = name if len(name) <= 25 else name[:24].rstrip() + "…"
            rows.append([InlineKeyboardButton(text=f"🎟 {label}", url=buy_url)])
    text = "\n\n".join(parts)
    if included < len(events):
        text += f"\n\n<i>Показаны первые {included} из {len(events)} — остальные тоже скоро 😉</i>"
    rows.append([InlineKeyboardButton(text="⬅️ В главное меню", callback_data="main_menu")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def create_event_carousel(events: list[dict], index: int):
    """Интерактивная карточка события с афишей/фото, временем, ценой и прямой кнопкой покупки билетов."""
    total = len(events)
    ev = events[index % total]
    title = ev.get("title") or pick(ev, "Название", default="Событие в Севастополе")
    ev_date = ev.get("date") or pick(ev, "Дата")
    ev_time = ev.get("time") or ""
    place = ev.get("place") or pick(ev, "Место", default="Севастополь")
    price = ev.get("price") or ""
    cat = ev.get("category") or pick(ev, "Категория", default="Афиша")
    desc = ev.get("description") or pick(ev, "Описание")
    photo = ev.get("photo") or clean_url(pick(ev, "Ссылка на афишу"))
    buy_url = clean_url(ev.get("buy_url") or pick(ev, "Купить"))

    when_human = events_hub.format_human_date(str(ev_date)[:10], ev_time)
    # Лаконичная шапка: название, потом одна строка «когда · где», потом цена
    meta = when_human
    if place and str(place).strip().lower() not in ("севастополь", ""):
        meta += f" · {place}"
    head_lines = [f"<b>{esc(title)}</b>", "", f"{esc(meta)}"]
    if price:
        head_lines.append(f"{esc(price)}")
    head = "\n".join(head_lines) + "\n\n"

    desc_prefix = "📝 <b>О событии:</b>\n"
    if photo:
        text = fit_caption(head, desc, desc_prefix)
    else:
        text = head + (desc_prefix + esc(desc) if desc else "")

    # Кнопки: только то, что реально нужно. Билеты — одна строка. Листание — одна строка.
    rows = []
    nav = []
    if total > 1:
        nav.append((f"ev_page_{(index - 1) % total}", "◀"))
    if buy_url:
        nav.append((f"url:{buy_url}", "🎟 Билеты"))
    if total > 1:
        nav.append((f"ev_page_{(index + 1) % total}", "▶"))
    if nav:
        rows.append([
            InlineKeyboardButton(text=label, **({"url": cb[4:]} if cb.startswith("url:") else {"callback_data": cb}))
            for cb, label in nav
        ])

    rows.append([_share_button("e", ev)])
    rows.append([
        InlineKeyboardButton(text="Списком", callback_data="ev_list_all"),
        InlineKeyboardButton(text="🏠 Меню", callback_data="main_menu"),
    ])
    return text, InlineKeyboardMarkup(inline_keyboard=rows), photo


EVENT_FILTER_LABELS = {
    "all": "Все ближайшие",
    "today": "Сегодня",
    "weekend": "Выходные",
    "free": "Бесплатно",
}


def _event_when(ev: dict):
    raw_date = str(ev.get("date") or pick(ev, "Дата") or "")[:10]
    return parse_event_date(raw_date)


def filter_events(upcoming: list[dict], mode: str = "all") -> list[dict]:
    """Фильтры афиши: сегодня, выходные, бесплатно."""
    if mode == "all" or not mode:
        return upcoming
    today = events_hub.now_msk().date()
    out = []
    for ev in upcoming:
        d = _event_when(ev)
        if mode == "today":
            if d and d == today:
                out.append(ev)
        elif mode == "weekend":
            if d and d.weekday() >= 5:
                out.append(ev)
        elif mode == "free":
            price = str(ev.get("price") or pick(ev, "Цена", "Купить") or "").lower().strip()
            if not price or "бесплат" in price or "вход свобод" in price or price in ("0", "0 ₽", "0р"):
                out.append(ev)
    return out


def _events_filter_kb(mode: str, total: int) -> list:
    row = []
    for key, label in EVENT_FILTER_LABELS.items():
        mark = "• " if key == mode else ""
        row.append(InlineKeyboardButton(text=f"{mark}{label}", callback_data=f"evf_{key}"))
    return [row]


async def show_events_menu(call: types.CallbackQuery, mode: str = "all"):
    sheet_events = get_places_from_sheet("События")
    upcoming = events_hub.get_approved_upcoming_events(EVENTS_HUB, sheet_events)
    upcoming = filter_events(upcoming, mode)
    if not upcoming:
        back_kb = InlineKeyboardMarkup(inline_keyboard=[
            _events_filter_kb(mode, 0)[0],
            [InlineKeyboardButton(text="📰 Анонсы в канале @Sevastopol_AI", url=NEWS_CHANNEL_URL)],
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="main_menu")],
        ])
        await edit_or_reply_text(
            call,
            "По этому фильтру пока пусто 🌅\nВыбери другой период или загляни в канал.",
            back_kb,
        )
        return
    text, markup, photo_ref = create_event_carousel(upcoming, 0)
    # добавляем фильтры первой строкой кнопок
    extra = _events_filter_kb(mode, len(upcoming))
    markup = InlineKeyboardMarkup(inline_keyboard=extra + list(markup.inline_keyboard))
    await send_card(call, text, markup, photo_ref)
    await call.answer()


async def show_event_page(call: types.CallbackQuery, index: int):
    sheet_events = get_places_from_sheet("События")
    upcoming = events_hub.get_approved_upcoming_events(EVENTS_HUB, sheet_events)
    if not upcoming:
        await show_events_menu(call)
        return
    text, markup, photo_ref = create_event_carousel(upcoming, index)
    await _send_carousel_page(call, text, markup, photo_ref)


async def show_events_list_compact(call: types.CallbackQuery):
    sheet_events = get_places_from_sheet("События")
    upcoming = events_hub.get_approved_upcoming_events(EVENTS_HUB, sheet_events)[:10]
    if not upcoming:
        await show_events_menu(call)
        return
    pairs = []
    for ev in upcoming:
        d = parse_event_date(ev.get("date")) or datetime.now().date()
        pairs.append(
            (
                d,
                {
                    "Название": ev.get("title", ""),
                    "Место": f"{ev.get('place', 'Севастополь')} · {ev.get('time', '')}".strip(" ·"),
                    "Описание": ev.get("price", "") or ev.get("description", ""),
                    "Купить": ev.get("buy_url", ""),
                },
            )
        )
    text, markup = build_events_message(pairs)
    try:
        await call.message.delete()
    except Exception:
        pass
    await call.message.answer(text, reply_markup=markup, parse_mode="HTML")


# ────────────────────── локации / маршруты ──────────────────────

async def show_location_category(call: types.CallbackQuery, state: FSMContext, category: str):
    all_locations = get_places_from_sheet("Локации")
    found = [r for r in all_locations if category.lower() in str(r.get("Категория", "")).lower()]
    if not found:
        await call.answer(f"Локации из категории «{category}» пока наполняются! 🌀", show_alert=True)
        return
    await state.update_data(loc_places=found)
    text, markup, photo_url = create_location_carousel(found, 0, category, call.from_user.id)
    await send_card(call, text, markup, photo_url)


async def show_route_category(call: types.CallbackQuery, state: FSMContext, category: str):
    all_routes = get_places_from_sheet("Маршруты")
    found = [r for r in all_routes if category.lower() in str(r.get("Категория", "")).lower()]
    if not found:
        await call.answer(f"Маршруты типа «{category}» сейчас прокладываются! 🧭", show_alert=True)
        return
    await state.update_data(rt_places=found)
    text, markup, photo_url = create_route_carousel(found, 0, category, call.from_user.id)
    await send_card(call, text, markup, photo_url)


async def send_share_card(call: types.CallbackQuery, payload: str):
    """Присылает карточку, готовую к пересылке: фото + текст + реф-ссылка."""
    kind, _, key = payload.partition("_")
    if kind not in ("f", "l", "r", "e"):
        await call.answer("Карточка не найдена", show_alert=True)
        return

    if kind == "e":
        feed = events_hub.get_approved_upcoming_events(
            EVENTS_HUB, get_places_from_sheet("События"))
        ev = next((x for x in feed if str(x.get("id")) == key), None)
        if not ev:
            await call.answer("Событие уже прошло 😔", show_alert=True)
            return
        title = clean_field(ev.get("title") or "")
        when = clean_field(events_hub.format_human_date(
            str(ev.get("date") or "")[:10], ev.get("time") or ""))
        place = clean_field(ev.get("place") or "")
        price = clean_field(ev.get("price"))
        desc = clean_bullets(ev.get("description") or "")
        blocks = [" · ".join(x for x in (when, place) if x)]
        if price:
            blocks.append(f"🎟 {price}")
        if desc:
            blocks.append(f"💬 {desc}")
        text = f"🎭 {title}\n\n" + "\n\n".join(b for b in blocks if b)
        text += f"\n\n👉 Открыть в боте: {get_ref_link(call.from_user.id)}"
        photo = clean_url(ev.get("photo") or "")
        photo = photo if photo.startswith("http") else ""
    else:
        rows = (list(TABLE_CACHE.get("Где поесть", [])) if kind == "f"
                else list(TABLE_CACHE.get({"l": "Локации", "r": "Маршруты"}[kind], [])))
        item = next((r for r in rows if _card_key(r) == key), None)
        if not item:
            await call.answer("Не нашёл эту карточку 😔", show_alert=True)
            return
        text = share_card_text(kind, item, call.from_user.id)
        photo = clean_url(pick(item, "Ссылка на фото")) or clean_url(pick(item, "Ссылка на карту"))
        photo = photo if is_direct_image_url(photo) else ""

    try:
        if photo:
            await call.message.answer_photo(photo=photo, caption=text, parse_mode="HTML")
        else:
            await call.message.answer(text, parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        logger.warning("send_share_card failed: %s", e)
        try:
            await call.message.answer(strip_html(text)[:1000])
        except Exception:
            pass
    try:
        await call.message.answer("👆 Перешли это сообщение другу — фото и твоя ссылка внутри.")
    except Exception:
        pass
    await call.answer()


async def _send_carousel_page(call, text, markup, photo_url):
    markup = style_inline_markup(markup)
    msg = call.message
    try:
        if photo_url and msg.photo:
            await msg.edit_media(media=InputMediaPhoto(media=photo_url, caption=text, parse_mode="HTML"), reply_markup=markup)
            return
    except Exception as e:
        logger.warning("edit_media failed: %s", e)
    try:
        if photo_url:
            await msg.delete()
            await msg.answer_photo(photo=photo_url, caption=text, reply_markup=markup, parse_mode="HTML")
        elif msg.photo:
            await msg.delete()
            await msg.answer(text=text, reply_markup=markup, parse_mode="HTML")
        else:
            await msg.edit_text(text=text, reply_markup=markup, parse_mode="HTML")
    except Exception as e:
        logger.warning("Carousel update failed: %s", e)
        try:
            await msg.answer(text=strip_html(text)[:1000], reply_markup=markup)
        except Exception:
            pass


async def show_location_page(call: types.CallbackQuery, state: FSMContext, category: str, index: int):
    state_data = await state.get_data()
    places = state_data.get("loc_places") or [r for r in get_places_from_sheet("Локации") if category.lower() in str(r.get("Категория", "")).lower()]
    text, markup, photo_url = create_location_carousel(places, index, category, call.from_user.id)
    await _send_carousel_page(call, text, markup, photo_url)


async def show_route_page(call: types.CallbackQuery, state: FSMContext, category: str, index: int):
    state_data = await state.get_data()
    places = state_data.get("rt_places") or [r for r in get_places_from_sheet("Маршруты") if category.lower() in str(r.get("Категория", "")).lower()]
    text, markup, photo_url = create_route_carousel(places, index, category, call.from_user.id)
    await _send_carousel_page(call, text, markup, photo_url)


# ────────────────────── еда: фильтры ──────────────────────

def check_callback_data(data: str) -> str:
    raw = data.encode("utf-8")
    if len(raw) <= 64:
        return data
    logger.warning("callback_data длиннее 64 байт (%d): %r", len(raw), data)
    return raw[:64].decode("utf-8", errors="ignore")


async def show_districts_menu(call: types.CallbackQuery, category: str):
    sheet_cat = CAT_MAP.get(category, "Кофе")
    places = get_places_from_sheet(sheet_cat)
    if not places:
        await call.answer("Ничего не найдено 😔", show_alert=True)
        return
    districts = sorted({str(p.get("Район", "")).strip() for p in places if str(p.get("Район", "")).strip()})
    if not districts:
        await call.answer("В таблице не заполнены районы!", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    for district in districts:
        builder.button(text=district, callback_data=check_callback_data(f"subdist_{category}_{district}"))
    builder.adjust(2)
    builder.button(text="⬅️ Назад", callback_data=f"cat_{category}")
    builder.adjust(2, 1)
    await edit_or_reply_text(call, "Выбери интересующий район города: 👇", builder.as_markup())


async def show_district_places(call: types.CallbackQuery, state: FSMContext, category: str, district_name: str):
    sheet_cat = CAT_MAP.get(category, "Кофе")
    places = get_places_from_sheet(sheet_cat)
    filtered = [p for p in places if str(p.get("Район", "")).strip() == district_name]
    if not filtered:
        await call.answer("В этом районе нет заведений!", show_alert=True)
        return
    await state.update_data(filtered_places=filtered, current_category=category)
    text, markup, photo_url = create_carousel_card(filtered, 0, category, call.from_user.id)
    await send_card(call, text, markup, photo_url)


async def show_subcategories_menu(call: types.CallbackQuery, category: str):
    sheet_cat = CAT_MAP.get(category, "Кофе")
    places = get_places_from_sheet(sheet_cat)
    subs = sorted({str(p.get("Подкатегория", "")).strip() for p in places if str(p.get("Подкатегория", "")).strip()})
    if not subs:
        await call.answer("В этой категории пока нет подкатегорий 😔", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    for sub in subs:
        builder.button(text=sub, callback_data=check_callback_data(f"subselect_{category}_{sub}"))
    builder.adjust(2)
    builder.button(text="⬅️ Назад", callback_data=f"cat_{category}")
    builder.adjust(2, 1)
    await edit_or_reply_text(call, "Выбери подкатегорию: 👇", builder.as_markup())


async def show_subcategory_places(call: types.CallbackQuery, state: FSMContext, category: str, sub: str):
    sheet_cat = CAT_MAP.get(category, "Кофе")
    places = get_places_from_sheet(sheet_cat)
    filtered = [p for p in places if str(p.get("Подкатегория", "")).strip() == sub]
    if not filtered:
        await call.answer("В этой подкатегории пока пусто 😔", show_alert=True)
        return
    await state.update_data(filtered_places=filtered, current_category=category)
    text, markup, photo_url = create_carousel_card(filtered, 0, category, call.from_user.id)
    await send_card(call, text, markup, photo_url)


async def send_card(call, text, markup, photo_url):
    markup = style_inline_markup(markup)
    try:
        if photo_url:
            await call.message.answer_photo(photo=photo_url, caption=text, reply_markup=markup, parse_mode="HTML")
        else:
            await call.message.answer(text=text, reply_markup=markup, parse_mode="HTML")
    except Exception as e:
        logger.warning("send_card photo failed (%s) — текстом", e)
        try:
            await call.message.answer(text=strip_html(text)[:1000], reply_markup=markup)
        except Exception:
            pass
    try:
        await call.message.delete()
    except Exception:
        pass


async def show_all_places(call: types.CallbackQuery, state: FSMContext, category: str):
    sheet_cat = CAT_MAP.get(category, "Кофе")
    places = get_places_from_sheet(sheet_cat)
    if not places:
        await call.answer("Ничего не найдено 😔", show_alert=True)
        return
    await state.update_data(filtered_places=places, current_category=category)
    text, markup, photo_url = create_carousel_card(places, 0, category, call.from_user.id)
    await send_card(call, text, markup, photo_url)


async def show_food_page(call: types.CallbackQuery, state: FSMContext, category: str, index: int):
    state_data = await state.get_data()
    if category == "nearfood":
        places = state_data.get("filtered_places")
    elif state_data.get("current_category") == category:
        places = state_data.get("filtered_places")
    else:
        places = get_places_from_sheet(CAT_MAP.get(category, "Кофе"))
    if not places:
        await call.answer("Список пуст, выбери категорию заново 😔", show_alert=True)
        return
    text, markup, photo_url = create_carousel_card(places, index, category, call.from_user.id)
    await _send_carousel_page(call, text, markup, photo_url)


async def show_nearby_food(call: types.CallbackQuery, state: FSMContext, place_type: str, category: str, index: int):
    state_data = await state.get_data()
    if place_type == "loc":
        places = state_data.get("loc_places") or [r for r in get_places_from_sheet("Локации") if category.lower() in str(r.get("Категория", "")).lower()]
    else:
        places = state_data.get("rt_places") or [r for r in get_places_from_sheet("Маршруты") if category.lower() in str(r.get("Категория", "")).lower()]

    if not places or index >= len(places):
        await call.answer("Место не найдено 😔", show_alert=True)
        return

    coords_str = pick(places[index], "Координаты")
    if not coords_str or "," not in coords_str:
        await call.answer("У этого места нет координат для поиска еды 😔", show_alert=True)
        return
    try:
        lat_str, lon_str = coords_str.split(",", 1)
        target_lat, target_lon = float(lat_str.strip()), float(lon_str.strip())
    except ValueError:
        await call.answer("Ошибка в координатах локации.", show_alert=True)
        return

    all_food = []
    for sheet_cat in CAT_MAP.values():
        all_food.extend(get_places_from_sheet(sheet_cat))

    places_with_distance = []
    for p in all_food:
        f_coords = pick(p, "Координаты")
        if not f_coords or "," not in f_coords:
            continue
        try:
            f_lat, f_lon = f_coords.split(",", 1)
            dist = calculate_distance(target_lat, target_lon, float(f_lat.strip()), float(f_lon.strip()))
        except ValueError:
            continue
        p_copy = dict(p)
        p_copy["distance"] = dist
        places_with_distance.append(p_copy)

    if not places_with_distance:
        await call.answer("Рядом ничего вкусного не найдено 😔", show_alert=True)
        return

    places_with_distance.sort(key=lambda x: x.get("distance", 999999))
    nearest = places_with_distance[:10]

    await state.update_data(
        filtered_places=nearest,
        current_category="nearfood",
        nearfood_source=("routes_menu" if place_type == "rt" else "loc_menu"),
        nearfood_type=place_type,
        nearfood_category=category,
        nearfood_index=index,
    )
    text, markup, photo_url = create_carousel_card(nearest, 0, "nearfood", call.from_user.id)
    await send_card(call, text, markup, photo_url)


async def _random_carousel_food(call: types.CallbackQuery, state: FSMContext, category: str):
    state_data = await state.get_data()
    if category == "nearfood":
        places = state_data.get("filtered_places")
    elif state_data.get("current_category") == category:
        places = state_data.get("filtered_places")
    else:
        places = get_places_from_sheet(CAT_MAP.get(category, "Кофе"))
    if not places:
        await call.answer("Список пуст, выбери категорию заново 😔", show_alert=True)
        return
    index = random.randint(0, len(places) - 1)
    text, markup, photo_url = create_carousel_card(places, index, category, call.from_user.id)
    await _send_carousel_page(call, text, markup, photo_url)


async def _random_carousel_location(call: types.CallbackQuery, state: FSMContext, category: str):
    state_data = await state.get_data()
    places = state_data.get("loc_places") or [r for r in get_places_from_sheet("Локации") if category.lower() in str(r.get("Категория", "")).lower()]
    if not places:
        await call.answer(f"В категории «{category}» пока пусто 😔", show_alert=True)
        return
    index = random.randint(0, len(places) - 1)
    text, markup, photo_url = create_location_carousel(places, index, category, call.from_user.id)
    await _send_carousel_page(call, text, markup, photo_url)


async def _random_carousel_route(call: types.CallbackQuery, state: FSMContext, category: str):
    state_data = await state.get_data()
    places = state_data.get("rt_places") or [r for r in get_places_from_sheet("Маршруты") if category.lower() in str(r.get("Категория", "")).lower()]
    if not places:
        await call.answer(f"Маршрутов типа «{category}» пока нет 😔", show_alert=True)
        return
    index = random.randint(0, len(places) - 1)
    text, markup, photo_url = create_route_carousel(places, index, category, call.from_user.id)
    await _send_carousel_page(call, text, markup, photo_url)


async def send_message_card(message: types.Message, text, markup, photo_url, reply_keyboard=None):
    markup = style_inline_markup(markup)
    try:
        if photo_url:
            await message.answer_photo(
                photo=photo_url, caption=text, reply_markup=markup, parse_mode="HTML"
            )
        else:
            await message.answer(text=text, reply_markup=markup, parse_mode="HTML")
    except Exception as e:
        logger.warning("send_message_card failed (%s)", e)
        try:
            await message.answer(text=strip_html(text)[:1000], reply_markup=markup)
        except Exception:
            return
    if reply_keyboard is not None:
        try:
            await message.answer("Меню:", reply_markup=reply_keyboard)
        except Exception:
            pass


# ────────────────────── предложения ──────────────────────

SUGGEST_WEB_PREFIX = "✍️ ПРЕДЛОЖЕНИЕ:"


def all_admin_ids() -> list[int]:
    """Все админы: из env плюс владельцы и админы, добавленные прямо в боте."""
    ids = list(ADMIN_IDS)
    for raw in SETTINGS.get("extra_owners") or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value and value not in ids:
            ids.append(value)
    for raw in SETTINGS.get("extra_admins") or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value and value not in ids:
            ids.append(value)
    return ids


def is_admin(user_id) -> bool:
    if user_id is None:
        return False
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    return uid in all_admin_ids()


def all_owner_ids() -> list[int]:
    """Все владельцы: из настроек сервера плюс те, кого добавили в боте."""
    ids = list(OWNER_IDS)
    for raw in SETTINGS.get("extra_owners") or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value and value not in ids:
            ids.append(value)
    return ids


def is_owner(user_id) -> bool:
    """Владелец — полные права, в том числе управление владельцами и админами."""
    if user_id is None:
        return False
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    owners = all_owner_ids()
    if not owners:
        # Если владельцы не заданы, права владельца у любого админа.
        return is_admin(uid)
    return uid in owners


def usernames_of(ids) -> str:
    parts = []
    for uid in ids:
        passport = PASSPORTS.get(uid) or {}
        uname = passport.get("username")
        parts.append(f"@{uname}" if uname else str(uid))
    return ", ".join(parts) if parts else "—"


# ────────────────────── защита от флуда ──────────────────────
# Один человек не может долбить кнопки чаще, чем раз в секунду, и не больше
# 25 действий за 10 секунд. Защищает от случайного и намеренного флуда:
# бот не падает, счёт за Telegram не растёт, остальным людям он не мешает.

FLOOD_WINDOW = 10.0          # окно наблюдения, сек
FLOOD_MAX_ACTIONS = 45       # сколько действий разрешено в окне (листать карточки — норма)
FLOOD_MIN_GAP = 0.1          # зазор между действиями: режет только долбёжку

_flood_hits: dict[int, list[float]] = {}


def flood_limited(user_id: int) -> bool:
    """True — человек флудит, действие надо молча пропустить."""
    now = time.monotonic()
    hits = [t for t in _flood_hits.get(user_id, []) if now - t < FLOOD_WINDOW]
    if hits and now - hits[-1] < FLOOD_MIN_GAP:
        _flood_hits[user_id] = hits
        return True
    if len(hits) >= FLOOD_MAX_ACTIONS:
        _flood_hits[user_id] = hits
        return True
    hits.append(now)
    _flood_hits[user_id] = hits
    # не даём словарю расти бесконечно
    if len(_flood_hits) > 5000:
        for uid in [u for u, h in _flood_hits.items() if not h]:
            _flood_hits.pop(uid, None)
    return False


async def _flood_guard(update, kind: str) -> bool:
    """Общая проверка для кнопок и сообщений. True — обработать, False — пропустить."""
    user = update.from_user
    if user is None:
        return False
    if all_admin_ids() and user.id in all_admin_ids():
        return True  # владельцу не мешаем работать
    if flood_limited(user.id):
        logger.warning("Флуд от %s (%s) — действие пропущено", user.id, kind)
        return False
    return True


# ────────────────────── колбэки ──────────────────────

@dp.callback_query()
async def callback_handler(call: types.CallbackQuery, state: FSMContext):
    if not await _flood_guard(call, "callback"):
        try:
            await call.answer()
        except Exception:
            pass
        return
    try:
        await _route_callback(call, state)
    except Exception as e:
        logger.exception("Ошибка в колбэке %s: %s", call.data, e)
        try:
            await call.answer("Упс, что-то пошло не так. Попробуй ещё раз 🙏", show_alert=True)
        except Exception:
            pass
    finally:
        try:
            await call.answer()
        except Exception:
            pass


async def _route_callback(call: types.CallbackQuery, state: FSMContext):
    data = call.data

    # ───── CITY CODE 2.0 ─────
    if data.startswith("ccx:"):
        await _citycode_callback(call, state, data)
        return

    if data == "main_menu":
        log_action(call.from_user.id, call.from_user.username, "BTN_MAIN_MENU")
        award_activity_xp(call.from_user, "BTN_MAIN_MENU")
        await state.clear()
        await edit_or_reply_visual(
            call, "Выбирай категорию:", get_main_inline_kb(),
            title="Севастополь",
            kicker="ГОРОДСКОЙ ГИД · 44°36′N 33°31′E",
        )

    elif data == "food_menu":
        log_action(call.from_user.id, call.from_user.username, "BTN_FOOD")
        award_activity_xp(call.from_user, "BTN_FOOD")
        await show_food_menu(call, state)

    elif data == "loc_menu":
        log_action(call.from_user.id, call.from_user.username, "BTN_LOCATIONS")
        award_activity_xp(call.from_user, "BTN_LOCATIONS")
        await show_locations_menu(call)

    elif data == "routes_menu":
        log_action(call.from_user.id, call.from_user.username, "BTN_ROUTES")
        award_activity_xp(call.from_user, "BTN_ROUTES")
        await show_routes_menu(call)

    elif data == "events_menu":
        log_action(call.from_user.id, call.from_user.username, "BTN_EVENTS")
        award_activity_xp(call.from_user, "BTN_EVENTS")
        await show_events_menu(call)

    elif data == "claim_citycode":
        ok, msg_text = claim_citycode_grant(call.from_user)
        try:
            await call.message.answer(msg_text, parse_mode="HTML")
        except Exception:
            pass
        log_action(call.from_user.id, call.from_user.username, "CITYCODE_GRANT_CLAIM" if ok else "CITYCODE_GRANT_DENIED")

    elif data == "club_info":
        log_action(call.from_user.id, call.from_user.username, "CLUB_INFO")
        create_passport_if_not_exists(call.from_user)
        text, markup = build_club_view(call.from_user.id)
        await call.message.answer(text, reply_markup=markup, parse_mode="HTML")

    elif data == "club_join":
        log_action(call.from_user.id, call.from_user.username, "CLUB_JOIN")
        text = club_join(call.from_user)
        await call.message.answer(text, parse_mode="HTML")

    elif data == "keep_calm":
        pass

    elif data == "nearfood_back":
        state_data = await state.get_data()
        back_cat = state_data.get("nearfood_category")
        back_idx = state_data.get("nearfood_index")
        back_type = state_data.get("nearfood_type")
        if back_cat is not None and back_idx is not None:
            if back_type == "rt":
                await show_route_page(call, state, back_cat, back_idx)
            else:
                await show_location_page(call, state, back_cat, back_idx)
        else:
            src = state_data.get("nearfood_source", "loc_menu")
            if src == "routes_menu":
                await show_routes_menu(call)
            else:
                await show_locations_menu(call)

    elif data.startswith("rnd_"):
        log_action(call.from_user.id, call.from_user.username, "RANDOM_PICK")
        body = data[len("rnd_"):]
        if body.startswith("loc_"):
            await _random_carousel_location(call, state, body[len("loc_"):])
        elif body.startswith("rt_"):
            await _random_carousel_route(call, state, body[len("rt_"):])
        else:
            await _random_carousel_food(call, state, body)

    elif data == "suggest_place":
        log_action(call.from_user.id, call.from_user.username, "SUGGEST_PLACE")
        try:
            await call.message.answer(
                "Форма предложений теперь живёт на странице 👇",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✍️ Открыть форму", url=SUGGEST_FORM_URL)]]),
            )
        except Exception:
            pass

    elif data == "suggest_cancel":
        try:
            await state.clear()
            await call.message.answer("Отменили ✌️ Форма предложений: " + SUGGEST_FORM_URL)
        except Exception:
            pass

    elif data.startswith("cat_") or data.startswith("back_to_cat_"):
        cat_code = data.split("_")[-1]
        if data.startswith("cat_"):
            log_action(call.from_user.id, call.from_user.username, f"FOOD_CAT:{cat_code}")
        await show_food_filter_menu(call, state, cat_code)

    elif data.startswith("filter_dist_"):
        await show_districts_menu(call, data.split("_", 2)[2])

    elif data.startswith("filter_sub_"):
        await show_subcategories_menu(call, data.split("_", 2)[2])

    elif data.startswith("subselect_"):
        parts = data.split("_", 2)
        log_action(call.from_user.id, call.from_user.username, f"SUB_CAT:{parts[2]}")
        await show_subcategory_places(call, state, parts[1], parts[2])

    elif data.startswith("subdist_"):
        parts = data.split("_", 2)
        log_action(call.from_user.id, call.from_user.username, f"DISTRICT:{parts[2]}")
        await show_district_places(call, state, parts[1], parts[2])

    elif data.startswith("filter_near_"):
        category = data.split("_", 2)[2]
        await state.update_data(location_target_category=category)
        location_keyboard = ReplyKeyboardMarkup(
            keyboard=[[KeyboardButton(text="📍 Отправить геопозицию", request_location=True)]],
            resize_keyboard=True,
            one_time_keyboard=True,
        )
        disclaimer_text = (
            "Чтобы я нашёл заведения в шаговой доступности, нажми кнопку «📍 Отправить геопозицию» "
            "в самом низу экрана 👇\n\n"
            "⚠️ <b>Внимание:</b> если у тебя включен VPN или шалят глушилки, координаты могут знатно "
            "заглючить, а расстояния — стать космическими. Если цифры покажутся странными, не паникуй "
            "и просто используй кнопку «🗺 НА РАЙОНЕ»!"
        )
        await call.message.answer(text=disclaimer_text, reply_markup=location_keyboard, parse_mode="HTML")

    elif data.startswith("filter_all_"):
        await show_all_places(call, state, data.split("_", 2)[2])

    elif data.startswith("foodnear_"):
        place_type, category, index = parse_foodnear(data)
        log_action(call.from_user.id, call.from_user.username, "NEARBY_FOOD")
        award_activity_xp(call.from_user, "NEARBY_FOOD")
        await show_nearby_food(call, state, place_type, category, index)

    elif data.startswith("shr_"):
        await send_share_card(call, data[4:])

    elif data.startswith("page_"):
        parts = data.split("_")
        await show_food_page(call, state, parts[1], int(parts[-1]))

    elif data.startswith("locselect_"):
        loc_cat = data.split("_", 1)[1]
        log_action(call.from_user.id, call.from_user.username, f"LOC_CAT:{loc_cat}")
        await show_location_category(call, state, loc_cat)

    elif data.startswith("loc_page_"):
        category, index = parse_cat_index(data)
        await show_location_page(call, state, category, index)

    elif data.startswith("rtselect_"):
        rt_cat = data.split("_", 1)[1]
        log_action(call.from_user.id, call.from_user.username, f"ROUTE_CAT:{rt_cat}")
        await show_route_category(call, state, rt_cat)

    elif data.startswith("route_page_"):
        category, index = parse_cat_index(data)
        await show_route_page(call, state, category, index)

    elif data.startswith("rt_back|"):
        # вернуться к карточке маршрута: ищем его в каталоге и показываем страницу
        item = find_route_by_tag(data.split("|", 1)[1])
        if not item:
            await call.answer("Маршрут обновился, открой заново", show_alert=True)
            return
        cat = str(pick(item, "Категория") or "").strip()
        places = [r for r in get_places_from_sheet("Маршруты")
                  if cat and cat.lower() in str(r.get("Категория", "")).lower()]
        idx = next((i for i, r in enumerate(places) if route_key_of(r) == route_key_of(item)), 0)
        await state.update_data(rt_places=places)
        text, markup, photo_url = create_route_carousel(places, idx, cat or "маршруты", call.from_user.id)
        await _send_carousel_page(call, text, markup, photo_url)
        await call.answer()

    elif data.startswith("rt_go|"):
        item = find_route_by_tag(data.split("|", 1)[1])
        if not item:
            await call.answer("Маршрут обновился, открой заново", show_alert=True)
            return
        uid = call.from_user.id
        await call.message.edit_text(
            route_progress_text(uid, item),
            parse_mode="HTML",
            reply_markup=route_progress_kb(uid, item),
        )
        await call.answer()

    elif data.startswith("rt_ci|"):
        parts = data.split("|")
        if len(parts) < 3:
            await call.answer()
            return
        _, tag, point_id = parts[0], parts[1], parts[2]
        item = find_route_by_tag(tag)
        if not item:
            await call.answer("Маршрут обновился, открой заново", show_alert=True)
            return
        await state.update_data(route_checkin={"route": route_key_of(item), "point": point_id})
        point = next((p for p in route_points_for(item) if p["point_id"] == point_id), {})
        await call.message.answer(
            "📍 <b>Отметиться здесь</b>\n\n"
            f"Точка: <b>{esc(clean_field(point.get('title') or 'точка'))}</b>\n\n"
            "Пришли геопозицию кнопкой ниже — проверю, что ты на месте "
            f"(радиус {int(point.get('radius_m') or route_core.DEFAULT_RADIUS_M)} м).",
            parse_mode="HTML",
            reply_markup=ReplyKeyboardMarkup(
                keyboard=[[KeyboardButton(text="📍 Отправить геопозицию", request_location=True)],
                          [KeyboardButton(text="⬅️ Отмена")]],
                resize_keyboard=True, one_time_keyboard=True,
            ),
        )
        await call.answer()

    elif data.startswith("rt_qr|"):
        await call.answer(
            "QR-коды заработают чуть позже. Пока отмечайся геопозицией.",
            show_alert=True,
        )

    elif data.startswith("evf_"):
        mode = data.split("_", 1)[1]
        await show_events_menu(call, mode)

    elif data.startswith("report_place|"):
        await handle_report_place(call, data)

    elif data.startswith("report_event|"):
        await handle_report_event(call, data)

    elif data.startswith("rep_ok_") or data.startswith("rep_no_"):
        await handle_report_decision(call, data)

    elif data.startswith("ev_page_"):
        await show_event_page(call, int(data.split("_")[-1]))

    elif data == "ev_list_all":
        await show_events_list_compact(call)

    elif data == "adm_root":
        if is_admin(call.from_user.id):
            await edit_or_reply_text(call, ADMIN_MENU_TEXT, admin_menu_kb())
        await call.answer()

    elif data.startswith("adm_sec_"):
        await show_admin_section(call, data.split("adm_sec_", 1)[1])

    elif data == "adm_numbers":
        if is_admin(call.from_user.id):
            await send_admin_numbers(call.message.chat.id)
        await call.answer()

    elif data == "ppl_noop":
        await call.answer()

    elif data.startswith("ppl_s_"):
        if not is_admin(call.from_user.id):
            await call.answer("Только для владельца", show_alert=True)
            return
        _, _, kind, size, page = data.split("_")
        text, kb = build_people_view(kind, int(page), int(size))
        await edit_or_reply_text(call, text, kb)
        await call.answer()

    elif data.startswith("ppl_p_"):
        if not is_admin(call.from_user.id):
            await call.answer("Только для владельца", show_alert=True)
            return
        _, _, kind, size, page = data.split("_")
        text, kb = build_people_view(kind, int(page), int(size))
        await edit_or_reply_text(call, text, kb)
        await call.answer()

    elif data == "ppl_find":
        if not is_admin(call.from_user.id):
            await call.answer("Только для владельца", show_alert=True)
            return
        await call.message.answer(
            "🔍 <b>Кого ищем?</b>\n\n"
            "Пришли одним сообщением: номер паспорта <code>CC-999216</code> или тег <code>@PavelYuRichRWA</code>.",
            parse_mode="HTML")
        await state.update_data(people_find=True)
        await call.answer()

    elif data == "ppl_export":
        if not is_admin(call.from_user.id):
            await call.answer("Только для владельца", show_alert=True)
            return
        raw, fname = build_people_export()
        await call.message.answer_document(
            types.BufferedInputFile(raw, filename=fname),
            caption=f"👥 Паспорта: {len(PASSPORTS)}. Открывается в Excel.")
        await call.answer()


# ────────────────────── сообщения ──────────────────────

@dp.message(Command("club"))
async def cmd_club(message: types.Message):
    create_passport_if_not_exists(message.from_user)
    log_action(message.from_user.id, message.from_user.username, "CLUB_INFO")
    text, markup = build_club_view(message.from_user.id)
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


@dp.message(Command("seats"))
async def cmd_seats(message: types.Message):
    """/seats N — сколько мест открыто (вместо правки .env и перезапуска)."""
    if not is_admin(message.from_user.id):
        return
    n = _arg_int(_cmd_args(message), 0)
    if n is not None:
        SETTINGS["seats_open"] = max(0, n)
        save_state()
    offered = offer_seats() if n is not None else []
    lines = [f"🔑 Открыто мест: {club_seats()} · участников: {active_members_count()} · свободно: {seats_free()} · ждут: {len(waitlist_queue())}"]
    if offered:
        lines.append("Написал из листа ожидания: " + ", ".join(str(u) for u in offered) + ". Пришли им оплату, потом /paid.")
    if n is None:
        lines.append("Поменять: /seats 45")
    await message.answer("\n".join(lines))


@dp.message(Command("founders"))
async def cmd_founders(message: types.Message):
    """/founders on|off — открыть или закрыть продажу «Основателей»."""
    if not is_admin(message.from_user.id):
        return
    arg = (_cmd_args(message) or [""])[0].lower()
    if arg in ("on", "off"):
        SETTINGS["founders_open"] = arg == "on"
        save_state()
    await message.answer(f"«Основатели»: {'открыты' if founders_open() else 'закрыты'}. Поменять: /founders on или /founders off")


@dp.message(Command("waitlist"))
async def cmd_waitlist(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    await message.answer(waitlist_report())


# ────────────────────── данные: срок хранения, удаление, бэкап ──────────────────────

DATA_KEEP_DAYS = env_int("DATA_KEEP_DAYS", 365) or 365  # политика: 1 год после последнего действия
PAYMENT_KEEP_DAYS = 5 * 365  # сведения об оплатах — 5 лет
BACKUP_DIR = env_str("BACKUP_DIR", "backups")
BACKUP_KEEP = env_int("BACKUP_KEEP", 14) or 14


@dp.message(Command("paid"))
async def cmd_paid(message: types.Message):
    """/paid user_id basic|founder [referrer_id] — оплата годового членства (+365 дней)."""
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    uid = _arg_int(args, 0)
    plan = (args[1] if len(args) > 1 else "").lower()
    ref_id = _arg_int(args, 2)
    if uid is None or plan not in MEMBER_PLANS:
        await message.answer("Формат: /paid user_id basic|founder [referrer_id]")
        return
    if uid not in PASSPORTS:
        await message.answer(f"⚠️ Паспорт {uid} не найден: человек должен нажать /start в боте.")
        return
    was_member = is_member_active(uid)
    set_member(uid, MEMBER_PLANS[plan], source="paid")
    if PASSPORTS[uid].get("member_plan") != "founder":  # Основатель остаётся Основателем
        PASSPORTS[uid]["member_plan"] = plan
    PASSPORTS[uid]["club_applied_at"] = None  # из листа ожидания вышел
    PASSPORTS[uid].pop("seat_offered_at", None)
    save_state()
    p = PASSPORTS[uid]
    lines = [f"✅ {uid}: {plan}, членство до {p['member_until'][:10]}"]
    if ref_id is not None and ref_id != uid and not was_member:
        amount, extended = reward_paid_referral(ref_id)
        lines.append(
            f"🔗 Реферер {ref_id}: +{amount} XP" + (", +30 дней членства" if extended else "")
            if amount else f"🔗 Реферер {ref_id}: лимит 6/год или нет паспорта — без бонуса"
        )
    if club_seats() and active_members_count() > club_seats():
        lines.append(f"⚠️ Участников {active_members_count()} > открытых мест {club_seats()}. Добавь места: /seats N")
    await message.answer("\n".join(lines))


@dp.message(Command("ref_paid"))
async def cmd_ref_paid(message: types.Message):
    """/ref_paid referrer_id — вручную: приглашённый оплатил (+120 XP, +30 дней участнику)."""
    if not is_admin(message.from_user.id):
        return
    ref_id = _arg_int(_cmd_args(message), 0)
    if ref_id is None:
        await message.answer("Формат: /ref_paid referrer_id")
        return
    amount, extended = reward_paid_referral(ref_id)
    if amount:
        await message.answer(f"✅ {ref_id}: +{amount} XP" + (", +30 дней членства" if extended else ""))
    else:
        await message.answer("⚠️ Не начислено: лимит 6 за год или нет паспорта.")


@dp.message(F.text == "🏠 Главное меню")
async def process_main_menu_btn(message: types.Message, state: FSMContext):
    log_action(message.from_user.id, message.from_user.username, "MAIN_MENU")
    await state.clear()
    await message.answer("Вы вернулись в главное меню:", reply_markup=get_main_inline_kb())


@dp.message(F.text == "💬 Связь")
async def process_contact_btn(message: types.Message):
    log_action(message.from_user.id, message.from_user.username, "CONTACT")
    await message.answer("Есть вопросы, предложения или нашли ошибку?\nНапишите нам напрямую: @PavelYuRichRWA", parse_mode="HTML")


@dp.message(F.text == "👥 Пригласить друга")
async def invite_friend(message: types.Message):
    create_passport_if_not_exists(message.from_user)
    link = get_ref_link(message.from_user.id)
    passport = PASSPORTS[message.from_user.id]
    await message.answer(
        f"🔗 <b>Твоя реферальная ссылка:</b>\n\n<code>{esc(link)}</code>\n\n"
        f"Новый человек заходит по ней — ты получаешь <b>+{REFERRAL_XP} XP</b>\n"
        f"Он пользуется ботом 3 дня из первых {REFERRAL_BONUS_DAYS} — ещё <b>+{REFERRAL_BONUS_XP} XP</b>\n"
        f"Он оплатил City Code — <b>+{XP_VERIFIED_REWARDS['MEMBER_REFERRAL_PAID']} XP</b> и +{MEMBER_REFERRAL_PAID_DAYS} дней тебе, если ты участник (до {MEMBER_REFERRAL_PAID_MAX_PER_YEAR} в год)\n\n"
        f"Сейчас у тебя: ⚡ {passport['xp']} XP",
        parse_mode="HTML",
    )


def build_passport_view(user_id: int):
    """Текст и клавиатура паспорта. Ранг в UI совпадает с сеткой get_rank."""
    passport = migrate_passport(PASSPORTS[user_id])
    xp = passport["xp"]
    level = calculate_level(xp)
    rank = get_rank(xp)
    remaining = xp_to_next(xp)
    progress_line = f"{get_progress_bar(xp)} · до следующего порога: {remaining} XP" if remaining else f"{get_progress_bar(xp)} · максимальный ранг"
    lines = [
        f"🛂 <b>CITY PASSPORT</b>  <code>{esc(passport['passport_id'])}</code>",
        "",
        f"👤 {esc(passport['name'])} · {esc(rank)}",
        f"⭐ Level: {level}",
        f"⚡ XP: {xp}",
        progress_line,
        f"📆 Сегодня за активность: +{xp_today(user_id)} XP",
        "",
        f"🎫 Статус: {esc(passport.get('status', 'GUEST'))}",
    ]
    until = _parse_dt(passport.get("member_until"))
    if passport.get("status") in ("MEMBER", "PARTNER") and until:
        lines.append(f"⏳ Членство до {until.strftime('%Y-%m-%d')}")
    keyboard_rows = []
    if passport.get("complimentary_granted") and not passport.get("complimentary_claimed"):
        lines += ["", CITYCODE_GRANT_TEXT]
        keyboard_rows.append([InlineKeyboardButton(text=CITYCODE_GRANT_BUTTON, callback_data="claim_citycode")])
    elif is_member_active(user_id):
        lines += ["", "🔑 Ты в City Code. Привилегии партнёров — по паспорту."]
    elif xp >= 800:
        # v1.1: места транша ограничены партнёрами — Проводник получает приоритет в листе ожидания
        lines += ["", "🔑 Проводник: приоритет в листе ожидания City Code, когда места транша заняты."]
    if xp >= 100:
        lines += ["", f"🔗 Реф-ссылка: <code>{esc(get_ref_link(user_id))}</code>"]
    if not is_member_active(user_id):
        keyboard_rows.append([InlineKeyboardButton(text=CLUB_INFO_BUTTON, callback_data="club_info")])
    markup = InlineKeyboardMarkup(inline_keyboard=keyboard_rows) if keyboard_rows else None
    return "\n".join(lines), markup


@dp.message(F.text == "🛂 City Passport")
async def show_passport(message: types.Message):
    create_passport_if_not_exists(message.from_user)
    log_action(message.from_user.id, message.from_user.username, "PASSPORT_OPEN")
    expire_memberships()
    text, markup = build_passport_view(message.from_user.id)
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


def _build_snapshot() -> dict:
    return city_intel.compute_snapshot(
        passports=PASSPORTS,
        referrals=REFERRALS,
        analytics_rows=ANALYTICS_ROWS,
        daily_stats=DAILY_STATS,
        last_cache_update=LAST_CACHE_UPDATE,
    )


@dp.message(Command("admin"))
async def admin_stats(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    # Панель с кнопками первым экраном, цифры — по кнопке «Аналитика»
    await message.answer(ADMIN_MENU_TEXT, reply_markup=admin_menu_kb(), parse_mode="HTML")


async def send_admin_numbers(chat_id: int):
    """Цифры City Intelligence — только по нажатию, не сваливаются автоматом."""
    snap = _build_snapshot()
    await bot.send_message(chat_id, city_intel.format_admin_dashboard(snap), parse_mode="HTML")




@dp.message(Command("backup"))
async def cmd_backup_export(message: types.Message):
    """Мгновенно сохраняет состояние и присылает в личку JSON паспортов + готовую таблицу Excel/CSV."""
    if not is_admin(message.from_user.id):
        return
    backup_state()
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    csv_bytes = city_intel.export_passports_csv(PASSPORTS)
    await message.answer_document(
        document=BufferedInputFile(csv_bytes, filename=f"sevastopol_users_{stamp}.csv"),
        caption=(
            f"📋 <b>Реестр жителей ({len(PASSPORTS)} паспортов)</b>\n"
            "Открывается в Excel / Google Таблицах: ID, номер паспорта, XP, когорта, очередь клуба."
        ),
        parse_mode="HTML",
    )
    if os.path.exists(STATE_FILE):
        await message.answer_document(
            document=FSInputFile(STATE_FILE, filename=f"bot_state_{stamp}.json"),
            caption="💾 Полная резервная копия состояния (для переноса Бета → Альфа без единой потери).",
        )


# ────────────────────── админ-команды экономики ──────────────────────

def _cmd_args(message: types.Message) -> list[str]:
    return (message.text or "").split()[1:]


def _arg_int(args: list[str], index: int):
    try:
        return int(args[index])
    except (IndexError, ValueError):
        return None


async def _simple_verified(message: types.Message, action: str, label: str):
    if not is_admin(message.from_user.id):
        return
    uid = _arg_int(_cmd_args(message), 0)
    if uid is None:
        await message.answer(f"Формат: /{(message.text or '/').split()[0][1:]} user_id")
        return
    amount = award_verified_xp(uid, action, actor="admin")
    if amount:
        await message.answer(f"✅ {label}: +{amount} XP пользователю {uid}")
    else:
        await message.answer(f"⚠️ Не начислено: дневной лимит или нет паспорта {uid}.")


CLUB_SEATS_OPEN = env_int("CLUB_SEATS_OPEN", 0) or 0  # из настроек сервера
CLUB_FOUNDERS_OPEN = bool(env_int("CLUB_FOUNDERS_OPEN", 0))  # из настроек сервера


def club_seats() -> int:
    """Сколько мест открыто: из настроек сервера."""
    v = SETTINGS.get("seats_open")
    return int(v) if v is not None else CLUB_SEATS_OPEN
MEMBER_PLANS = {"basic": 365, "founder": 365}


def active_members_count() -> int:
    return sum(1 for uid in PASSPORTS if is_member_active(uid))


def reward_paid_referral(referrer_id: int) -> tuple[int, bool]:
    """+120 XP рефереру (max 6/год) и +30 дней, если он сам действующий участник."""
    amount = award_verified_xp(referrer_id, "MEMBER_REFERRAL_PAID", actor="admin")
    extended = False
    if amount and is_member_active(referrer_id):
        extended = set_member(referrer_id, MEMBER_REFERRAL_PAID_DAYS, source="ref_bonus")
    return amount, extended


def sources_report() -> str:
    stats: dict[str, list[int]] = {}
    for uid, p in PASSPORTS.items():
        src = p.get("source") or "—"
        row = stats.setdefault(src, [0, 0, 0])
        row[0] += 1
        row[1] += 1 if int(p.get("xp") or 0) >= 100 else 0
        row[2] += 1 if is_member_active(uid) else 0
    if not stats:
        return "Пока пусто."
    lines = ["📍 Источники (паспорта · дошли до 100 XP · участники CC):", ""]
    for src, (n, active, members) in sorted(stats.items(), key=lambda kv: kv[1][0], reverse=True):
        lines.append(f"{src}: {n} · {active} · {members}")
    lines += ["", "Ссылка с меткой: https://t.me/SevastopolAIBot?start=src_метка (латиница, цифры, - и _)"]
    return "\n".join(lines)


# ────────────────────── клуб: условия и лист ожидания ──────────────────────

CLUB_PRICE_BASIC = env_int("CLUB_PRICE_BASIC", 5108) or 5108  # ₽ в год, считано в hubtest
CLUB_PRICE_FOUNDER = env_int("CLUB_PRICE_FOUNDER", 15108) or 15108
CLUB_INFO_BUTTON = "🔑 City Code: условия и лист ожидания"
CLUB_JOIN_BUTTON = "✋ Хочу в клуб"


def seats_free() -> int:
    """Свободные места: открытые минус действующие участники."""
    return max(0, club_seats() - active_members_count())


def founders_open() -> bool:
    v = SETTINGS.get("founders_open")
    return bool(v) if v is not None else CLUB_FOUNDERS_OPEN


def waitlist_queue() -> list[int]:
    """Кто ждёт место: Проводники (800+ XP) первыми, дальше — по дате заявки."""
    queue = [
        uid for uid, p in PASSPORTS.items()
        if p.get("club_applied_at") and not is_member_active(uid)
    ]
    return sorted(queue, key=lambda uid: (int(PASSPORTS[uid].get("xp") or 0) < 800, str(PASSPORTS[uid]["club_applied_at"])))


def waitlist_position(user_id: int) -> int | None:
    queue = waitlist_queue()
    return queue.index(user_id) + 1 if user_id in queue else None


def _rub(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def build_club_view(user_id: int):
    """City Code — пока только кнопка. Текст меняется здесь.

    Цены и условия намеренно НЕ показываем: клуб ещё не открыт.
    Кнопка ведёт в лист ожидания, он рабочий.
    """
    text = "🔑 <b>City Code</b>\n\nSoon!"
    markup = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=CLUB_JOIN_BUTTON, callback_data="club_join")]]
    )
    return text, markup

def _notify_admin(text: str):
    if bot is None:
        return
    ids = all_admin_ids()
    if not ids:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    for uid in ids:
        loop.create_task(_safe_send(uid, text))


async def _safe_send(chat_id: int, text: str, **kwargs):
    try:
        await bot.send_message(chat_id, text, **kwargs)
    except Exception as e:
        logger.warning("Не смог отправить сообщение %s: %s", chat_id, e)


def club_join(user) -> str:
    create_passport_if_not_exists(user)
    passport = migrate_passport(PASSPORTS[user.id])
    if is_member_active(user.id):
        return "🔑 Ты уже в City Code."
    if not passport.get("club_applied_at"):
        award_verified_xp(user.id, "CLUB_APPLY", actor="bot")
        if not passport.get("club_applied_at"):  # XP за заявку уже был — просто встаём в очередь
            passport["club_applied_at"] = datetime.now().isoformat()
        save_state()
        name = passport.get("name") or "Гость"
        uname = f" @{passport['username']}" if passport.get("username") else ""
        _notify_admin(f"✋ Заявка в City Code: {name}{uname} (id {user.id}), XP {passport['xp']}")
    pos = waitlist_position(user.id)
    if seats_free():
        return f"✅ Заявка принята (место {pos} в очереди). Владелец напишет тебе и пришлёт оплату."
    return f"📋 Ты в листе ожидания: место {pos}. Напишем, когда откроются места."


def waitlist_report() -> str:
    queue = waitlist_queue()
    if not queue:
        return "📋 Лист ожидания пуст."
    lines = [f"📋 Лист ожидания: {len(queue)} · открыто мест: {club_seats()} · свободно: {seats_free()}", ""]
    for i, uid in enumerate(queue[:50], 1):
        p = PASSPORTS[uid]
        uname = f" @{p['username']}" if p.get("username") else ""
        lines.append(f"{i}. {p.get('name') or 'Гость'}{uname} · id {uid} · {p.get('xp', 0)} XP · {str(p['club_applied_at'])[:10]}")
    if len(queue) > 50:
        lines.append(f"… и ещё {len(queue) - 50}")
    return "\n".join(lines)


def offer_seats() -> list[int]:
    """Свободные места → первым в листе ожидания пишем, что место открылось (один раз)."""
    offered = []
    free = seats_free() - sum(1 for uid in waitlist_queue() if PASSPORTS[uid].get("seat_offered_at"))
    for uid in waitlist_queue():
        if free <= 0:
            break
        p = PASSPORTS[uid]
        if p.get("seat_offered_at"):
            continue
        p["seat_offered_at"] = datetime.now().isoformat()
        offered.append(uid)
        free -= 1
        if bot is not None:
            try:
                asyncio.get_running_loop().create_task(bot.send_message(
                    uid, "🔑 Для тебя открылось место в City Code. Скоро напишем с оплатой — или напиши сам в «💬 Связь»."))
            except Exception as e:
                logger.warning("Не удалось написать %s: %s", uid, e)
    if offered:
        save_state()
    return offered


# ────────────────────── данные: срок хранения, удаление, бэкап ──────────────────────

DATA_KEEP_DAYS = env_int("DATA_KEEP_DAYS", 365) or 365  # политика: 1 год после последнего действия
PAYMENT_KEEP_DAYS = 5 * 365  # сведения об оплатах — 5 лет
BACKUP_DIR = env_str("BACKUP_DIR", "backups")
BACKUP_KEEP = env_int("BACKUP_KEEP", 14) or 14


def last_seen(p: dict) -> datetime | None:
    stamps = [_parse_dt(p.get("created_at"))]
    days = p.get("active_days") or []
    if days:
        stamps.append(_parse_dt(days[-1]))
    log = p.get("xp_log") or []
    if log:
        stamps.append(_parse_dt(log[-1].get("ts")))
    stamps.append(_parse_dt(p.get("member_until")))
    stamps = [d for d in stamps if d]
    return max(stamps) if stamps else None


def _drop_user_traces(user_id: int):
    global ANALYTICS_ROWS
    ANALYTICS_ROWS = [r for r in ANALYTICS_ROWS if r.get("user_id") != user_id]
    REFERRALS.pop(user_id, None)


def forget_user(user_id: int, now: datetime | None = None) -> str:
    """Удаляет данные человека. Если он платил — оставляем обезличенный след оплаты на 5 лет."""
    p = PASSPORTS.get(user_id)
    if p is None:
        return "none"
    _drop_user_traces(user_id)
    if p.get("member_plan") and not p.get("pd_removed_at"):
        PASSPORTS[user_id] = migrate_passport({
            "name": "Удалён",
            "passport_id": p.get("passport_id"),
            "member_plan": p.get("member_plan"),
            "member_until": p.get("member_until"),
            "member_source": p.get("member_source"),
            "status": "GUEST",
            "created_at": p.get("created_at"),
            "pd_removed_at": (now or datetime.now()).isoformat(),
        })
        return "anonymized"
    del PASSPORTS[user_id]
    return "deleted"


def purge_old_data(now: datetime | None = None) -> dict:
    """Раз в сутки: неактивных больше года — удаляем; следы оплат — через 5 лет."""
    global ANALYTICS_ROWS
    now = now or datetime.now()
    stats = {"deleted": 0, "anonymized": 0}
    for uid in list(PASSPORTS):
        p = PASSPORTS[uid]
        until = _parse_dt(p.get("member_until"))
        if (until and until > now) or p.get("partner"):
            continue
        if p.get("pd_removed_at"):
            removed = _parse_dt(p["pd_removed_at"])
            if removed and (now - removed).days > PAYMENT_KEEP_DAYS:
                del PASSPORTS[uid]
                stats["deleted"] += 1
            continue
        seen = last_seen(p)
        if seen and (now - seen).days > DATA_KEEP_DAYS:
            stats[forget_user(uid, now)] += 1
    cutoff = (now - timedelta(days=DATA_KEEP_DAYS)).strftime("%Y-%m-%d")
    ANALYTICS_ROWS = [r for r in ANALYTICS_ROWS if str(r.get("date", ""))[:10] >= cutoff]
    if stats["deleted"] or stats["anonymized"]:
        save_state()
        logger.info("Срок хранения: удалено %d, обезличено %d", stats["deleted"], stats["anonymized"])
    return stats


def backup_state(now: datetime | None = None) -> str | None:
    """Копия состояния в BACKUP_DIR/bot_state-ГГГГ-ММ-ДД.json, храним BACKUP_KEEP последних."""
    save_state()
    if not os.path.exists(STATE_FILE):
        return None
    now = now or datetime.now()
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, f"bot_state-{now.strftime('%Y-%m-%d')}.json")
    with open(STATE_FILE, "rb") as src, open(dst, "wb") as out:
        out.write(src.read())
    if os.name == "posix":
        os.chmod(dst, 0o600)
    old = sorted(f for f in os.listdir(BACKUP_DIR) if f.startswith("bot_state-") and f.endswith(".json"))
    for f in old[:-BACKUP_KEEP]:
        os.remove(os.path.join(BACKUP_DIR, f))
    return dst


async def daily_maintenance():
    """Раз в сутки: истёкшие членства, срок хранения данных, бэкап."""
    await asyncio.sleep(60)
    while True:
        try:
            expire_memberships()
            purge_old_data()
            backup_state()
        except Exception as e:
            logger.error("Ошибка ежедневного обслуживания: %s", e)
        await asyncio.sleep(24 * 3600)


# ────────────────────── жалобы: «этого больше нет» ──────────────────────

def _find_place_sheet(name: str):
    """Ищет лист, в котором лежит место с таким названием."""
    hits = db_health.find_in_sheets(
        {k: v for k, v in TABLE_CACHE.items() if k != "События"}, name
    )
    return hits[0] if hits else (None, None)


async def handle_report_place(call: types.CallbackQuery, data: str):
    name = data.split("|", 1)[1] if "|" in data else ""
    user = call.from_user
    if not name:
        await call.answer("Не понял, о каком месте речь.", show_alert=True)
        return

    sheet, row = _find_place_sheet(name)
    report = {
        "id": f"p{int(datetime.now().timestamp())}",
        "kind": "place",
        "sheet": sheet or "",
        "name": name,
        "user_id": user.id,
        "username": user.username or "",
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "status": "new",
    }
    DB_REPORTS.append(report)
    save_state()

    await call.answer("Спасибо! Передал владельцам — проверят и уберут.", show_alert=False)
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    who = f"@{user.username}" if user.username else str(user.id)
    text = (
        f"🚫 <b>Жалоба на место</b>\n\n"
        f"Место: <b>{esc(name)}</b>\n"
        f"Лист: {esc(sheet or 'не найден')}\n"
        f"Кто: {esc(who)}\n\n"
        f"Убрать из выдачи?"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Убрать", callback_data=f"rep_ok_{report['id']}"),
        InlineKeyboardButton(text="↩️ Оставить", callback_data=f"rep_no_{report['id']}"),
    ]])
    for uid in all_owner_ids():
        await _safe_send(uid, text, parse_mode="HTML", reply_markup=kb)


async def handle_report_event(call: types.CallbackQuery, data: str):
    parts = data.split("|")
    ev_id = parts[1] if len(parts) > 1 else ""
    title = parts[2] if len(parts) > 2 else ev_id
    user = call.from_user

    report = {
        "id": f"e{int(datetime.now().timestamp())}",
        "kind": "event",
        "ev_id": ev_id,
        "name": title,
        "user_id": user.id,
        "username": user.username or "",
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "status": "new",
    }
    DB_REPORTS.append(report)
    save_state()

    await call.answer("Спасибо! Сказал владельцам — проверят афишу.", show_alert=False)

    who = f"@{user.username}" if user.username else str(user.id)
    text = (
        f"🚫 <b>Жалоба на событие</b>\n\n"
        f"Событие: <b>{esc(title)}</b>\n"
        f"Кто: {esc(who)}\n\n"
        f"Убрать из афиши?"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Убрать", callback_data=f"rep_ok_{report['id']}"),
        InlineKeyboardButton(text="↩️ Оставить", callback_data=f"rep_no_{report['id']}"),
    ]])
    for uid in all_owner_ids():
        await _safe_send(uid, text, parse_mode="HTML", reply_markup=kb)


async def handle_report_decision(call: types.CallbackQuery, data: str):
    if not is_owner(call.from_user.id):
        await call.answer("Решают владельцы бота.", show_alert=True)
        return

    action, rep_id = data.split("_", 2)[1], data.split("_", 2)[2]
    report = next((r for r in DB_REPORTS if r.get("id") == rep_id), None)
    if report is None:
        await call.answer("Жалоба уже обработана.", show_alert=True)
        return

    name = report.get("name") or ""
    report["status"] = "archived" if action == "ok" else "kept"
    report["decided_by"] = call.from_user.id

    if action == "ok":
        if report.get("kind") == "place":
            sheet = report.get("sheet") or ""
            if not sheet:
                _, row = _find_place_sheet(name)
                sheet = _find_place_sheet(name)[0] or "Локации"
            db_health.archive_add(DB_ARCHIVE, sheet, name, "жалоба жителя")
        else:
            # событие — прячем в архиве событий
            ev_id = report.get("ev_id") or ""
            for ev in EVENTS_HUB.get("events") or []:
                if str(ev.get("id")) == str(ev_id):
                    ev["status"] = "archived"
                    break
        save_state()
        await call.answer("Убрал из выдачи.", show_alert=False)
        result = f"✅ Убрано: <b>{esc(name)}</b>"
    else:
        await call.answer("Оставил как есть.", show_alert=False)
        result = f"↩️ Оставлено: <b>{esc(name)}</b>"

    try:
        await call.message.edit_text(
            (call.message.html_text or "") + f"\n\n{result}",
            parse_mode="HTML",
        )
    except Exception:
        pass


@dp.message(Command("reports"))
async def cmd_reports(message: types.Message):
    """/reports — жалобы жителей, которые ещё ждут решения."""
    if not is_admin(message.from_user.id):
        return
    pending = [r for r in DB_REPORTS if r.get("status") == "new"]
    if not pending:
        await message.answer("✅ Жалоб нет — всё разобрано.")
        return

    lines = [f"🚫 <b>Жалобы: {len(pending)}</b>", ""]
    for r in pending[-15:]:
        kind = "место" if r.get("kind") == "place" else "событие"
        who = f"@{r['username']}" if r.get("username") else str(r.get("user_id"))
        lines.append(f"• {esc(r.get('name', ''))} — {kind}, {esc(who)}")
    lines.append("\nРешить можно в сообщении с жалобой выше.")
    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("whoami"))
async def cmd_whoami(message: types.Message):
    """/whoami — мой Telegram ID и роль в боте."""
    user = message.from_user
    uid = user.id
    if is_owner(uid):
        role = "👑 владелец"
    elif is_admin(uid):
        role = "🛠 админ"
    else:
        role = "👤 обычный житель"
    uname = f"@{user.username}" if user.username else "без username"
    await message.answer(
        f"Твой Telegram ID: <code>{uid}</code>\n"
        f"Username: {esc(uname)}\n"
        f"Роль: {role}",
        parse_mode="HTML",
    )


def _admin_list_text() -> str:
    owners = all_owner_ids()
    admins = [uid for uid in all_admin_ids() if uid not in owners]

    def label(uid: int) -> str:
        passport = PASSPORTS.get(uid) or {}
        uname = passport.get("username")
        name = passport.get("name") or passport.get("first_name") or ""
        who = f"@{uname}" if uname else "без username"
        return f"<code>{uid}</code> {esc(who)}" + (f" — {esc(name)}" if name else "")

    lines = ["👥 <b>Доступ к боту</b>", "", "<b>Владельцы</b> (полные права):"]
    if owners:
        for uid in owners:
            lines.append(f"👑 {label(uid)}")
    else:
        lines.append("— не заданы, права у всех админов")

    lines += ["", "<b>Админы</b> (без права менять доступ):"]
    if admins:
        for uid in admins:
            lines.append(f"🛠 {label(uid)}")
    else:
        lines.append("— нет")

    lines += [
        "",
        "<code>/add_owner ID</code> — сделать владельцем",
        "",
        "Свой ID человек видит командой /whoami.",
    ]
    return "\n".join(lines)


def _resolve_target_id(message: types.Message, args: list[str]):
    """Достаёт ID из аргумента, ответа на сообщение или @username из паспортов."""
    target = _arg_int(args, 0)
    if target is None and message.reply_to_message and message.reply_to_message.from_user:
        target = message.reply_to_message.from_user.id
    if target is None and args:
        wanted = args[0].strip().lstrip("@").lower()
        for uid, passport in PASSPORTS.items():
            if str((passport or {}).get("username") or "").lower() == wanted:
                target = int(uid)
                break
    return target


def _id_hint() -> str:
    return (
        "Формат: <code>/add_owner 123456789</code>\n"
        "Или ответь на сообщение человека командой /add_owner.\n"
        "Свой ID человек видит командой /whoami."
    )


def _invite_open() -> bool:
    """Код приглашения работает, пока второго владельца ещё нет."""
    if not OWNER_INVITE:
        return False
    return len(all_owner_ids()) <= 1


@dp.message(Command("add_owner"))
async def cmd_add_owner(message: types.Message):
    """/add_owner ID — сделать человека вторым владельцем с полными правами."""
    if not is_owner(message.from_user.id):
        await message.answer("Менять владельцев может только владелец.")
        return

    target = _resolve_target_id(message, _cmd_args(message))
    if target is None:
        await message.answer(_id_hint(), parse_mode="HTML")
        return

    target = int(target)
    if target in all_owner_ids():
        await message.answer(f"Этот ID уже владелец: <code>{target}</code>", parse_mode="HTML")
        return

    extra = [int(x) for x in (SETTINGS.get("extra_owners") or []) if str(x).isdigit()]
    if target not in extra:
        extra.append(target)
        SETTINGS["extra_owners"] = extra
    # Владельца не держим ещё и в списке админов.
    SETTINGS["extra_admins"] = [int(x) for x in (SETTINGS.get("extra_admins") or [])
                               if str(x).isdigit() and int(x) != target]
    save_state()

    await message.answer(
        f"👑 <b>{target}</b> теперь владелец — такие же права, как у тебя.\n\n"
        + _admin_list_text(),
        parse_mode="HTML",
    )
    if target != message.from_user.id:
        await _safe_send(
            target,
            "👑 Тебе выдали полные права владельца в боте Sevastopol AI.\n"
            "Проверь: /whoami",
        )


# ────────────────────── CITY CODE: команды администратора ──────────────────────
# Быстрее кнопок, когда нужно завести 20 партнёров подряд. Права — на сервере.

@dp.message(Command("cc_partner"))
async def cc_cmd_partner(message: types.Message):
    """ /cc_partner Название | категория | бюджет | блогер | город | клиент | резерв """
    if not is_admin(message.from_user.id):
        await message.answer("Только для администратора.")
        return
    raw = (message.text or "").split(maxsplit=1)
    if len(raw) < 2:
        await message.answer(
            "Создать партнёра:\n"
            "<code>/cc_partner Название | категория | 10 | 50 | 25 | 15 | 10</code>\n\n"
            "Доли: блогер | CITY CODE | клиент | резерв. Сумма = 100.",
            parse_mode="HTML")
        return
    fields = [f.strip() for f in raw[1].split("|")]
    title = fields[0]
    category = fields[1] if len(fields) > 1 else ""
    budget = fields[2] if len(fields) > 2 else "10"
    split = {
        "blogger": fields[3] if len(fields) > 3 else "50",
        "citycode": fields[4] if len(fields) > 4 else "25",
        "customer": fields[5] if len(fields) > 5 else "15",
        "reserve": fields[6] if len(fields) > 6 else "10",
    }
    try:
        partner = cc.create_partner(CITYCODE, title=title, category=category,
                                    budget_percent=budget, split=split,
                                    actor_id=str(message.from_user.id))
        cc_save()
    except (cc.SplitError, ValueError) as e:
        await message.answer(f"❌ {e}\n\nДоли должны в сумме давать ровно 100%.")
        return
    split_txt = " · ".join(f"{cc.SPLIT_LABELS[k]} {v:g}%" for k, v in partner["split"].items())
    await message.answer(
        f"✅ Партнёр <b>{esc(partner['title'])}</b>\n"
        f"ID: <code>{partner['partner_id']}</code>\n"
        f"Бюджет: <b>{partner['budget_percent']:g}%</b> от чека\n"
        f"{split_txt}",
        parse_mode="HTML")


@dp.message(Command("cc_blogger"))
async def cc_cmd_blogger(message: types.Message):
    """ /cc_blogger Имя [telegram_id] """
    if not is_admin(message.from_user.id):
        await message.answer("Только для администратора.")
        return
    raw = (message.text or "").split(maxsplit=2)
    if len(raw) < 2 or not raw[1].strip():
        await message.answer("Использование: <code>/cc_blogger Имя [telegram_id]</code>",
                             parse_mode="HTML")
        return
    name = raw[1].strip()
    tg_id = raw[2].strip() if len(raw) > 2 else ""
    blogger = cc.create_blogger(CITYCODE, name=name, telegram_id=tg_id,
                                actor_id=str(message.from_user.id))
    cc_save()
    await message.answer(
        f"✅ Блогер <b>{esc(blogger['name'])}</b>\n"
        f"Код: <code>{blogger['code']}</code>\n"
        f"Ссылка: {esc(cc.blogger_link(blogger, cc_bot_username()))}",
        parse_mode="HTML")


@dp.message(Command("cc_buy"))
async def cc_cmd_buy(message: types.Message):
    """ /cc_buy PT-xxxxx CC-123456 5000 [ID_заказа] """
    if not is_admin(message.from_user.id) and not cc_partner_of(message.from_user.id):
        await message.answer("Только для администратора или партнёра.")
        return
    parts = (message.text or "").split()
    if len(parts) < 4:
        await message.answer(
            "Использование:\n<code>/cc_buy PT-xxxxx CC-123456 5000</code>\n\n"
            "PT — партнёр, CC — паспорт клиента, 5000 — сумма чека.",
            parse_mode="HTML")
        return
    partner_id, passport_id, amount = parts[1], parts[2], parts[3]
    txn_id = parts[4] if len(parts) > 4 else ""
    try:
        res = cc.register_purchase(CITYCODE, partner_id=partner_id,
                                   passport_id=passport_id, amount=amount,
                                   txn_id=txn_id, source="manual",
                                   actor_id=str(message.from_user.id))
        cc_save()
    except (KeyError, ValueError) as e:
        await message.answer(f"❌ {e}")
        return
    if not res["ok"]:
        await message.answer(
            f"⏳ Такая покупка уже есть: <code>{res['transaction']['txn_id']}</code>\n"
            f"Статус: {res['transaction']['status']}. Повторно не начисляю.",
            parse_mode="HTML")
        return
    txn = res["transaction"]
    await message.answer(
        f"🧾 Покупка создана\n"
        f"ID: <code>{txn['txn_id']}</code>\n"
        f"Сумма: <b>{cc.fmt_money(txn['amount'])}</b>\n"
        f"Статус: pending\n\n"
        f"Подтвердить: /cc_confirm {txn['txn_id']}",
        parse_mode="HTML")


@dp.message(Command("cc_confirm"))
async def cc_cmd_confirm(message: types.Message):
    """ /cc_confirm TX-xxxx """
    if not is_admin(message.from_user.id):
        await message.answer("Только для администратора.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: <code>/cc_confirm TX-xxxx</code>", parse_mode="HTML")
        return
    try:
        res = cc.confirm_purchase(CITYCODE, parts[1].strip(),
                                  actor_id=str(message.from_user.id))
        cc_save()
    except KeyError:
        await message.answer("❌ Покупка не найдена")
        return
    if not res["ok"]:
        await message.answer(f"⚠️ {res['reason']} — повторно не начисляю")
        return
    calc = res.get("calc")
    if not calc:
        await message.answer("✅ Подтверждено, но начислений нет: программа партнёра не активна.")
        return
    lines = [
        "✅ <b>Подтверждено</b>",
        "",
        f"Чек: {cc.fmt_money(calc['amount'])}",
        f"Бюджет: {calc['budget_percent']:g}%",
        f"Growth Pool: <b>{cc.fmt_money(calc['pool'])}</b>",
        "",
        f"📣 Блогеру: <b>{cc.fmt_money(calc['parts']['blogger'])}</b>",
        f"🏙 CITY CODE: {cc.fmt_money(calc['parts']['citycode'])}",
        f"🎁 Клиенту: {cc.fmt_money(calc['parts']['customer'])}",
        f"🛟 Резерв: {cc.fmt_money(calc['parts']['reserve'])}",
    ]
    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("cc_stats"))
async def cc_cmd_stats(message: types.Message):
    """Сводка по системе и по блогеру, если он есть у пользователя."""
    if not cc_can_use(message.from_user.id):
        await message.answer("CITY CODE выключен.")
        return
    await message.answer(ccui.admin_text(CITYCODE) if is_admin(message.from_user.id)
                         else ccui.menu_text(CITYCODE, message.from_user.id,
                                             PASSPORTS.get(message.from_user.id),
                                             False),
                         parse_mode="HTML", reply_markup=ccui.menu_kb(app_url=MINIAPP_URL))


@dp.message(Command("forget"))
async def cmd_forget(message: types.Message):
    """/forget user_id — удалить данные по просьбе человека."""
    if not is_admin(message.from_user.id):
        return
    uid = _arg_int(_cmd_args(message), 0)
    if uid is None:
        await message.answer("Формат: /forget user_id")
        return
    result = forget_user(uid)
    save_state()
    await message.answer({
        "deleted": f"🗑 Данные {uid} удалены.",
        "anonymized": f"🗑 Данные {uid} удалены. Остался обезличенный след оплаты (5 лет, налоговый учёт).",
        "none": f"⚠️ Паспорт {uid} не найден.",
    }[result])


ADMIN_MENU_TEXT = (
    "🛠 <b>Панель владельца</b>\n"
    "<i>Выбери раздел — команды внутри.</i>"
)

ADMIN_SECTIONS = {
    "base": "🧹 База",
    "people": "👥 Люди и доступ",
    "stats": "📊 Аналитика",
}


def admin_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧹 База", callback_data="adm_sec_base")],
        [InlineKeyboardButton(text="👥 Люди и доступ", callback_data="adm_sec_people"),
         InlineKeyboardButton(text="📊 Аналитика", callback_data="adm_sec_stats")],
    ])


def admin_section_text(section: str) -> str:
    if section == "base":
        return (
            "🧹 <b>База</b>\n\n"
            "<code>/reports</code> — жалобы жителей\n"
            "<code>/backup</code> — выгрузка данных"
        )
    if section == "people":
        return (
            "👥 <b>Люди и доступ</b>\n\n"
            "<code>/whoami</code> — мой ID и роль\n"
            "<code>/add_owner ID</code> — сделать вторым владельцем\n"
            "<code>/forget ID</code> — удалить данные\n"
            "<code>/backup</code> — выгрузка данных"
        )
    if section == "stats":
        return (
            "📊 <b>Аналитика</b>\n\n"
            "Сколько людей, действий, XP и что популярно.\n"
            "Нажми «Показать цифры»."
        )
    return ADMIN_MENU_TEXT


# ────────────────────── ЛЮДИ: список паспортов с листанием и поиском ──────────────────────
# Людей смотрят не в JSON, а тут: паспорт, тег, XP, ранг. Сотни и тысячи
# человек — не проблема: показываем по 10 или 100 за раз, в памяти одна страница.

PEOPLE_PAGE_SIZES = (10, 100)


def _people_sorted(kind: str) -> list[tuple[int, dict]]:
    """Собирает паспорта. kind: "xp" — по XP, "date" — по дате входа."""
    items = []
    for uid, p in PASSPORTS.items():
        if not isinstance(p, dict):
            continue
        migrate_passport(p)
        items.append((uid, p))
    if kind == "date":
        items.sort(key=lambda x: str(x[1].get("created_at") or ""), reverse=True)
    else:
        items.sort(key=lambda x: (int(x[1].get("xp") or 0), str(x[1].get("created_at") or "")), reverse=True)
    return items


def _people_query(kind: str, query: str) -> list[tuple[int, dict]]:
    """Поиск по номеру паспорта (CC-999216) или по тегу (@name / name)."""
    q = (query or "").strip().lstrip("@").lower()
    if not q:
        return _people_sorted(kind)
    found = []
    for uid, p in _people_sorted(kind):
        pid = str(p.get("passport_id") or "").lower()
        uname = str(p.get("username") or "").lower()
        name = str(p.get("name") or "").lower()
        if q in pid or q == uname or q in name:
            found.append((uid, p))
    return found


def _person_line_compact(uid: int, p: dict) -> str:
    """Одна строка вместо двух — чтобы 100 человек влезали в сообщение."""
    xp = int(p.get("xp") or 0)
    tag = f"@{esc(p['username'])}" if p.get("username") else "—"
    return (f"<code>{esc(p.get('passport_id') or '—')}</code> {esc((p.get('name') or 'Гость')[:18])}"
            f" · {tag} · {xp} XP")


def _person_line(uid: int, p: dict) -> str:
    xp = int(p.get("xp") or 0)
    rank = get_rank(xp)
    tag = f"@{esc(p['username'])}" if p.get("username") else "<i>без тега</i>"
    status = p.get("status") or "GUEST"
    line = (f"<code>{esc(p.get('passport_id') or '—')}</code> · {esc(p.get('name') or 'Гость')}\n"
            f"   🔗 {tag} · ⚡ {xp} XP · {esc(rank)} · 🎫 {esc(status)}")
    if p.get("club_applied_at"):
        line += " · ✋ в очереди"
    return line


def build_people_view(kind: str = "xp", page: int = 0, size: int = 10,
                      query: str = "") -> tuple[str, InlineKeyboardMarkup]:
    """Экран списка людей: текст + кнопки листания, сортировки и поиска."""
    people = _people_query(kind, query)
    total = len(people)
    size = size if size in PEOPLE_PAGE_SIZES else 10
    pages = max(1, (total + size - 1) // size)
    page = max(0, min(page, pages - 1))
    chunk = people[page * size:(page + 1) * size]

    sort_label = "по XP" if kind == "xp" else "по дате"
    head = f"👥 <b>Люди</b> · {total}"
    if query:
        head += f" · поиск: <code>{esc(query)}</code>"
    lines = [head, f"<i>Сортировка: {sort_label} · стр. {page + 1}/{pages}</i>", ""]
    if not chunk:
        lines.append("Никого не нашёл. Попробуй другой тег или номер паспорта.")
    if size >= 100:
        for uid, p in chunk:
            lines.append(_person_line_compact(uid, p))
    else:
        for uid, p in chunk:
            lines.append(_person_line(uid, p))
            lines.append("")

    rows = []
    nav = []
    if pages > 1:
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"ppl_p_{kind}_{size}_{page-1}"))
        nav.append(InlineKeyboardButton(text=f"{page+1}/{pages}", callback_data="ppl_noop"))
        if page < pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"ppl_p_{kind}_{size}_{page+1}"))
    if nav:
        rows.append(nav)

    rows.append([
        InlineKeyboardButton(text=("✅ по XP" if kind == "xp" else "по XP"), callback_data=f"ppl_s_xp_{size}_0"),
        InlineKeyboardButton(text=("✅ по дате" if kind == "date" else "по дате"), callback_data=f"ppl_s_date_{size}_0"),
    ])
    rows.append([
        InlineKeyboardButton(text=("✅ 10" if size == 10 else "10"), callback_data=f"ppl_s_{kind}_10_0"),
        InlineKeyboardButton(text=("✅ 100" if size == 100 else "100"), callback_data=f"ppl_s_{kind}_100_0"),
        InlineKeyboardButton(text="🔍 Найти", callback_data="ppl_find"),
    ])
    rows.append([
        InlineKeyboardButton(text="📥 Excel-выгрузка", callback_data="ppl_export"),
        InlineKeyboardButton(text="◀️ Назад", callback_data="adm_root"),
    ])
    text = "\n".join(lines).strip()
    if len(text) > TEXT_LIMIT:
        text = text[:TEXT_LIMIT - 60] + "\n…\n<i>Остальные — на следующей странице</i>"
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def build_people_export() -> tuple[bytes, str]:
    """CSV со всеми паспортами — открывается в Excel. Для тех, кто хочет таблицу."""
    import csv
    import io as _io
    buf = _io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["паспорт", "имя", "тег", "xp", "ранг", "статус", "вход", "в клубе"])
    for _uid, p in _people_sorted("xp"):
        w.writerow([
            p.get("passport_id") or "",
            p.get("name") or "",
            ("@" + p["username"]) if p.get("username") else "",
            int(p.get("xp") or 0),
            get_rank(int(p.get("xp") or 0)),
            p.get("status") or "GUEST",
            str(p.get("created_at") or "")[:19],
            "да" if p.get("club_applied_at") else "",
        ])
    return buf.getvalue().encode("utf-8-sig"), "people.csv"


async def show_admin_section(call: types.CallbackQuery, section: str):
    """Раздел панели владельца: текст + кнопки нужных команд, чтобы не набирать руками."""
    if not is_admin(call.from_user.id):
        await call.answer("Только для администратора", show_alert=True)
        return
    if section not in ADMIN_SECTIONS:
        await call.answer()
        return
    rows = []
    if section == "stats":
        rows.append([InlineKeyboardButton(text="📊 Показать цифры", callback_data="adm_numbers")])
    if section == "people":
        rows.append([InlineKeyboardButton(text="👥 Список людей", callback_data="ppl_s_xp_10_0")])
    rows.append([InlineKeyboardButton(text="◀️ Назад", callback_data="adm_root")])
    await edit_or_reply_text(call, admin_section_text(section),
                             InlineKeyboardMarkup(inline_keyboard=rows))
    await call.answer()


# Короткий справочник — все живые команды в одном месте
def admin_help() -> str:
    return """🛠 <b>Команды владельца</b>

👥 Доступ:
/whoami · /add_owner ID · /forget ID

🧹 База:
/guide · /check_base · /reports · /backup

📅 События:
/afisha · /scan_events · /set_pub ID ГГГГ-ММ-ДД ЧЧ:ММ

📊 Аналитика:
/admin"""


SOURCE_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
PRIVACY_URL = env_str("PRIVACY_URL", "https://yurich-citycode.github.io/YuRichHUB/privacy.html")
PD_NOTICE_TEXT = (
    "🔒 Бот хранит твой Telegram ID, имя и действия в боте — для паспорта, XP и City Code. "
    "Не передаём третьим лицам. Удалить данные — напиши в «💬 Связь». "
    f"Политика: {PRIVACY_URL}"
)


def parse_start_payload(text: str | None) -> tuple[int | None, str | None]:
    """/start ref_123 → (123, None); /start src_qr-kofe1 → (None, 'qr-kofe1')."""
    args = (text or "").split()
    if len(args) < 2:
        return None, None
    payload = args[1]
    # CC-069921 — реф-ссылка по номеру паспорта
    if payload.upper().startswith("CC-"):
        return resolve_referrer(payload), None
    if payload.startswith("ref_"):
        try:
            return int(payload[4:]), None
        except ValueError:
            return None, None
    if payload.startswith("src_") and SOURCE_RE.match(payload[4:]):
        return None, payload[4:]
    # CITY CODE: код блогера ccXXXXXX — отдельная коммерческая атрибуция
    if payload.startswith("cc") and len(payload) == 8:
        return None, None
    return None, None


async def _try_owner_invite(message: types.Message) -> bool:
    """Если в /start пришёл код приглашения — делает человека владельцем."""
    if not OWNER_INVITE:
        return False
    args = _cmd_args(message)
    code = args[0].strip().upper() if args else ""
    if not code or code != OWNER_INVITE.strip().upper():
        return False

    user = message.from_user
    if is_owner(user.id):
        await message.answer("Ты уже владелец 👑")
        return True

    if len(all_owner_ids()) > 1:
        await message.answer("Код приглашения уже использован.")
        return True

    extra = [int(x) for x in (SETTINGS.get("extra_owners") or []) if str(x).isdigit()]
    if user.id not in extra:
        extra.append(user.id)
    SETTINGS["extra_owners"] = extra
    save_state()

    create_passport_if_not_exists(user)
    log_action(user.id, user.username or "", "OWNER_INVITE")

    await message.answer(
        f"👑 <b>Готово!</b>\n\n"
        f"Ты теперь владелец бота — права такие же, как у Вадима.\n\n"
        f"Проверь: /whoami",
        parse_mode="HTML",
    )
    for uid in all_owner_ids():
        if uid != user.id:
            await _safe_send(uid, f"👑 Новый владелец: @{user.username or user.id} (<code>{user.id}</code>)", parse_mode="HTML")
    return True


CITY_WIDGET_HTML = r"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
:root{color-scheme:light dark}*{box-sizing:border-box}body{margin:0;padding:20px;font:15px/1.45 system-ui,-apple-system,sans-serif;color:var(--tg-theme-text-color,#f4f1e8);background:linear-gradient(145deg,#143b42,var(--tg-theme-bg-color,#102b31) 72%)}.brand{font-size:11px;letter-spacing:.18em;color:#a9c9bd}.hero{font-size:28px;font-weight:750;margin:5px 0 3px}.sub{color:var(--tg-theme-hint-color,#a9bbb5);margin-bottom:18px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:9px}.tile,.tab{border:1px solid #ffffff24;border-radius:15px;background:#ffffff0d;color:inherit;padding:13px;text-align:left}.tile b{display:block;font-size:15px}.tile small{color:var(--tg-theme-hint-color,#a9bbb5)}.tabs{display:flex;gap:7px;overflow:auto;margin:0 -2px 13px}.tab{white-space:nowrap;padding:9px 12px}.tab.on{background:#c1a46b;color:#172c2d}.content{border-radius:16px;background:#ffffff0b;padding:15px;min-height:100px}.title{font-size:20px;font-weight:700}.row{padding:10px 0;border-bottom:1px solid #ffffff1a}.action{margin-top:14px;width:100%;border:0;border-radius:12px;padding:12px;background:#c1a46b;color:#172c2d;font-weight:700}.passport{display:block;margin-top:15px;color:var(--tg-theme-link-color,#a9d2c5);text-decoration:none}
</style><div class="brand">CITY CODE · СЕВАСТОПОЛЬ</div><div class="hero">Город ближе</div><div class="sub">Твой городской гид · 44°36′N 33°31′E</div><div id="app"></div><script>
const sections=[['home','⌂','Главная'],['food','🍽','Где поесть'],['locations','⌖','Локации'],['events','✦','События'],['routes','↗','Маршруты'],['map','◉','Живая карта'],['code','◆','CITY CODE']];let page='home';const info={home:['Твой Севастополь','Выбери, что хочется открыть.'],food:['Где поесть','Кофе · Рестораны · Кафе · Пекарни · Кондитерские · Доставки'],locations:['Локации','Открой места города и сохрани идеи для прогулки.'],events:['События','Афиша и события города.'],routes:['Маршруты','Городские маршруты и прогулки.'],map:['Живая карта','Карта города и интересные точки рядом.'],code:['CITY CODE','Привилегии, партнёры и городское сообщество.']};let current={kind:'',group:'',offset:0};function req(data){return TelegramWidget.request(data).then(r=>{if(!r.result)throw Error('empty');return JSON.parse(r.result)}).catch(()=>({error:'Не удалось загрузить. Попробуй ещё раз.'}))}function esc(s){return String(s||'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',"'":'&#39;'}[c]))}function safeurl(s){try{const u=new URL(s);return ['https:','http:'].includes(u.protocol)?u.href:''}catch(e){return ''}}function catalog(kind,group='',offset=0){current={kind,group,offset};req(`list:${kind}:${group||'-'}:${offset}`).then(renderCatalog)}function renderCatalog(d){const root=document.getElementById('body');if(!root)return;if(d.error){root.innerHTML=`<div class="row">${esc(d.error)}</div>`;return}let html=(d.groups||[]).map(g=>`<button class="tab" data-group="${esc(g.id)}">${esc(g.name)}</button>`).join('');html+='<div class="content">'+(d.items||[]).map(x=>`<div class="row"><div class="title">${esc(x.title)}</div><div>${esc(x.description)}</div>${x.extra?`<small>${esc(x.extra)}</small>`:''}${safeurl(x.map)?`<button class="action" data-link="${esc(safeurl(x.map))}">🗺 Открыть карту</button>`:''}${safeurl(x.url)?`<button class="action" data-link="${esc(safeurl(x.url))}">🌐 Открыть ссылку</button>`:''}</div>`).join('')+(!d.items?.length?'<div class="row">Пока нет записей в этом разделе.</div>':'')+'</div>';if(d.total>0)html+=`<div class="grid"><button class="tab" data-offset="${Math.max(0,d.offset-2)}" ${d.offset===0?'disabled':''}>← Назад</button><button class="tab" data-offset="${d.offset+2}" ${d.offset+2>=d.total?'disabled':''}>Далее →</button></div>`;root.innerHTML=html;root.querySelectorAll('[data-group]').forEach(b=>b.onclick=()=>catalog(current.kind,b.dataset.group,0));root.querySelectorAll('[data-offset]').forEach(b=>b.onclick=()=>catalog(current.kind,current.group,+b.dataset.offset));root.querySelectorAll('[data-link]').forEach(b=>b.onclick=()=>TelegramWidget.openLink(b.dataset.link))}function draw(){const tabs=sections.slice(1).map(x=>`<button class="tab ${page===x[0]?'on':''}" data-page="${x[0]}">${x[1]} ${x[2]}</button>`).join('');let body=page==='home'?`<div class="grid">${sections.slice(1).map(x=>`<button class="tile" data-page="${x[0]}"><b>${x[1]} ${x[2]}</b><small>${info[x[0]][1]}</small></button>`).join('')}</div>`:`<div class="content"><div class="title">${info[page][0]}</div><div class="row">${info[page][1]}</div></div><div id="body"></div>`;document.getElementById('app').innerHTML=`<div class="tabs">${tabs}</div>${body}<a class="passport" href="#" id="passport">🛂 Открыть City Passport →</a>`;document.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>{page=b.dataset.page;draw();if(page!=='home')catalog(page==='food'?'food':page==='locations'?'locations':page==='routes'?'routes':page==='events'?'events':page==='map'?'map':'code')});document.getElementById('passport').onclick=e=>{e.preventDefault();req('passport').then(d=>renderCatalog({items:[d],total:0}))}}draw();
</script>"""


@dp.widget_query()
async def city_widget_query(query: types.WidgetQuery):
    # Widget requests are deliberately allow-listed; they cannot invoke arbitrary callbacks.
    action = query.data
    if action == "passport":
        create_passport_if_not_exists(query.from_user)
        log_action(query.from_user.id, query.from_user.username, "PASSPORT_OPEN")
        expire_memberships()
        text, _markup = build_passport_view(query.from_user.id)
        result = {"title": "City Passport", "description": re.sub(r"<[^>]+>", "", text)}
        await bot.answer_widget_query(query.id, data=json.dumps(result, ensure_ascii=False)[:1000])
        return
    match = re.fullmatch(r"list:(food|locations|routes|events|map|code):([\w-]{1,32}):(\d{1,4})", action)
    if not match:
        await bot.answer_widget_query(query.id, data=json.dumps({"error": "Раздел не найден."}, ensure_ascii=False))
        return
    kind, group, offset = match.group(1), match.group(2), int(match.group(3))
    if offset > 1000:
        offset = 1000
    if kind == "food":
        group_map = {"coffee": "Кофе", "rest": "Рестораны", "cafe": "Кафе", "bakery": "Пекарни", "sweets": "Кондитерские", "delivery": "Доставки"}
        groups = [{"id": key, "name": name} for key, name in group_map.items()]
        if group == "-":
            group = "coffee"
        if group not in group_map:
            rows = []
        else:
            rows = get_places_from_sheet(group_map[group])
    elif kind in ("locations", "routes"):
        sheet = "Локации" if kind == "locations" else "Маршруты"
        rows = get_places_from_sheet(sheet)
        cats = sorted({pick(r, "Категория") for r in rows if pick(r, "Категория")})
        groups = [{"id": f"g{i}", "name": c} for i, c in enumerate(cats)]
        if group == "-":
            group = "g0" if cats else "-"
        if group.startswith("g") and group[1:].isdigit() and int(group[1:]) < len(cats):
            rows = [r for r in rows if pick(r, "Категория") == cats[int(group[1:])]]
        else:
            rows = []
    elif kind == "events":
        groups = []
        rows = events_hub.get_approved_upcoming_events(EVENTS_HUB, get_places_from_sheet("События"))
    elif kind == "map":
        rows = [r for sheet in ("Локации", "Где поесть") for r in get_places_from_sheet(sheet)]
        rows = [r for r in rows if pick(r, "Координаты")]
        groups = []
    elif kind == "code":
        create_passport_if_not_exists(query.from_user)
        text, _markup = build_club_view(query.from_user.id)
        clean = re.sub(r"<[^>]+>", "", text)
        await bot.answer_widget_query(query.id, data=json.dumps({"items": [{"title": "CITY CODE", "description": clean[:700]}], "offset": 0, "total": 0}, ensure_ascii=False))
        return
    else:
        groups = []
        rows = []
    items = []
    for row in rows[offset:offset + 2]:
        title = clean_field(str(row.get("title") or "") if kind == "events" else pick(row, "Название", default="Без названия"))
        desc = clean_field(str(row.get("description") or "") if kind == "events" else pick(row, "Описание", "Анонс", "Краткое описание"))[:180]
        coords = pick(row, "Координаты")
        map_url = yandex_maps_url(coords) if coords else clean_url(pick(row, "Ссылка на карту"))
        url = clean_url(str(row.get("buy_url") or "") if kind == "events" else pick(row, "Сайт", "Ссылка", "Билеты"))
        extra = " · ".join(x for x in ((str(row.get("date") or "") + " " + str(row.get("time") or "")).strip() if kind == "events" else pick(row, "Адрес", "Ориентир"), pick(row, "Длина/Время"), pick(row, "Сложность")) if x)[:120]
        items.append({"title": title[:100], "description": desc, "extra": extra, "map": map_url, "url": url})
    payload = {"groups": groups, "items": items, "offset": offset, "total": len(rows)}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    # Keep within Telegram's 1024-byte widget-query answer limit.
    while len(encoded.encode("utf-8")) > 1000 and len(items) > 1:
        items.pop()
        encoded = json.dumps({**payload, "items": items}, ensure_ascii=False, separators=(",", ":"))
    await bot.answer_widget_query(query.id, data=encoded)


@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    # Код приглашения владельца: /start CC-2AFH-PFBZ
    if await _try_owner_invite(message):
        return

    referrer_id, source = parse_start_payload(message.text)
    is_new_user = message.from_user.id not in PASSPORTS

    # CITY CODE: /start ccXXXXXX — закрепляем источник привлечения (один раз)
    cc_note = ""
    if CITYCODE_ENABLED:
        payload = ((message.text or "").split() + ["", ""])[1]
        if payload.startswith("cc") and len(payload) == 8:
            blogger = cc.blogger_by_code(CITYCODE, payload)
            if blogger:
                create_passport_if_not_exists(message.from_user)
                pid = PASSPORTS[message.from_user.id].get("passport_id", "")
                res = cc.attach_source(CITYCODE, message.from_user.id, pid, blogger,
                                       is_new_user=is_new_user)
                cc_save()
                if res["ok"]:
                    cc_note = f"\n\n📣 Тебя пригласил <b>{esc(blogger['name'])}</b>"
                elif res["reason"] == "already_attached":
                    cc_note = "\n\n📣 Источник привлечения уже закреплён — оставляю как есть."
                log_action(message.from_user.id, message.from_user.username or "",
                           f"CC_SRC:{payload}:{res['reason']}")
    if referrer_id is not None:
        await process_referral(message.from_user.id, referrer_id, is_new_user=is_new_user)
        source = source or "ref"
    create_passport_if_not_exists(message.from_user)
    passport = PASSPORTS[message.from_user.id]
    if source and not passport.get("source"):
        passport["source"] = source
        save_state()
    log_action(message.from_user.id, message.from_user.username or "", f"START_SRC:{source}" if source else "START")
    if not passport.get("pd_notice_at"):
        passport["pd_notice_at"] = datetime.now().isoformat(timespec="seconds")
        save_state()
        await message.answer(PD_NOTICE_TEXT, disable_web_page_preview=True)
    try:
        await check_referral_bonuses()
    except Exception as e:
        logger.warning("check_referral_bonuses: %s", e)
    try:
        expire_memberships()
    except Exception as e:
        logger.warning("expire_memberships: %s", e)

    welcome_text = (
        "Привет! Я — твой гид по Севастополю. \n"
        "Помогу найти лучшее место для еды, покажу интересные локации "
        "и расскажу, что происходит в городе. \n\n"
        "Выбирай, что тебя интересует:"
    )
    if cc_note:
        welcome_text += cc_note
    try:
        await bot.send_widget(
            chat_id=message.chat.id, html=CITY_WIDGET_HTML, width=480, height=680,
            allow_queries=True, chat_data=json.dumps({"user": message.from_user.id}, ensure_ascii=False),
            reply_markup=ReplyKeyboardRemove(),
        )
    except Exception:
        logger.exception("HTML-виджет недоступен; возвращаю штатное меню бота")
        # Telegram currently rejects sendWidget for this bot, so preserve the proven
        # interaction path instead of leaving /start with an error message.
        await message.answer("Панель управления загружена 👇", reply_markup=main_reply_keyboard)
        await send_visual_message(
            message, welcome_text, get_main_inline_kb(), title="Севастополь",
            kicker="ГОРОДСКОЙ ГИД · 44°36′N 33°31′E",
            rows=[
                ("ГОРОД", "Севастополь"),
                ("РАЗДЕЛЫ", "Где поесть · Локации · События · Маршруты"),
            ],
        )


@dp.message(F.text == "⬅️ Отмена")
async def route_checkin_cancel(message: types.Message, state: FSMContext):
    data = await state.get_data()
    if not data.get("route_checkin"):
        await message.answer("Ок.", reply_markup=main_reply_keyboard)
        return
    await state.update_data(route_checkin=None)
    await message.answer("Отменил. Маршрут никуда не делся.",
                         reply_markup=main_reply_keyboard)


@dp.message(F.location)
async def handle_user_location(message: types.Message, state: FSMContext):
    user_lat = message.location.latitude
    user_lon = message.location.longitude
    state_data = await state.get_data()

    # ── чек-ин по маршруту: человек нажал «Отметиться», бот ждёт геопозицию ──
    pending = state_data.get("route_checkin")
    if pending:
        await state.update_data(route_checkin=None)
        res = route_checkin_by_key(
            message.from_user.id,
            message.from_user.username or "",
            pending.get("route", ""),
            pending.get("point", ""),
            user_lat, user_lon,
        )
        await message.answer(
            route_checkin_reply(res, pending.get("route", "")),
            parse_mode="HTML",
            reply_markup=main_reply_keyboard,
        )
        return

    category = state_data.get("location_target_category", "coffee")
    sheet_cat = CAT_MAP.get(category, "Кофе")
    places = get_places_from_sheet(sheet_cat)
    if not places:
        await message.answer("Ошибка получения данных 😔", reply_markup=main_reply_keyboard)
        return
    places_with_distance = []
    for place in places:
        coords_str = pick(place, "Координаты")
        if not coords_str or "," not in coords_str:
            continue
        try:
            lat_str, lon_str = coords_str.split(",", 1)
            distance = calculate_distance(user_lat, user_lon, float(lat_str.strip()), float(lon_str.strip()))
        except ValueError:
            continue
        p_copy = dict(place)
        p_copy["distance"] = distance
        places_with_distance.append(p_copy)

    if not places_with_distance:
        await message.answer("Увы, не удалось рассчитать расстояние.", reply_markup=main_reply_keyboard)
        return

    places_with_distance.sort(key=lambda x: x.get("distance", 999999))
    award_activity_xp(message.from_user, "GEO_FIND")
    await message.answer("Секунду, ищу ближайшие...", reply_markup=ReplyKeyboardRemove())
    await state.update_data(filtered_places=places_with_distance, current_category=category)
    text, markup, photo_url = create_carousel_card(places_with_distance, 0, category, message.from_user.id)
    await send_message_card(message, text, markup, photo_url, reply_keyboard=main_reply_keyboard)


# ────────────────────── СОБЫТИЯ: ПАРСЕР, МОДЕРАЦИЯ, АВТОПОСТИНГ (@Sevastopol_AI) ──────────────────────

@dp.message()
async def fallback_message(message: types.Message, state: FSMContext):
    text = (message.text or message.caption or "").strip()

    # Поиск человека: владелец нажал «🔍 Найти» и прислал тег или номер паспорта
    st = await state.get_data()
    if st.get("people_find") and is_admin(message.from_user.id) and text:
        await state.update_data(people_find=False)
        text2, kb = build_people_view("xp", 0, 10, query=text.lstrip("@"))
        await message.answer(text2, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        return

    if text.startswith(SUGGEST_WEB_PREFIX):
        user = message.from_user
        create_passport_if_not_exists(user)
        await state.clear()
        award_activity_xp(user, "SUGGEST_PLACE")
        log_action(user.id, user.username or "", "SUGGEST_WEB_SUBMIT")
        if not all_admin_ids():
            logger.warning("Админы не заданы — веб-предложение не переслано")
        else:
            for _uid in all_admin_ids():
                try:
                    await message.copy_to(chat_id=_uid)
                except Exception as e:
                    logger.warning("Не удалось переслать веб-предложение %s: %s", _uid, e)
        await message.answer(
            "Спасибо! 🙌 Передала владельцу бота — проверим и добавим место в базу. "
            f"Если место примут — +{XP_VERIFIED_REWARDS['PLACE_ACCEPTED']} XP в паспорт."
        )
        return

    # Если владелец бота переслал пост или кинул анонс с фото/текстом в личку — сразу делаем карточку события!
    if is_admin(message.from_user.id) and (message.forward_origin or message.photo or len(text) >= 35):
        ents = (message.entities or []) + (message.caption_entities or [])
        ent_urls = [e.url for e in ents if getattr(e, "url", None)]
        photo_id = message.photo[-1].file_id if message.photo else ""
        ev = events_hub.parse_Event_from_forwarded(text, entities_urls=ent_urls, photo_file_id=photo_id)
        EVENTS_HUB.setdefault("items", {})[ev["id"]] = ev
        save_state()
        await _send_moderation_card(message.chat.id, ev)
        return

    await message.answer("Я понимаю только кнопки 🙂 Нажми «🏠 Главное меню» ниже — и покажу город.", reply_markup=get_main_inline_kb())


# ────────────────────── запуск ──────────────────────

NO_TOKEN_HELP = """
❌ Токен бота не задан!

1) Файл .env рядом со скриптом (шаблон — .env.example):
       TG_TOKEN=123456789:AAABBBCCC
2) Переменная окружения:
       export TG_TOKEN=123456789:AAABBBCCC
3) Docker:
       docker run -e TG_TOKEN=123456789:AAABBBCCC ...
4) systemd:
       EnvironmentFile=/etc/sevastopol-ai-bot.env
5) Google Colab:
       os.environ["TG_TOKEN"] = "123456789:AAABBBCCC"

Токен выдаёт @BotFather → /mybots → API Token.
Хранение, ротация и секреты — в SECURITY.md.
"""


def citycode_diagnostic() -> str:
    """Диагностика изоляции. Печатается при старте ДО подключения к Telegram.

    ТЗ требует подтвердить, что тестовая копия не трогает рабочие данные.
    Здесь это видно глазами, без чтения кода.
    """
    lines = ["", "=" * 62, "  ДИАГНОСТИКА ЗАПУСКА", "=" * 62]
    lines.append(f"  Бот:              {BOT_LABEL}")
    lines.append(f"  Токен:            {'задан (значение скрыто)' if TG_TOKEN else 'НЕТ ТОКЕНА'}")
    lines.append(f"  Файл состояния:   {STATE_FILE}")
    lines.append(f"  Папка бэкапов:    {BACKUP_DIR}")
    lines.append(f"  Google-таблица:   {SPREADSHEET_ID}")
    lines.append(f"  Тестовый режим:   {'ДА' if TEST_MODE else 'нет'}")
    lines.append(f"  Платежи:          {'РАЗРЕШЕНЫ' if PAYMENTS_ENABLED else 'выключены'}")
    lines.append(f"  Публикации:       {'РАЗРЕШЕНЫ' if CHANNEL_PUBLISH_ENABLED else 'выключены'}")
    lines.append(f"  CITY CODE:        {'включён' if CITYCODE_ENABLED else 'выключен'}")
    lines.append(f"  Mini App:         {MINIAPP_URL or 'не задан (кнопки нет)'}")
    if CITYCODE_ADMIN_ONLY:
        lines.append("  Доступ:           только администраторы")
    lines.append("")

    # Проверки безопасности: тестовая копия не должна указывать на рабочие данные
    warnings = []
    if MINIAPP_URL_WARNING:
        warnings.append(MINIAPP_URL_WARNING)
    if TEST_MODE:
        if STATE_FILE == "bot_state.json":
            warnings.append("STATE_FILE не переопределён — совпадает с основным ботом")
        if BACKUP_DIR == "backups":
            warnings.append("BACKUP_DIR не переопределён — бэкапы попадут к основному")
        if not SPREADSHEET_ID:
            lines.append("  ✅ Google Sheets не подключена; используется локальный read-only snapshot")
        elif SPREADSHEET_ID == DEFAULT_SPREADSHEET_ID or SPREADSHEET_ID in OLD_SPREADSHEET_IDS:
            warnings.append("TEST_MODE указывает на известную рабочую таблицу")
        if not PAYMENTS_ENABLED:
            lines.append("  ✅ Платежи выключены — реальных списаний не будет")
        if warnings:
            lines.append("")
            for w in warnings:
                lines.append(f"  ❌ {w}")
            lines.append("")
            lines.append("  ЗАПУСК ЗАПРЕЩЁН: изоляция не подтверждена.")
            return "\n".join(lines)
        lines.append("  ✅ Изоляция подтверждена")
    else:
        lines.append("  ℹ️  Не тестовый режим: это рабочий запуск.")
    lines.append("=" * 62)
    return "\n".join(lines)


def citycode_isolation_ok() -> bool:
    """Fail closed unless TEST storage/sheets/side-effect switches are isolated."""
    if not TEST_MODE:
        return True
    isolated_paths = STATE_FILE != "bot_state.json" and BACKUP_DIR != "backups"
    isolated_sheet = SPREADSHEET_ID not in ({DEFAULT_SPREADSHEET_ID} | OLD_SPREADSHEET_IDS)
    side_effects_disabled = not PAYMENTS_ENABLED and not CHANNEL_PUBLISH_ENABLED
    return isolated_paths and isolated_sheet and side_effects_disabled


async def main():
    # HTML widgets are an optional enhancement; standard Telegram UI must remain
    # available when the Bot API/client does not expose widget methods.
    if not hasattr(Bot, "send_widget") or not hasattr(Bot, "answer_widget_query"):
        logger.info("HTML widgets unavailable; standard Telegram menu remains enabled")
    load_state()
    warn_insecure_files()
    print(citycode_diagnostic(), flush=True)
    if not citycode_isolation_ok():
        print("\n❌ Тестовая изоляция не подтверждена — выход.\n", flush=True)
        sys.exit(3)
    if CITYCODE_ENABLED:
        logger.info("CITY CODE включён: партнёров %d, блогеров %d, покупок %d",
                    len(CITYCODE["partners"]), len(CITYCODE["bloggers"]),
                    len(CITYCODE["transactions"]))
    else:
        logger.info("CITY CODE выключен (CITYCODE_ENABLED=0) — клон как основной бот")
    if not TG_TOKEN or "ЗАМЕНИ" in TG_TOKEN:
        print(NO_TOKEN_HELP, flush=True)
        sys.exit(2)
    if not all_admin_ids():
        logger.warning("Админы не заданы: /admin и пересылка предложений с формы отключены")
    global bot
    bot = Bot(token=TG_TOKEN)
    logger.info("Первое обновление кэша таблиц...")
    try:
        await asyncio.wait_for(refresh_cache_once(), timeout=120)
    except Exception as e:
        logger.warning("Не удалось загрузить таблицу при старте: %s", e)
        logger.info("Бот стартует, кэш обновится в фоне")

    global cache_task, maintenance_task
    cache_task = asyncio.create_task(update_sheets_cache())
    maintenance_task = asyncio.create_task(daily_maintenance())
    # Чистое меню команд: юзер видит 5 пунктов, а не простыню из 40
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="🏠 Главное меню"),
        ])
        logger.info("Меню команд обновлено")
    except Exception as e:
        logger.warning("Не удалось обновить меню команд: %s", e)

    logger.info("Удаляю вебхуки и запускаю бота...")
    try:
        await bot.delete_webhook(drop_pending_updates=True)
    except Exception as e:
        print("\n" + "!" * 70, flush=True)
        print("❌ БОТ НЕ ЗАПУСТИЛСЯ: Telegram API не принял подключение.", flush=True)
        print(f"   Причина: {e}", flush=True)
        print("   Чаще всего: токен отозван/неверен (401) — перевыпусти у @BotFather,", flush=True)
        print("   либо нет доступа к api.telegram.org, либо бот уже запущен", flush=True)
        print("   в другом месте с этим же токеном.", flush=True)
        print("!" * 70 + "\n", flush=True)
        logger.error("Не удалось подключиться к Telegram API: %s", e)
        await bot.session.close()
        sys.exit(1)
    logger.info("🚀 Бот запущен")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        save_state()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Бот остановлен.")
