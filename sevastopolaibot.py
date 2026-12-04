# -*- coding: utf-8 -*-
"""Sevastopol AI Bot — телеграм-гид по Севастополю. Данные из Google Sheets, кэш в памяти."""

import asyncio
import html
import io
import json
import logging
import math
import os
import random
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

# ────────────────────── конфигурация ──────────────────────

BASE_DIR = Path(__file__).resolve().parent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_SPREADSHEET_ID = "1Pg6js5B9VvZ00c-VPW_QNK9cvY12hRgM"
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

TG_TOKEN = env_str("TG_TOKEN") or env_str("BOT_TOKEN")
SPREADSHEET_ID = env_str("SPREADSHEET_ID", DEFAULT_SPREADSHEET_ID)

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

# ────────────────────── кэш ──────────────────────

TABLE_CACHE = {"Где поесть": [], "Локации": [], "Маршруты": [], "События": []}
ANALYTICS_ROWS: list[dict] = []
DAILY_STATS: dict = {}
EVENTS_HUB: dict = events_hub.ensure_events_store({})
SETTINGS: dict = {}  # то, что владелец меняет командами: seats_open, founders_open
DB_ARCHIVE: dict = {}  # убранные из выдачи места: ключ "Лист::название" -> причина
DB_REPORTS: list[dict] = []  # жалобы жителей «этого больше нет» на проверке у владельцев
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


LOCAL_XLSX = Path(__file__).resolve().with_name("Sevastopol AI База.xlsx")


async def _open_excel():
    """Копия из Google Sheets; если Google недоступен или таблица закрыта — локальный файл."""
    loop = asyncio.get_running_loop()
    url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/export?format=xlsx"
    logger.info("🔄 Кэш: обновление из Google Sheets")
    try:
        content = await loop.run_in_executor(None, _download_xlsx, url)
        return await loop.run_in_executor(None, pd.ExcelFile, io.BytesIO(content))
    except Exception as e:
        if not LOCAL_XLSX.exists():
            raise
        logger.warning("Google Sheets недоступен (%s) — беру локальную копию %s", e, LOCAL_XLSX.name)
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
        if isinstance(data.get("db_archive"), dict):
            DB_ARCHIVE.update(data["db_archive"])
        if isinstance(data.get("db_reports"), list):
            DB_REPORTS[:] = [r for r in data["db_reports"] if isinstance(r, dict)]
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

XP_LEVELS = (100, 300, 800, 2000, 4000, 7000)

XP_RANKS = (
    (100, "Гость города"),
    (300, "Житель"),
    (800, "Исследователь"),
    (2000, "Проводник"),
    (4000, "Амбассадор"),
    (7000, "Легенда города"),
)


def calculate_level(xp: int) -> int:
    """Числовой уровень 0..6, выровнен с сеткой рангов (а не формула √)."""
    level = 0
    for threshold in XP_LEVELS:
        if xp >= threshold:
            level += 1
    return level


def get_rank(xp: int) -> str:
    for threshold, rank in XP_RANKS:
        if xp < threshold:
            return rank
    return "City Code"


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
    return f"https://t.me/SevastopolAIBot?start=ref_{user_id}"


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


async def edit_or_reply_text(call: types.CallbackQuery, text: str, reply_markup):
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


def yandex_maps_url(coords: str) -> str:
    return f"https://yandex.ru/maps/?text={urllib.parse.quote(coords.replace(' ', ''))}"


def _truncate_for_caption(text: str, limit: int = 1000) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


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

def create_carousel_card(places, index: int, category_key: str, user_id=None):
    if not places or index < 0 or index >= len(places):
        return "Заведение не найдено", None, None
    item = places[index]
    total = len(places)
    name = pick(item, "Название", default="Без названия")
    raw_photo = clean_url(pick(item, "Ссылка на фото"))
    photo_url = raw_photo if is_direct_image_url(raw_photo) else ""
    description = pick(item, "Описание")
    address = pick(item, "Адрес", default="Адрес не указан")
    district = pick(item, "Район")
    coords = pick(item, "Координаты")
    phone = pick(item, "Телефон")
    work_time = pick(item, *WORK_TIME_KEYS)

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

    share_text = f"🔥 Нашёл классное место в Севастополе: «{name}»\n\n📍 Адрес: {address_text}"
    if work_time:
        share_text += f"\n🕒 Время работы: {work_time}"
    if phone:
        share_text += f"\n📞 Телефон: {phone}"
    share_text += "\n\nСкинула Кира из Sevastopol AI: https://t.me/SevastopolAiBot"
    share_link = yandex_maps_url(coords) if coords else "https://t.me"
    share_url = f"https://t.me/share/url?url={urllib.parse.quote(share_link)}&text={urllib.parse.quote(share_text)}"
    inline_keyboard.append([InlineKeyboardButton(text="⭐ Сохранить / Скинуть другу", url=share_url)])
    # кнопка «Карточка для поста» — только владельцам, жители её не видят
    if is_admin(user_id):
        inline_keyboard.append([InlineKeyboardButton(text="🎨 Карточка для поста", callback_data=f"artmake|{category_key}|{index}")])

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


def create_location_carousel(places, index: int, category_key: str):
    if not places or index < 0 or index >= len(places):
        return "Локация не найдена", None, None
    item = places[index]
    total = len(places)
    name = pick(item, "Название", default="Без названия")
    raw_photo = clean_url(pick(item, "Ссылка на фото"))
    photo_url = raw_photo if is_direct_image_url(raw_photo) else ""
    description = pick(item, "Описание")
    orientir = pick(item, "Ориентир", default="Не указан")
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

    share_text = f"📍 Крутая локация в Севастополе: {name}\n\n🗺 Ориентир: {orientir}\n\nСкинула Кира из Sevastopol AI: https://t.me/SevastopolAiBot"
    share_link = yandex_maps_url(coords) if coords else "https://t.me"
    share_url = f"https://t.me/share/url?url={urllib.parse.quote(share_link)}&text={urllib.parse.quote(share_text)}"
    inline_keyboard.append([InlineKeyboardButton(text="⭐ Сохранить / Скинуть другу", url=share_url)])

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


def create_route_carousel(places, index: int, category_key: str):
    if not places or index < 0 or index >= len(places):
        return "Маршрут не найден", None, None
    item = places[index]
    total = len(places)
    name = pick(item, "Название", default="Без названия")
    raw_photo = clean_url(pick(item, "Ссылка на фото"))
    photo_url = raw_photo if is_direct_image_url(raw_photo) else ""
    description = pick(item, "Описание")
    duration = pick(item, "Длина/Время", default="Не указано")
    difficulty = pick(item, "Сложность", default="Не указана")
    map_url = clean_url(pick(item, "Ссылка на карту"))
    coords = pick(item, "Координаты")

    head = f"🗺 <b>{esc(name)}</b>\n\n⏱ <b>Длина/Время:</b> {esc(duration)}\n📊 <b>Сложность:</b> {esc(difficulty)}\n\n"
    desc_prefix = "📝 <b>Маршрут:</b>\n"
    if photo_url:
        text = fit_caption(head, description, desc_prefix)
    else:
        text = head + (desc_prefix + esc(description) if description else "")

    inline_keyboard = []
    if map_url:
        inline_keyboard.append([InlineKeyboardButton(text="🗺 Открыть карту маршрута", url=map_url)])
    if coords:
        inline_keyboard.append([InlineKeyboardButton(text="🍔 Съестное рядом", callback_data=f"foodnear_rt_{category_key}_{index}")])

    share_text = f"🗺 Интересный маршрут в Севастополе: {name}\n\n⏱ Длина/Время: {duration}\n📊 Сложность: {difficulty}\n\nСкинула Кира из Sevastopol AI: https://t.me/SevastopolAiBot"
    share_link = map_url or "https://t.me"
    share_url = f"https://t.me/share/url?url={urllib.parse.quote(share_link)}&text={urllib.parse.quote(share_text)}"
    inline_keyboard.append([InlineKeyboardButton(text="⭐ Сохранить / Скинуть другу", url=share_url)])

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
    await edit_or_reply_text(call, "Шо именно мы ищем? Выбирай категорию: 👇", kb)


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
    await edit_or_reply_text(call, "Выбери интересующую категорию локаций: 👇", kb)
    await call.answer()


async def show_routes_menu(call: types.CallbackQuery):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🥾 Пешие", callback_data="rtselect_Пешие"), InlineKeyboardButton(text="🚲 Вело", callback_data="rtselect_Велосипед")],
            [InlineKeyboardButton(text="🚗 Авто", callback_data="rtselect_Авто"), InlineKeyboardButton(text="🌊 Вода", callback_data="rtselect_Вода")],
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="main_menu")],
        ]
    )
    await edit_or_reply_text(call, "Выбери формат твоего трипа: 👇", kb)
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
    text, markup, photo_url = create_location_carousel(found, 0, category)
    await send_card(call, text, markup, photo_url)


async def show_route_category(call: types.CallbackQuery, state: FSMContext, category: str):
    all_routes = get_places_from_sheet("Маршруты")
    found = [r for r in all_routes if category.lower() in str(r.get("Категория", "")).lower()]
    if not found:
        await call.answer(f"Маршруты типа «{category}» сейчас прокладываются! 🧭", show_alert=True)
        return
    await state.update_data(rt_places=found)
    text, markup, photo_url = create_route_carousel(found, 0, category)
    await send_card(call, text, markup, photo_url)


async def _send_carousel_page(call, text, markup, photo_url):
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
    text, markup, photo_url = create_location_carousel(places, index, category)
    await _send_carousel_page(call, text, markup, photo_url)


async def show_route_page(call: types.CallbackQuery, state: FSMContext, category: str, index: int):
    state_data = await state.get_data()
    places = state_data.get("rt_places") or [r for r in get_places_from_sheet("Маршруты") if category.lower() in str(r.get("Категория", "")).lower()]
    text, markup, photo_url = create_route_carousel(places, index, category)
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
    text, markup, photo_url = create_location_carousel(places, index, category)
    await _send_carousel_page(call, text, markup, photo_url)


async def _random_carousel_route(call: types.CallbackQuery, state: FSMContext, category: str):
    state_data = await state.get_data()
    places = state_data.get("rt_places") or [r for r in get_places_from_sheet("Маршруты") if category.lower() in str(r.get("Категория", "")).lower()]
    if not places:
        await call.answer(f"Маршрутов типа «{category}» пока нет 😔", show_alert=True)
        return
    index = random.randint(0, len(places) - 1)
    text, markup, photo_url = create_route_carousel(places, index, category)
    await _send_carousel_page(call, text, markup, photo_url)


async def send_message_card(message: types.Message, text, markup, photo_url, reply_keyboard=None):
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


# ────────────────────── колбэки ──────────────────────

@dp.callback_query()
async def callback_handler(call: types.CallbackQuery, state: FSMContext):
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

    if data == "main_menu":
        log_action(call.from_user.id, call.from_user.username, "BTN_MAIN_MENU")
        award_activity_xp(call.from_user, "BTN_MAIN_MENU")
        await state.clear()
        await edit_or_reply_text(call, "Выбирай категорию:", get_main_inline_kb())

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

    elif data.startswith("evadm_"):
        await handle_event_admin_callback(call)

    elif data == "evd_one_by_one":
        await _one_by_one_events(call)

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

    elif data.startswith("afish_"):
        await handle_afisha_callback(call, data.split("afish_", 1)[1])

    elif data in ("evd_go_all", "evd_bot_all", "evd_del_all"):
        await _bulk_events_action(call, {"evd_go_all": "go", "evd_bot_all": "bot", "evd_del_all": "del"}[data])

    elif data.startswith("artpub_"):
        await handle_art_publish(call)

    elif data.startswith("artmake|"):
        await handle_art_make(call, data)


# ────────────────────── сообщения ──────────────────────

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


@dp.message(Command("pulse"))
async def cmd_pulse_card(message: types.Message):
    """Вертикальный дашборд 01 / DAILY PULSE для публикации в ТГ / X / Инсту."""
    if not is_admin(message.from_user.id):
        return
    snap = _build_snapshot()
    loop = asyncio.get_running_loop()
    png_bytes = await loop.run_in_executor(None, city_intel.render_daily_pulse_card, snap)
    caption = (
        f"🛰 <b>SEVASTOPOL AI // DAILY BOT PULSE</b>\n"
        f"Срез: {snap['generated_at_msk']}\n\n"
        f"• Действий: <b>{snap['total_actions']}</b> ({snap['avg_intensity']} на жителя)\n"
        f"• Паспортов: <b>{snap['passports_count']}</b> · Конверсия в City Code: <b>{snap['club_conv']}%</b>"
    )
    await message.answer_photo(
        photo=BufferedInputFile(png_bytes, filename="sevastopol_ai_daily_pulse.png"),
        caption=caption,
        parse_mode="HTML",
    )


@dp.message(Command("quant"))
async def cmd_quant_card(message: types.Message):
    """Широкоформатный терминал 04 / QUANT MATRIX + радар 03 / CITY DEMAND."""
    if not is_admin(message.from_user.id):
        return
    snap = _build_snapshot()
    loop = asyncio.get_running_loop()
    quant_png = await loop.run_in_executor(None, city_intel.render_quant_matrix_card, snap)
    radar_png = await loop.run_in_executor(None, city_intel.render_city_map_card, snap)
    await message.answer_photo(
        photo=BufferedInputFile(quant_png, filename="sevastopol_ai_quant_matrix.png"),
        caption=f"📊 <b>04 / FEATURE & COHORT INTELLIGENCE MATRIX</b> ({snap['generated_at_msk']})",
        parse_mode="HTML",
    )
    await message.answer_photo(
        photo=BufferedInputFile(radar_png, filename="sevastopol_ai_city_radar.png"),
        caption=f"🧭 <b>03 / CITY DEMAND TELEMETRY</b> ({snap['generated_at_msk']})",
        parse_mode="HTML",
    )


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


@dp.message(Command("mark_cohort"))
async def cmd_mark_cohort(message: types.Message):
    """/mark_cohort alpha — помечает текущую волну пользователей и сохраняет всех ранних как beta."""
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    tag = (args[0] if args else "beta").strip().lower()[:24]
    updated = 0
    for p in PASSPORTS.values():
        if not p.get("cohort"):
            p["cohort"] = tag
            updated += 1
    SETTINGS["default_cohort"] = tag
    save_state()
    await message.answer(
        f"✅ Текущая волна для новых жителей: <b>{esc(tag)}</b>.\n"
        f"Существующие паспорта ({len(PASSPORTS)} шт.) зафиксированы в базе (обновлено без метки: {updated}).",
        parse_mode="HTML",
    )


# ────────────────────── админ-команды экономики ──────────────────────

def _cmd_args(message: types.Message) -> list[str]:
    return (message.text or "").split()[1:]


def _arg_int(args: list[str], index: int):
    try:
        return int(args[index])
    except (IndexError, ValueError):
        return None


@dp.message(Command("grant_place", "xp_place"))
async def cmd_grant_place(message: types.Message):
    """/xp_place user_id (старое имя /grant_place) — принятое место после модерации (+100 XP)."""
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    uid = _arg_int(args, 0)
    if uid is None:
        await message.answer("Формат: /grant_place user_id")
        return
    amount = award_verified_xp(uid, "PLACE_ACCEPTED", actor="admin")
    if amount:
        await message.answer(f"✅ Место принято: +{amount} XP пользователю {uid}")
    else:
        await message.answer(f"⚠️ Не начислено. Есть ли паспорт у {uid}?")


@dp.message(Command("checkin"))
async def cmd_checkin(message: types.Message):
    """/checkin user_id event_id — чекин хостом на событии (+100 XP, 1/событие)."""
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    uid = _arg_int(args, 0)
    event_id = args[1] if len(args) > 1 else ""
    if uid is None or not event_id:
        await message.answer("Формат: /checkin user_id event_id")
        return
    amount = award_verified_xp(uid, "EVENT_CHECKIN", actor="admin", meta={"event_id": event_id})
    if amount:
        await message.answer(f"✅ Чекин {event_id}: +{amount} XP пользователю {uid}")
    else:
        await message.answer("⚠️ Не начислено: чекин уже был или паспорта нет.")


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


@dp.message(Command("xp_route"))
async def cmd_xp_route(message: types.Message):
    """/xp_route user_id — принятый маршрут (+150 XP)."""
    await _simple_verified(message, "ROUTE_ACCEPTED", "Маршрут принят")


@dp.message(Command("xp_fix"))
async def cmd_xp_fix(message: types.Message):
    """/xp_fix user_id — принятая правка фото/координат (+15 XP, max 3/день)."""
    await _simple_verified(message, "PLACE_FIX_ACCEPTED", "Правка принята")


@dp.message(Command("xp_review"))
async def cmd_xp_review(message: types.Message):
    """/xp_review user_id — отзыв с фактом (+15 XP, max 2/день)."""
    await _simple_verified(message, "REVIEW_ACCEPTED", "Отзыв принят")


CLUB_SEATS_OPEN = env_int("CLUB_SEATS_OPEN", 0) or 0  # стартовое число мест; дальше меняется командой /seats
CLUB_FOUNDERS_OPEN = bool(env_int("CLUB_FOUNDERS_OPEN", 0))  # стартовое; дальше /founders on|off


def club_seats() -> int:
    """Сколько мест открыто: то, что владелец поставил командой /seats, иначе из настроек."""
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


@dp.message(Command("sources"))
async def cmd_sources(message: types.Message):
    """/sources — откуда пришли люди: QR, посты, партнёры (метки src_)."""
    if not is_admin(message.from_user.id):
        return
    await message.answer(sources_report(), disable_web_page_preview=True)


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
    free = seats_free()
    per_day = math.floor(CLUB_PRICE_BASIC / 365)
    founder_line = (
        f"• Основатель — {_rub(CLUB_PRICE_FOUNDER)} ₽ в год + набор основателя"
        if founders_open()
        else f"• Основатель — {_rub(CLUB_PRICE_FOUNDER)} ₽ в год + набор; 50 мест, откроются позже"
    )
    lines = [
        "🔑 <b>City Code</b> — клуб Севастополя.",
        "",
        "Что даёт: привилегии 3–7% у партнёров клуба по паспорту в этом боте.",
        "Всё, что в боте бесплатно, остаётся бесплатным.",
        "",
        f"• Базовый — {_rub(CLUB_PRICE_BASIC)} ₽ в год (меньше {per_day + 1} ₽ в день)",
        founder_line,
        "",
        "Мест немного: новые открываем вместе с новыми партнёрами, чтобы вас хорошо принимали.",
    ]
    if free:
        lines += [f"✅ Свободно мест: {free}. Нажми «{CLUB_JOIN_BUTTON}» — пришлём оплату по СБП и чек."]
    else:
        lines += [
            "⏳ Свободных мест пока нет — подключаем партнёров.",
            "Встань в лист ожидания: платить сейчас не нужно, напишем первым.",
            "Проводники (800+ XP) — в начале списка.",
        ]
    lines += ["", "Вернуть деньги можно в любой момент — за неиспользованные дни."]
    pos = waitlist_position(user_id)
    if pos:
        lines += ["", f"📋 Ты в листе ожидания: место {pos}."]
        return "\n".join(lines), None
    markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=CLUB_JOIN_BUTTON, callback_data="club_join")]])
    return "\n".join(lines), markup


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
        _notify_admin(f"✋ Заявка в City Code: {name}{uname} (id {user.id}), XP {passport['xp']}. Очередь: /waitlist")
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
    lines += ["", "Оплатил → /paid user_id basic|founder"]
    return "\n".join(lines)


@dp.message(Command("club"))
async def cmd_club(message: types.Message):
    create_passport_if_not_exists(message.from_user)
    log_action(message.from_user.id, message.from_user.username, "CLUB_INFO")
    text, markup = build_club_view(message.from_user.id)
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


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


@dp.message(Command("guide", "info", "help_base"))
async def cmd_guide(message: types.Message):
    """/guide — как заполнять базу и что делать каждую неделю."""
    text = (
        "<b>📘 Как вести базу</b>\n\n"
        "<b>Заполняем только мы с Вадиком.</b> Жители присылают идеи через форму «Предложить место», "
        "мы проверяем и вписываем строку сами.\n\n"
        "<b>Сеть = много строк, по одной на точку.</b> У «Т.Д.» 29 адресов — это 29 строк, "
        "и это правильно: человек ищет ближайшую точку, бот считает расстояние до каждой.\n"
        "Повтор — только когда совпадают и название, и адрес.\n\n"
        "<b>Обязательные поля:</b>\n"
        "• место: Категория, Название, Описание, Адрес, Район, Координаты, Фото, Время\n"
        "• локация: Категория, Название, Описание, Ориентир, Координаты, Фото\n"
        "• событие: Категория, Дата (ДД.ММ.ГГГГ), Место, Название, Описание\n\n"
        "<b>Категория строго из списка</b>, иначе место не появится в меню.\n\n"
        "<b>Фото — прямая ссылка</b> на картинку (.jpg/.png/XXXL), не страница заведения.\n\n"
        "<b>Каждую неделю:</b>\n"
        "1. 3–5 событий на выходные\n"
        "2. 2–3 новых места\n"
        "3. 1 пост в канал: /art или /postcard\n"
        "4. /what_to_add — где проседает\n"
        "5. /check_base — ошибки\n\n"
        "Полная инструкция: docs/BASE_GUIDE.md в репозитории бота."
    )
    await message.answer(text[:4000], parse_mode="HTML")


@dp.message(Command("base", "baza", "база"))
async def cmd_base_map(message: types.Message):
    """/base — карта базы: сколько строк, что заполнено, чего не хватает."""
    if not is_admin(message.from_user.id):
        return

    lines = ["<b>🗂 Твоя база сейчас</b>", ""]
    plan = {
        "Где поесть": ("Категория", 2, ["Название", "Адрес", "Координаты", "Описание", "Время работы", "Ссылка на фото", "Телефон"]),
        "Локации": ("Категория", 1, ["Название", "Ориентир", "Координаты", "Описание", "Ссылка на фото"]),
        "События": ("Категория", 3, ["Название", "Дата", "Место", "Описание", "Ссылка на афишу"]),
        "Маршруты": ("Категория", 1, ["Название", "Описание", "Ссылка на карту"]),
    }
    from collections import Counter

    for sheet, (cat_col, name_col, need) in plan.items():
        rows = all_sheets_raw().get(sheet, [])
        if not rows:
            lines.append(f"<b>{sheet}</b> — пусто")
            continue
        cats = Counter(str(r.get(cat_col) or "—").strip() for r in rows)
        cat_line = ", ".join(f"{k} {v}" for k, v in cats.most_common())
        lines.append(f"<b>{sheet}</b> — {len(rows)} строк")
        lines.append(f"   <i>{cat_line}</i>")

        misses = []
        for field in need:
            empty = sum(1 for r in rows if not str(r.get(field) or "").strip())
            if empty:
                misses.append(f"{field} ({empty})")
        if misses:
            lines.append("   ⚠️ пусто: " + ", ".join(misses))
        else:
            lines.append("   ✅ все ключевые поля заполнены")

    # тренд добавления: что появлялось в последние дни
    new_rows = [r for r in all_sheets_raw().get("Где поесть", []) if str(r.get("Дата добавления") or "").strip()]
    if new_rows:
        lines.append(f"\n🆕 добавлено с датой: {len(new_rows)}")

    lines.append("\n<i>/check_base — детальная проверка ошибок</i>")
    lines.append("<i>/art Название — карточка места для поста</i>")
    await message.answer("\n".join(lines)[:4000], parse_mode="HTML")


@dp.message(Command("what_to_add", "plan"))
async def cmd_what_to_add(message: types.Message):
    """/what_to_add — что в базе проседает и что добавить в первую очередь."""
    if not is_admin(message.from_user.id):
        return
    food = all_sheets_raw().get("Где поесть", [])
    locs = all_sheets_raw().get("Локации", [])
    ev = all_sheets_raw().get("События", [])
    routes = all_sheets_raw().get("Маршруты", [])

    def count(rows, sheet_col, value):
        return sum(1 for r in rows if str(r.get(sheet_col) or "").strip().lower() == value.lower())

    def without(rows, field):
        return sum(1 for r in rows if not str(r.get(field) or "").strip())

    out = ["<b>🎯 Что добавить в первую очередь</b>", ""]

    # 1. События — самое слабое место
    dated = sum(1 for r in ev if str(r.get("Дата") or "").strip())
    if len(ev) < 10 or dated < 5:
        out.append(f"<b>1. События</b> — {len(ev)} строк, с датой {dated}.")
        out.append("   Это то, что люди открывают чаще всего. Нужно 10–15 живых событий на месяц.")
    elif dated:
        out.append(f"<b>1. События</b> — {len(ev)} (с датой {dated}). Ок, но держи свежим.")

    # 2. Локации без фото
    no_photo = without(locs, "Ссылка на фото")
    if no_photo:
        out.append(f"<b>2. Фото локаций</b> — у {no_photo} из {len(locs)} пусто.")
        out.append("   Локации с фото в боте выглядят в 3 раза лучше: карточка получается как журнальная.")
    else:
        out.append(f"<b>2. Фото локаций</b> — ✅ у всех {len(locs)} есть.")

    # 3. Что заведений мало по категориям
    cats = {}
    for r in food:
        c = str(r.get("Категория") or "").strip()
        if c:
            cats[c] = cats.get(c, 0) + 1
    thin = [(c, n) for c, n in sorted(cats.items(), key=lambda x: x[1]) if n < 10]
    if thin:
        out.append("<b>3. Тонкие категории</b> — меньше 10 мест:")
        for c, n in thin[:5]:
            out.append(f"   • {c}: {n}")
    else:
        out.append(f"<b>3. Категории</b> — ✅ во всех 10+ мест.")

    # 4. Маршруты
    if len(routes) < 5:
        out.append(f"<b>4. Маршруты</b> — всего {len(routes)}. Добавь 3–5 пеших, это сильная фишка города.")
    elif without(routes, "Ссылка на карту"):
        out.append(f"<b>4. Маршруты</b> — у {without(routes, 'Ссылка на карту')} нет ссылки на карту.")

    out.append("")
    out.append("<i>Добавлять: просто допиши строку в Google Sheets — бот подхватит за 5 минут.</i>")
    await message.answer("\n".join(out)[:4000], parse_mode="HTML")


@dp.message(Command("check_base"))
async def cmd_check_base(message: types.Message):
    """/check_base — проверка таблицы: пустые строки, места без адреса и фото, настоящие повторы."""
    if not is_admin(message.from_user.id):
        return
    await message.answer("Считаю… 🔎")
    report = db_health.audit_all(all_sheets_raw(), DB_ARCHIVE)
    await message.answer(db_health.format_audit(report)[:4000], parse_mode="HTML")


async def handle_art_make(call: types.CallbackQuery, data: str):
    """Кнопка на карточке места: собрать художественную карточку для поста."""
    if not is_admin(call.from_user.id):
        await call.answer("Это только для владельцев", show_alert=True)
        return
    parts = data.split("|")
    if len(parts) < 3:
        await call.answer("Не понял, какое место", show_alert=True)
        return
    cat_key, idx_raw = parts[1], parts[2]
    try:
        index = int(idx_raw)
    except (TypeError, ValueError):
        await call.answer("Не понял номер", show_alert=True)
        return

    sheet = CAT_MAP.get(cat_key, "Кофе")
    places = get_places_from_sheet(sheet)
    if not places or index >= len(places):
        await call.answer("Карточка устарела — открой место заново", show_alert=True)
        return

    item = places[index]
    await call.answer("Рисую…")
    loop = asyncio.get_running_loop()
    png = await loop.run_in_executor(
        None, lambda: card_art.render_place_card(item, pick(item, "Категория"), index, len(places))
    )
    if not png:
        await call.message.answer("Не смог собрать карточку.")
        return
    try:
        with open(str(BASE_DIR / "last_card.jpg"), "wb") as f:
            f.write(png)
    except Exception:
        pass
    from aiogram.types import BufferedInputFile
    name = pick(item, "Название", default="place")
    try:
        await call.message.answer_photo(
            photo=BufferedInputFile(png, filename="card.jpg"),
            caption=f"<b>{esc(name)}</b>\nКарточка для поста. Можешь отправить в канал вручную или нажать /art заново с другим названием.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="📤 В канал", callback_data="artpub_last")
            ]]),
        )
    except Exception as e:
        logger.warning("artmake: %s", e)


async def handle_art_publish(call: types.CallbackQuery):
    """Публикует последнюю собранную карточку в канал."""
    if not is_admin(call.from_user.id):
        await call.answer("Это только для владельцев", show_alert=True)
        return
    path = BASE_DIR / "last_card.jpg"
    if not path.exists():
        await call.answer("Карточка не найдена — сделай /art заново", show_alert=True)
        return
    channel = SETTINGS.get("channel") or CHANNEL_ID
    if not channel:
        await call.answer("Канал не задан в настройках", show_alert=True)
        return
    try:
        from aiogram.types import FSInputFile
        await bot.send_photo(chat_id=channel, photo=FSInputFile(str(path)))
        await call.answer("Опубликовал в канал ✅", show_alert=True)
    except Exception as e:
        logger.warning("artpub: %s", e)
        await call.answer("Не смог опубликовать — проверь права бота в канале", show_alert=True)


@dp.message(Command("art", "artcard", "poster"))
async def cmd_art(message: types.Message):
    """/art Название — художественная карточка места/локации/события из базы."""
    if not is_admin(message.from_user.id):
        return
    query = " ".join(_cmd_args(message)).strip()
    if not query:
        await message.answer(
            "Формат: <code>/art Кофе в Окнах</code>\n"
            "Сделаю карточку-постер: фото из таблицы, художественный фон, текст.\n"
            "Для поста в канал: <code>/cover Заголовок поста</code>",
            parse_mode="HTML",
        )
        return

    await message.answer("Рисую карточку… 🎨")

    # ищем по всем листам
    hits = []
    for sheet, rows in all_sheets_raw().items():
        if sheet in ("Analytics", "People", "Passport", "Меню Справочник", "Лист9"):
            continue
        for row in rows:
            name = pick(row, "Название")
            if query.lower() in name.lower():
                hits.append((sheet, row))
    if not hits:
        await message.answer(f"Не нашёл «{esc(query)}» в базе.", parse_mode="HTML")
        return

    sheet, row = hits[0]
    name = pick(row, "Название", default="Место")

    def _render():
        if sheet == "События":
            return card_art.render_event_card(row)
        return card_art.render_place_card(row, pick(row, "Категория"), distance_m=None)

    loop = asyncio.get_running_loop()
    png = await loop.run_in_executor(None, _render)
    if not png:
        await message.answer("Не смог собрать карточку — проверь фото и текст в строке.")
        return

    from aiogram.types import BufferedInputFile
    photo = BufferedInputFile(png, filename="sevastopol_ai_card.jpg")

    # заодно текст под пост в канал
    desc = pick(row, "Описание")
    addr = pick(row, "Адрес", "Ориентир")
    hours = pick(row, "Время работы")
    caption = f"<b>{esc(name)}</b>"
    if addr:
        caption += f"\n📍 {esc(addr)}"
    if hours:
        caption += f"\n🕒 {esc(hours.splitlines()[0] if hours else '')}"

    markup = None
    try:
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📤 В канал", callback_data=f"artpub_{sheet[:6]}_{name[:24]}")
        ]])
    except Exception:
        pass

    try:
        await message.answer_photo(photo=photo, caption=caption[:1000], reply_markup=markup, parse_mode="HTML")
    except Exception as e:
        logger.warning("art: не смог отправить фото: %s", e)
        await message.answer("Карточка собралась, но отправка не удалась.")

    # сбрасываем картинку в файл, чтобы можно было переслать в канал вручную
    try:
        with open(str(BASE_DIR / "last_card.jpg"), "wb") as f:
            f.write(png)
    except Exception:
        pass


@dp.message(Command("postcard", "post"))
async def cmd_postcard(message: types.Message):
    """/postcard Заголовок | подзаголовок — обложка + готовый текст для канала."""
    if not is_admin(message.from_user.id):
        return
    raw = " ".join(_cmd_args(message)).strip()
    if not raw:
        await message.answer(
            "Формат: <code>/postcard Где пить кофе утром | Семь мест, которые открываются раньше города</code>\n"
            "Пришлю обложку и текст поста в канал.",
            parse_mode="HTML",
        )
        return
    title, _, sub = raw.partition("|")
    title = title.strip()
    sub = sub.strip()
    await message.answer("Собираю пост… 📰")

    def _render():
        return card_art.render_cover(title, subtitle=sub, kicker="СЕВАСТОПОЛЬ AI")

    loop = asyncio.get_running_loop()
    png = await loop.run_in_executor(None, _render)
    if not png:
        await message.answer("Не смог собрать обложку.")
        return
    from aiogram.types import BufferedInputFile
    try:
        await message.answer_photo(
            photo=BufferedInputFile(png, filename="post_cover.jpg"),
            caption=f"<b>{esc(title)}</b>" + (f"\n\n{esc(sub)}" if sub else ""),
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning("postcard: %s", e)
        return

    # готовый текст поста для копипасты
    body = f"{title}\n\n{sub}\n\nСевастополь AI — гид по городу: https://t.me/SevastopolAiBot"
    await message.answer(
        "Текст поста (скопируй целиком):\n\n<code>" + esc(body) + "</code>",
        parse_mode="HTML",
    )


@dp.message(Command("cover"))
async def cmd_cover(message: types.Message):
    """/cover Заголовок — обложка поста для канала (арт + крупный заголовок)."""
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    if not args:
        await message.answer(
            "Формат: <code>/cover Где пить кофе, когда все спят</code>\n"
            "Сделаю обложку 1080×1350: акварельный Севастополь + заголовок.",
            parse_mode="HTML",
        )
        return
    title = " ".join(args).strip()
    await message.answer("Собираю обложку… 🖼")

    def _render():
        return card_art.render_cover(title, subtitle="", kicker="СЕВАСТОПОЛЬ AI")

    loop = asyncio.get_running_loop()
    png = await loop.run_in_executor(None, _render)
    if not png:
        await message.answer("Не смог собрать обложку.")
        return
    from aiogram.types import BufferedInputFile
    try:
        await message.answer_photo(
            photo=BufferedInputFile(png, filename="cover.jpg"),
            caption=f"<b>{esc(title)}</b>\n\nОбложка для поста. Текст под неё напиши сам или попроси /digest.",
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning("cover: %s", e)


@dp.message(Command("archive"))
async def cmd_archive(message: types.Message):
    """/archive Название — убрать место из выдачи (без правки таблицы)."""
    if not is_admin(message.from_user.id):
        return
    query = " ".join(_cmd_args(message)).strip()
    if not query:
        await message.answer(
            "Формат: <code>/archive Дельфинарий в Артбухте</code>\n"
            "Посмотреть архив: /archived",
            parse_mode="HTML",
        )
        return

    hits = db_health.find_in_sheets(all_sheets_raw(), query)
    if not hits:
        await message.answer(f"Не нашёл «{esc(query)}» в базе.", parse_mode="HTML")
        return

    added = []
    for sheet, row in hits[:10]:
        name = pick(row, "Название", default=query)
        db_health.archive_add(DB_ARCHIVE, sheet, name, "закрыто")
        added.append(f"• {esc(name)} ({esc(sheet)})")
    save_state()

    await message.answer(
        "🗄 <b>Убрано из выдачи</b>\n\n" + "\n".join(added) +
        "\n\nВернуть: /unarchive Название\nСписок: /archived",
        parse_mode="HTML",
    )


@dp.message(Command("unarchive"))
async def cmd_unarchive(message: types.Message):
    """/unarchive Название — вернуть место в выдачу."""
    if not is_admin(message.from_user.id):
        return
    query = " ".join(_cmd_args(message)).strip()
    if not query:
        await message.answer("Формат: <code>/unarchive Дельфинарий</code>", parse_mode="HTML")
        return
    count = db_health.archive_remove(DB_ARCHIVE, query)
    if count:
        save_state()
        await message.answer(f"↩️ Вернул в выдачу: {count}. Проверь через /archived")
    else:
        await message.answer(f"В архиве нет «{esc(query)}». Смотри /archived", parse_mode="HTML")


@dp.message(Command("archived"))
async def cmd_archived(message: types.Message):
    """/archived — что сейчас убрано из выдачи."""
    if not is_admin(message.from_user.id):
        return
    await message.answer(db_health.format_archived(DB_ARCHIVE)[:4000], parse_mode="HTML")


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
        "<code>/add_admin ID</code> — сделать админом",
        "<code>/del_admin ID</code> — убрать из доступа",
        "",
        "Свой ID человек видит командой /whoami.",
    ]
    return "\n".join(lines)


@dp.message(Command("admins"))
async def cmd_admins(message: types.Message):
    """/admins — кто сейчас админ."""
    if not is_admin(message.from_user.id):
        return
    await message.answer(_admin_list_text(), parse_mode="HTML")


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
            "Проверь: /whoami, /admins",
        )


@dp.message(Command("add_admin"))
async def cmd_add_admin(message: types.Message):
    """/add_admin ID — добавить админа (можно ответом на сообщение человека)."""
    if not is_owner(message.from_user.id):
        await message.answer("Менять админов может только владелец.")
        return

    args = _cmd_args(message)
    target = _resolve_target_id(message, args)
    if target is None:
        await message.answer(
            "Формат: <code>/add_admin 123456789</code>\n"
            "Или ответь на сообщение человека командой /add_admin.\n"
            "Свой ID человек видит командой /whoami.",
            parse_mode="HTML",
        )
        return

    if target in all_admin_ids():
        await message.answer(f"Этот ID уже админ: <code>{target}</code>", parse_mode="HTML")
        return

    extra = [int(x) for x in (SETTINGS.get("extra_admins") or []) if str(x).isdigit()]
    extra.append(int(target))
    SETTINGS["extra_admins"] = extra
    save_state()

    passport = PASSPORTS.get(int(target)) or {}
    who = f"@{passport['username']}" if passport.get("username") else str(target)
    await message.answer(
        f"✅ Добавил админа: <b>{esc(who)}</b> (<code>{target}</code>)\n\n" + _admin_list_text(),
        parse_mode="HTML",
    )
    if int(target) != int(message.from_user.id):
        await _safe_send(
            int(target),
            "🛠 Тебе выдали права админа в боте Sevastopol AI.\n"
            "Проверь: /admins, /admin",
        )


@dp.message(Command("del_admin"))
async def cmd_del_admin(message: types.Message):
    """/del_admin ID — убрать админа, которого добавили в боте."""
    if not is_owner(message.from_user.id):
        await message.answer("Менять админов может только владелец.")
        return

    target = _arg_int(_cmd_args(message), 0)
    if target is None and message.reply_to_message and message.reply_to_message.from_user:
        target = message.reply_to_message.from_user.id
    if target is None:
        await message.answer("Формат: <code>/del_admin 123456789</code>", parse_mode="HTML")
        return

    if target in OWNER_IDS:
        await message.answer(
            f"<code>{target}</code> прописан владельцем в настройках сервера.\n"
            "Убери его из OWNER_IDS и перезапусти бота.",
            parse_mode="HTML",
        )
        return

    extra_owners = [int(x) for x in (SETTINGS.get("extra_owners") or []) if str(x).isdigit()]
    if target in extra_owners:
        if target == message.from_user.id:
            await message.answer("Себя убрать нельзя — попроси второго владельца.")
            return
        SETTINGS["extra_owners"] = [x for x in extra_owners if x != target]
        save_state()
        await message.answer(
            f"🗑 <code>{target}</code> больше не владелец.\n\n" + _admin_list_text(),
            parse_mode="HTML",
        )
        return

    if target in ADMIN_IDS:
        await message.answer(
            f"<code>{target}</code> прописан в настройках сервера (ADMIN_IDS).\n"
            "Убери его там и перезапусти бота.",
            parse_mode="HTML",
        )
        return

    extra = [int(x) for x in (SETTINGS.get("extra_admins") or []) if str(x).isdigit()]
    if target not in extra:
        await message.answer(f"<code>{target}</code> и так не админ.", parse_mode="HTML")
        return

    SETTINGS["extra_admins"] = [x for x in extra if x != target]
    save_state()
    await message.answer(
        f"🗑 Убрал админа: <code>{target}</code>\n\n" + _admin_list_text(),
        parse_mode="HTML",
    )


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
    "events": "📅 События",
    "base": "🧹 База",
    "cards": "🎨 Карточки",
    "people": "👥 Люди и доступ",
    "stats": "📊 Аналитика",
}


def admin_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📅 События", callback_data="adm_sec_events")],
        [InlineKeyboardButton(text="🧹 База", callback_data="adm_sec_base"),
         InlineKeyboardButton(text="🎨 Карточки", callback_data="adm_sec_cards")],
        [InlineKeyboardButton(text="👥 Люди и доступ", callback_data="adm_sec_people"),
         InlineKeyboardButton(text="📊 Аналитика", callback_data="adm_sec_stats")],
    ])


def admin_section_text(section: str) -> str:
    v = XP_VERIFIED_REWARDS
    if section == "events":
        return (
            "📅 <b>События</b>\n\n"
            "<code>/afisha</code> — панель афиши и очереди канала\n"
            "<code>/scan_events</code> — собрать свежие анонсы\n"
            "<code>/queue</code> — что уйдёт в канал\n"
            "<code>/digest</code> — пост «Афиша выходных»\n"
            "<code>/post_digest</code> — выпустить дайджест сейчас\n"
            "<code>/event_sources</code> — источники парсера\n\n"
            "<i>Или просто перешли боту пост с афишей — сделаю карточку.</i>"
        )
    if section == "base":
        return (
            "🧹 <b>База</b>\n\n"
            "<code>/guide</code> — как вести базу\n"
            "<code>/base</code> — что заполнено\n"
            "<code>/what_to_add</code> — что добавить первым\n"
            "<code>/check_base</code> — пустые строки и повторы\n"
            "<code>/reports</code> — жалобы жителей\n"
            "<code>/archive Название</code> — убрать из выдачи\n"
            "<code>/archived</code> · <code>/unarchive Название</code>"
        )
    if section == "cards":
        return (
            "🎨 <b>Карточки</b>\n\n"
            "<code>/art Название</code> — карточка места или события\n"
            "<code>/postcard Заголовок | подзаголовок</code> — обложка + текст\n"
            "<code>/cover Заголовок</code> — только обложка\n"
            "<code>/pulse</code> · <code>/quant</code> — PNG-дашборды"
        )
    if section == "people":
        return (
            "👥 <b>Люди и доступ</b>\n\n"
            "<code>/whoami</code> — мой ID и роль\n"
            "<code>/admins</code> — кто владелец, кто админ\n"
            "<code>/add_owner ID</code> · <code>/add_admin ID</code> · <code>/del_admin ID</code>\n"
            "<code>/waitlist</code> — лист ожидания\n"
            "<code>/seats</code> · <code>/founders on|off</code>\n"
            "<code>/backup</code> — выгрузка данных\n"
            "<code>/forget ID</code> — удалить данные"
        )
    if section == "stats":
        return (
            "📊 <b>Аналитика</b>\n\n"
            "<code>/sources</code> — откуда пришли люди\n"
            "<code>/mark_cohort beta|alpha</code> — волна пользователей\n"
            "<code>/pulse</code> · <code>/quant</code> — карточки PNG"
        )
    return ADMIN_MENU_TEXT


async def show_admin_section(call: types.CallbackQuery, section: str):
    if not is_admin(call.from_user.id):
        await call.answer("Только для администратора", show_alert=True)
        return
    rows = []
    if section == "stats":
        rows.append([InlineKeyboardButton(text="📈 Показать цифрами", callback_data="adm_numbers")])
    rows.append([InlineKeyboardButton(text="⬅️ Разделы", callback_data="adm_root")])
    await edit_or_reply_text(call, admin_section_text(section), InlineKeyboardMarkup(inline_keyboard=rows))


# Полный справочник оставлен для /help_admin (по требованию, не мешает)
def admin_help() -> str:
    v = XP_VERIFIED_REWARDS
    return f"""🛠 <b>Все команды владельца</b>

👥 Доступ:
/whoami · /admins · /add_owner ID · /add_admin ID · /del_admin ID

🧹 База:
/guide · /base · /what_to_add · /check_base · /reports
/archive Название · /unarchive Название · /archived

🎨 Карточки:
/art Название · /postcard Заголовок | подзаголовок · /cover Заголовок

📊 Аналитика:
/admin · /pulse · /quant · /backup · /mark_cohort beta|alpha · /sources

📅 События:
/afisha · /scan_events · /queue · /set_pub ID ГГГГ-ММ-ДД ЧЧ:ММ
/digest · /post_digest · /event_sources · /add_source @канал · /del_source номер

🔑 Экономика:
/seats [N] · /founders on|off · /waitlist
/paid user_id basic|founder [referrer_id] · /ref_paid referrer_id · /set_member user_id days source
/xp_place · /xp_route · /xp_fix · /xp_review · /checkin user_id event_id
/partner_node user_id node_id · /revoke_xp user_id amount причина · /forget user_id"""


@dp.message(Command("help_admin"))
async def cmd_help_admin(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    await message.answer(admin_help())


@dp.message(Command("set_member"))
async def cmd_set_member(message: types.Message):
    """/set_member user_id days source — членство руками (paid/partner/...)."""
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    uid = _arg_int(args, 0)
    days = _arg_int(args, 1)
    source = args[2] if len(args) > 2 else "paid"
    if uid is None or days is None:
        await message.answer("Формат: /set_member user_id days source")
        return
    if set_member(uid, days, source):
        p = PASSPORTS[uid]
        await message.answer(f"✅ Членство {uid}: {p['status']} до {p['member_until'][:10]} (source={p['member_source']})")
    else:
        await message.answer(f"⚠️ Паспорт {uid} не найден.")


@dp.message(Command("revoke_xp"))
async def cmd_revoke_xp(message: types.Message):
    """/revoke_xp user_id amount reason — антифарм, снятие XP."""
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    uid = _arg_int(args, 0)
    amount = _arg_int(args, 1)
    reason = " ".join(args[2:]) or "без причины"
    if uid is None or amount is None:
        await message.answer("Формат: /revoke_xp user_id amount reason")
        return
    if revoke_xp(uid, amount, reason):
        await message.answer(f"✅ Снято {amount} XP у {uid} ({reason}). Осталось: {PASSPORTS[uid]['xp']} XP")
    else:
        await message.answer(f"⚠️ Паспорт {uid} не найден.")


@dp.message(Command("activate_node", "partner_node"))
async def cmd_activate_node(message: types.Message):
    """/activate_node user_id node_id — узел подключён (+200) или жив 30 дней (+80)."""
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    uid = _arg_int(args, 0)
    node_id = args[1] if len(args) > 1 else ""
    if uid is None or not node_id:
        await message.answer("Формат: /activate_node user_id node_id")
        return
    passport = PASSPORTS.get(uid)
    already = bool(passport and any(n.get("node_id") == node_id for n in migrate_passport(passport)["partner_nodes"]))
    action = "PARTNER_NODE_30D" if already else "PARTNER_NODE_CONNECTED"
    amount = award_verified_xp(uid, action, actor="admin", meta={"node_id": node_id})
    if amount:
        await message.answer(f"✅ Узел {node_id}: +{amount} XP ({action}) пользователю {uid}")
    else:
        await message.answer("⚠️ Не начислено: рано (30 дней не прошло) или паспорта нет.")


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
    if payload.startswith("ref_"):
        try:
            return int(payload[4:]), None
        except ValueError:
            return None, None
    if payload.startswith("src_") and SOURCE_RE.match(payload[4:]):
        return None, payload[4:]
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
        f"Проверь: /whoami и /admins\n"
        f"Все команды: /help_admin",
        parse_mode="HTML",
    )
    for uid in all_owner_ids():
        if uid != user.id:
            await _safe_send(uid, f"👑 Новый владелец: @{user.username or user.id} (<code>{user.id}</code>)", parse_mode="HTML")
    return True


@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    # Код приглашения владельца: /start CC-2AFH-PFBZ
    if await _try_owner_invite(message):
        return

    referrer_id, source = parse_start_payload(message.text)
    is_new_user = message.from_user.id not in PASSPORTS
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
    await message.answer("Панель управления загружена 👇", reply_markup=main_reply_keyboard)
    await message.answer(welcome_text, reply_markup=get_main_inline_kb())


@dp.message(F.location)
async def handle_user_location(message: types.Message, state: FSMContext):
    user_lat = message.location.latitude
    user_lon = message.location.longitude
    state_data = await state.get_data()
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

def _event_moderation_kb(ev_id: str, status: str = "pending") -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="⚡ В канал сейчас", callback_data=f"evadm_now_{ev_id}"),
            InlineKeyboardButton(text="⏰ По расписанию + в бот", callback_data=f"evadm_sched_{ev_id}"),
        ],
        [
            InlineKeyboardButton(text="🤖 Только в бота", callback_data=f"evadm_bot_{ev_id}"),
            InlineKeyboardButton(text="🗑 Скрыть", callback_data=f"evadm_del_{ev_id}"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _send_moderation_card(chat_id: int, ev: dict):
    preview = events_hub.build_moderation_preview(ev)
    kb = _event_moderation_kb(ev["id"], ev.get("status", "pending"))
    photo = ev.get("photo") or ""
    if photo:
        try:
            await bot.send_photo(chat_id=chat_id, photo=photo, caption=preview[:1000], reply_markup=kb, parse_mode="HTML")
            return
        except Exception as e:
            logger.warning("Превью события без фото (%s)", e)
    await bot.send_message(chat_id=chat_id, text=preview, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)


# ────────────────────── сводка новых событий одним экраном ──────────────────────

def _short_md(d) -> str:
    """«05.12» — короткая дата для списков."""
    if d is None:
        return "—.—"
    return d.strftime("%d.%m")


def build_events_digest_screen(events: list[dict], past: list[dict] = None) -> tuple[str, InlineKeyboardMarkup]:
    """Один экран вместо пачки карточек: список строк «дата · место · название» + кнопки."""
    past = past or []
    today = events_hub.now_msk().date()
    by_day: dict = {}
    for ev in events:
        d = events_hub._ev_date_obj(ev.get("date"))
        by_day.setdefault(d, []).append(ev)

    lines = [f"📡 <b>Новые события · {len(events)}</b>"]
    if past:
        lines.append(f"<i>Прошедших отброшено: {len(past)}</i>")
    lines.append("")

    for d in sorted([x for x in by_day if x is not None]) + ([None] if None in by_day else []):
        if d is not None:
            if d == today:
                label = "Сегодня"
            elif d == today + timedelta(days=1):
                label = "Завтра"
            else:
                label = _short_md(d)
        else:
            label = "Без даты"
        lines.append(f"<b>{label}</b>")
        for ev in by_day[d][:6]:
            title = str(ev.get("title") or "Без названия")
            if len(title) > 46:
                title = title[:45].rstrip() + "…"
            place = str(ev.get("place") or "").strip()
            if place.lower() in ("севастополь", ""):
                place = ""
            tail = f" · {esc(place[:24])}" if place else ""
            lines.append(f"  · {esc(title)}{tail}")
        if len(by_day[d]) > 6:
            lines.append(f"  <i>…и ещё {len(by_day[d]) - 6}</i>")
        lines.append("")

    rows = [
        [InlineKeyboardButton(text=f"🚀 Всё в канал ({len(events)})", callback_data="evd_go_all")],
        [
            InlineKeyboardButton(text=f"🤖 Всё в бота ({len(events)})", callback_data="evd_bot_all"),
            InlineKeyboardButton(text="🗑 Скрыть всё", callback_data="evd_del_all"),
        ],
        [InlineKeyboardButton(text="🔍 Разобрать по одному", callback_data="evd_one_by_one")],
    ]
    return "\n".join(lines).strip(), InlineKeyboardMarkup(inline_keyboard=rows)


async def send_events_digest(chat_id: int, added: list[dict], past: list[dict] = None, note: str = ""):
    """Шлёт ОДИН экран со свежими событиями. Прошедшие — сразу в expired, не показываем."""
    past = past or []
    for ev in past:
        if ev.get("status") == "pending":
            ev["status"] = "expired"
    if past:
        save_state()
    if not added:
        text = "✅ Новых актуальных анонсов нет."
        if past:
            text += f"\n<i>Отброшено прошедших: {len(past)}</i>"
        await bot.send_message(chat_id, text + note, parse_mode="HTML")
        return
    text, kb = build_events_digest_screen(added, past)
    await bot.send_message(chat_id, text + note, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)


def _pending_events(limit: int = 40) -> list[dict]:
    """Ожидающие решения, только актуальные, по дате."""
    items = [v for v in (EVENTS_HUB.get("items") or {}).values() if v.get("status") == "pending"]
    fresh, _ = events_hub.split_fresh_and_past(items)
    fresh.sort(key=lambda x: (str(x.get("date") or "9999"), str(x.get("time") or "99:99")))
    return fresh[:limit]


async def _bulk_events_action(call: types.CallbackQuery, action: str):
    """Массовое действие над всеми ожидающими событиями."""
    if not is_admin(call.from_user.id):
        await call.answer("Только для администратора", show_alert=True)
        return
    pending = _pending_events(limit=200)
    if not pending:
        await call.answer("Очередь пуста", show_alert=True)
        return
    done = 0
    for ev in pending:
        try:
            if action == "del":
                ev["status"] = "rejected"
            elif action == "bot":
                ev["status"] = "bot_only"
            elif action == "go":
                ok, _ = await publish_event_to_channel(ev)
                if ok:
                    done += 1
                continue
            done += 1
        except Exception as e:
            logger.warning("Массовое действие %s для %s: %s", action, ev.get("id"), e)
    save_state()
    label = {"del": "скрыто", "bot": "добавлено в афишу бота", "go": "опубликовано в канале"}.get(action, "обработано")
    try:
        await call.message.edit_text(
            f"✅ {done} из {len(pending)} — {label}.",
            parse_mode="HTML",
        )
    except Exception:
        await call.answer(f"{done} — {label}")
    await call.answer(f"{done} {label}")


async def _one_by_one_events(call: types.CallbackQuery):
    """Разбор по одному: очередь по одному событию, с прогрессом."""
    if not is_admin(call.from_user.id):
        await call.answer("Только для администратора", show_alert=True)
        return
    pending = _pending_events(limit=200)
    if not pending:
        await call.answer("Очередь пуста", show_alert=True)
        return
    await call.message.edit_text(
        f"🔍 Разбор по одному · осталось <b>{len(pending)}</b>\n<i>Жми кнопки под карточкой.</i>",
        parse_mode="HTML",
    )
    await _send_moderation_card(call.message.chat.id, pending[0])
    await call.answer()



async def publish_event_to_channel(ev: dict) -> tuple[bool, str]:
    """Публикует событие в @Sevastopol_AI с афишей и кнопками «🎟 Билеты» + «🧭 Открыть гид»."""
    target_channel = EVENTS_HUB.get("channel") or CHANNEL_ID or "@Sevastopol_AI"
    me = await bot.get_me()
    bot_uname = me.username or "SevastopolAiBot"
    post_html = events_hub.build_channel_post(ev, bot_username=bot_uname)

    btn_rows = []
    buy_url = clean_url(ev.get("buy_url") or "")
    if buy_url:
        btn_rows.append([InlineKeyboardButton(text="🎟 Билеты и подробности", url=buy_url)])
    btn_rows.append([InlineKeyboardButton(text="🧭 Открыть гид Sevastopol AI", url=f"https://t.me/{bot_uname}?start=src_afisha")])
    markup = InlineKeyboardMarkup(inline_keyboard=btn_rows)

    photo = ev.get("photo") or ""
    try:
        if photo:
            try:
                await bot.send_photo(chat_id=target_channel, photo=photo, caption=post_html[:1020], reply_markup=markup, parse_mode="HTML")
            except Exception:
                await bot.send_message(chat_id=target_channel, text=post_html, reply_markup=markup, parse_mode="HTML", disable_web_page_preview=True)
        else:
            await bot.send_message(chat_id=target_channel, text=post_html, reply_markup=markup, parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        return False, str(e)

    ev["status"] = "posted"
    ev["posted_at"] = events_hub.now_msk().strftime("%d.%m.%Y %H:%M")
    save_state()
    return True, target_channel


async def handle_event_admin_callback(call: types.CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Только для администратора", show_alert=True)
        return
    parts = (call.data or "").split("_", 2)
    if len(parts) < 3:
        return
    action, ev_id = parts[1], parts[2]
    items = EVENTS_HUB.setdefault("items", {})
    ev = items.get(ev_id)
    if not ev:
        await call.answer("Событие не найдено", show_alert=True)
        return

    if action == "now":
        ok, info = await publish_event_to_channel(ev)
        if ok:
            note = f"✅ Опубликовано в {info} и добавлено в раздел «📅 События»!"
        else:
            note = f"⚠️ Не удалось отправить в канал ({info}). Проверь, что бот добавлен админом в {EVENTS_HUB.get('channel', '@Sevastopol_AI')}."
            await call.message.answer(note)
            return
    elif action == "sched":
        ev["status"] = "scheduled"
        if not ev.get("publish_at"):
            ev["publish_at"] = events_hub.default_publish_at(ev.get("date", ""), ev.get("time", ""))
        save_state()
        note = f"⏰ Поставлено в автопостинг на {ev['publish_at']} МСК + уже видно в боте!"
    elif action == "bot":
        ev["status"] = "bot_only"
        save_state()
        note = "🤖 Добавлено в афишу внутри бота (без отдельного поста в канал)."
    elif action == "del":
        ev["status"] = "rejected"
        save_state()
        note = "🗑 Событие скрыто."
    else:
        return

    updated_preview = events_hub.build_moderation_preview(ev) + f"\n\n<b>{esc(note)}</b>"
    try:
        if call.message.photo:
            await call.message.edit_caption(caption=updated_preview[:1020], reply_markup=None, parse_mode="HTML")
        else:
            await call.message.edit_text(text=updated_preview, reply_markup=None, parse_mode="HTML", disable_web_page_preview=True)
    except Exception:
        await call.message.answer(note)


@dp.message(Command("events_panel", "afisha"))
async def cmd_events_panel(message: types.Message):
    """Центр управления событиями, источниками и очередью автопостинга."""
    if not is_admin(message.from_user.id):
        return
    items = EVENTS_HUB.get("items") or {}
    pending = sum(1 for v in items.values() if v.get("status") == "pending")
    sched = [v for v in items.values() if v.get("status") == "scheduled"]
    active_bot = len(events_hub.get_approved_upcoming_events(EVENTS_HUB, get_places_from_sheet("События")))
    srcs = EVENTS_HUB.get("sources") or []
    en_srcs = sum(1 for s in srcs if s.get("enabled", True))

    # Сначала цифры, потом кнопки. Никаких списков команд текстом.
    fixed_now = events_hub.sweep_past_events(EVENTS_HUB)
    items = EVENTS_HUB.get("items") or {}
    pending = sum(1 for v in items.values() if v.get("status") == "pending")
    sched = [v for v in items.values() if v.get("status") == "scheduled"]
    lines = [
        "📅 <b>События</b>",
        "",
        f"В афише бота · <b>{active_bot}</b>",
        f"Ждут решения · <b>{pending}</b>",
        f"В очереди на пост · <b>{len(sched)}</b>",
        f"Источники · <b>{en_srcs}/{len(srcs)}</b>",
        "",
        f"<i>Обход: {esc(EVENTS_HUB.get('last_scan_at') or 'ещё не запускался')}</i>",
    ]
    rows = [
        [InlineKeyboardButton(text="🔎 Собрать свежие", callback_data="afish_scan")],
        [
            InlineKeyboardButton(text="⏳ Ждут решения", callback_data="afish_pending"),
            InlineKeyboardButton(text="⏰ В канале", callback_data="afish_queue"),
        ],
        [
            InlineKeyboardButton(text="📰 Дайджест выходных", callback_data="afish_digest"),
            InlineKeyboardButton(text="📡 Источники", callback_data="afish_sources"),
        ],
    ]
    await message.answer(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


async def handle_afisha_callback(call: types.CallbackQuery, action: str):
    """Кнопки панели «События» — без набора команд вручную."""
    if not is_admin(call.from_user.id):
        await call.answer("Только для администратора", show_alert=True)
        return

    if action == "scan":
        await call.answer("Обхожу источники…")
        loop = asyncio.get_running_loop()
        added, errors = await loop.run_in_executor(None, events_hub.scan_all_sources, EVENTS_HUB, 10)
        save_state()
        fresh, past = events_hub.split_fresh_and_past(added)
        for ev in past:
            if ev.get("status") == "pending":
                ev["status"] = "expired"
        if past:
            save_state()
        note = f"\n<i>Недоступны: {', '.join(errors[:3])}</i>" if errors else ""
        await send_events_digest(call.message.chat.id, fresh, past, note=note)
        return

    if action == "pending":
        pending = _pending_events(limit=40)
        if not pending:
            await call.answer("Очередь пуста — всё разобрано ✨", show_alert=True)
            return
        await send_events_digest(call.message.chat.id, pending)
        await call.answer()
        return

    if action == "queue":
        sched = sorted(
            [v for v in (EVENTS_HUB.get("items") or {}).values() if v.get("status") == "scheduled"],
            key=lambda x: str(x.get("publish_at") or ""),
        )
        if not sched:
            await call.answer("В очереди на пост пока пусто", show_alert=True)
            return
        lines = ["⏰ <b>Очередь в канал</b>", ""]
        for ev in sched[:15]:
            t = str(ev.get("title") or "")[:44]
            lines.append(f"<b>{esc(str(ev.get('publish_at') or '—'))}</b>\n  · {esc(t)}")
        await call.message.answer("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)
        await call.answer()
        return

    if action == "digest":
        await call.answer("Собираю дайджест…")
        sheet_events = get_places_from_sheet("События")
        upcoming = events_hub.get_approved_upcoming_events(EVENTS_HUB, sheet_events)
        if not upcoming:
            await call.message.answer("На выходных пока пусто — добавь события.")
            return
        tg_html, ig_plain = events_hub.build_weekend_digest(upcoming)
        await call.message.answer(tg_html, parse_mode="HTML", disable_web_page_preview=True)
        await call.message.answer(f"<i>Текст для Инсты:</i>\n<pre>{esc(ig_plain[:2500])}</pre>", parse_mode="HTML")
        return

    if action == "sources":
        srcs = EVENTS_HUB.setdefault("sources", [dict(x) for x in events_hub.DEFAULT_EVENT_SOURCES])
        lines = ["📡 <b>Источники</b>", ""]
        for idx, s in enumerate(srcs, 1):
            flag = "✅" if s.get("enabled", True) else "⏸"
            lines.append(f"{idx}. {flag} {esc(s.get('title', ''))}")
        lines += ["", "<i>Добавить: /add_source @канал</i>", "<i>Удалить: /del_source номер</i>"]
        await call.message.answer("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)
        await call.answer()
        return

    await call.answer()


@dp.message(Command("event_sources"))
async def cmd_list_sources(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    srcs = EVENTS_HUB.setdefault("sources", [dict(x) for x in events_hub.DEFAULT_EVENT_SOURCES])
    lines = ["📡 <b>Источники событий Севастополя:</b>", ""]
    for idx, s in enumerate(srcs, 1):
        flag = "✅" if s.get("enabled", True) else "⏸"
        lines.append(f"{idx}. {flag} <b>{esc(s.get('title', ''))}</b>\n    <code>{esc(s.get('url', ''))}</code>")
    lines += [
        "",
        "Добавить ТГ-канал или сайт: <code>/add_source @channel</code> или <code>/add_source https://...</code>",
        "Удалить по номеру: <code>/del_source 3</code>",
    ]
    await message.answer("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)


@dp.message(Command("add_source"))
async def cmd_add_source(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    if not args:
        await message.answer("Укажи @канал или ссылку: <code>/add_source @sevastopol_channel</code>", parse_mode="HTML")
        return
    norm = events_hub.normalize_source_input(args[0])
    if not norm:
        await message.answer("⚠️ Не удалось распознать ссылку. Пришли @username канала или https:// адрес сайта.")
        return
    srcs = EVENTS_HUB.setdefault("sources", [])
    if any(s.get("url") == norm["url"] for s in srcs):
        await message.answer(f"ℹ️ Источник <code>{esc(norm['url'])}</code> уже есть в списке.", parse_mode="HTML")
        return
    srcs.append(norm)
    save_state()
    await message.answer(
        f"✅ Источник добавлен: <b>{esc(norm['title'])}</b>\n<code>{esc(norm['url'])}</code>\n\nПроверить прямо сейчас: /scan_events",
        parse_mode="HTML",
    )


@dp.message(Command("del_source"))
async def cmd_del_source(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    idx = _arg_int(_cmd_args(message), 0)
    srcs = EVENTS_HUB.get("sources") or []
    if idx is None or idx < 1 or idx > len(srcs):
        await message.answer("Формат: <code>/del_source номер</code> (номера — в /event_sources)", parse_mode="HTML")
        return
    removed = srcs.pop(idx - 1)
    save_state()
    await message.answer(f"🗑 Источник удалён: {esc(removed.get('title', ''))}", parse_mode="HTML")


@dp.message(Command("scan_events"))
async def cmd_scan_events(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    status_msg = await message.answer("🔎 Обхожу площадки и ТГ-каналы Севастополя...")
    loop = asyncio.get_running_loop()
    added, errors = await loop.run_in_executor(None, events_hub.scan_all_sources, EVENTS_HUB, 10)
    save_state()
    err_note = f"\n<i>Пропущены (недоступны): {', '.join(errors[:3])}</i>" if errors else ""
    fresh, past = events_hub.split_fresh_and_past(added)
    for ev in past:
        if ev.get("status") == "pending":
            ev["status"] = "expired"
    if past:
        save_state()

    if not fresh:
        pending_list = _pending_events(limit=5)
        if pending_list:
            await status_msg.delete()
            await send_events_digest(
                message.chat.id,
                pending_list,
                past,
                note=f"\n\n<i>Новых сверх собранных нет — показываю, что ждёт решения.</i>{err_note}",
            )
        else:
            tail = f"\n<i>Прошедших отброшено: {len(past)}</i>" if past else ""
            await status_msg.edit_text(f"✅ Все свежие анонсы уже обработаны!{tail}{err_note}", parse_mode="HTML")
        return

    await status_msg.delete()
    await send_events_digest(message.chat.id, fresh, past, note=err_note)


@dp.message(Command("queue"))
async def cmd_events_queue(message: types.Message):
    """Показывает очередь автопостинга в @Sevastopol_AI и позволяет менять время /set_pub."""
    if not is_admin(message.from_user.id):
        return
    sched = sorted(
        [v for v in (EVENTS_HUB.get("items") or {}).values() if v.get("status") == "scheduled"],
        key=lambda x: x.get("publish_at", ""),
    )
    if not sched:
        await message.answer("📭 Очередь автопостинга пуста. Запусти /scan_events или перешли боту любой анонс!")
        return
    lines = [f"⏰ <b>Очередь автопостинга в {esc(EVENTS_HUB.get('channel', '@Sevastopol_AI'))}:</b>", ""]
    for ev in sched[:15]:
        lines.append(
            f"• <code>{esc(ev['id'])}</code> — выйдет <b>{esc(ev.get('publish_at', ''))} МСК</b>\n"
            f"  🎭 {esc(ev.get('title', ''))} ({esc(ev.get('date', ''))} {esc(ev.get('time', ''))})"
        )
    lines += [
        "",
        "Изменить время выхода поста:",
        "<code>/set_pub ID ГГГГ-ММ-ДД ЧЧ:ММ</code>",
        "Пример: <code>/set_pub a1b2c3d4e5 2026-12-05 18:30</code>",
    ]
    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("set_pub"))
async def cmd_set_pub_time(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    args = _cmd_args(message)
    if len(args) < 3:
        await message.answer("Формат: <code>/set_pub ID ГГГГ-ММ-ДД ЧЧ:ММ</code>", parse_mode="HTML")
        return
    ev_id, d_part, t_part = args[0], args[1], args[2]
    ev = (EVENTS_HUB.get("items") or {}).get(ev_id)
    if not ev:
        await message.answer("⚠️ Событие с таким ID не найдено.")
        return
    try:
        dt = datetime.strptime(f"{d_part} {t_part}", "%Y-%m-%d %H:%M")
    except ValueError:
        await message.answer("⚠️ Неверный формат даты. Пример: <code>2026-12-05 19:00</code>", parse_mode="HTML")
        return
    ev["publish_at"] = dt.strftime("%Y-%m-%d %H:%M")
    ev["status"] = "scheduled"
    save_state()
    await message.answer(f"✅ Время выхода для «{esc(ev.get('title', ''))}» установлено на <b>{ev['publish_at']} МСК</b>.", parse_mode="HTML")


@dp.message(Command("digest"))
async def cmd_events_digest(message: types.Message):
    """Генерирует готовую подборку ближайших событий: 1) пост для ТГ (с кнопкой публикации) и 2) текст для Instagram."""
    if not is_admin(message.from_user.id):
        return
    upcoming = events_hub.get_approved_upcoming_events(EVENTS_HUB, get_places_from_sheet("События"))
    if not upcoming:
        await message.answer("Пока нет одобренных предстоящих событий. Нажми /scan_events и отметь нужные галочкой!")
        return
    me = await bot.get_me()
    tg_html, ig_plain = events_hub.build_weekend_digest(upcoming, bot_username=me.username or "SevastopolAiBot")
    await message.answer("📢 <b>Готовый дайджест для Telegram-канала @Sevastopol_AI:</b>\n\n" + tg_html, parse_mode="HTML", disable_web_page_preview=True)
    await message.answer("📸 <b>Готовый текст для Instagram (Reels / Карусель):</b>\n\n" + esc(ig_plain), parse_mode="HTML")


@dp.message(Command("post_digest"))
async def cmd_post_digest_now(message: types.Message):
    """Сразу отправляет дайджест ближайших событий в @Sevastopol_AI."""
    if not is_admin(message.from_user.id):
        return
    upcoming = events_hub.get_approved_upcoming_events(EVENTS_HUB, get_places_from_sheet("События"))
    if not upcoming:
        await message.answer("Сначала одобри хотя бы пару событий через /scan_events.")
        return
    target_channel = EVENTS_HUB.get("channel") or CHANNEL_ID or "@Sevastopol_AI"
    me = await bot.get_me()
    bot_uname = me.username or "SevastopolAiBot"
    tg_html, _ = events_hub.build_weekend_digest(upcoming, bot_username=bot_uname)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🧭 Вся афиша и места рядом — в боте", url=f"https://t.me/{bot_uname}?start=src_digest")]]
    )
    try:
        await bot.send_message(chat_id=target_channel, text=tg_html, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        await message.answer(f"✅ Подборка опубликована в {target_channel}!")
    except Exception as e:
        await message.answer(f"⚠️ Не удалось отправить в {target_channel}: {e}")


async def events_autopilot_loop():
    """Фоновый пилот: раз в минуту проверяет расписание постов в @Sevastopol_AI и раз в 4 часа тихо собирает новые афиши."""
    await asyncio.sleep(25)
    last_auto_scan = 0.0
    while True:
        try:
            # 1) Выпускаем запланированные анонсы по дате и времени МСК
            due = events_hub.due_scheduled_events(EVENTS_HUB)
            for ev in due:
                ok, info = await publish_event_to_channel(ev)
                if ok and all_admin_ids():
                    for _uid in all_admin_ids():
                        await _safe_send(_uid, f"🚀 Автопост вышел в {info}: <b>{esc(ev.get('title', ''))}</b>", parse_mode="HTML")
                elif not ok:
                    logger.warning("Автопост %s отложен (%s)", ev.get("id"), info)
                    # Сдвигаем попытку на 30 минут, чтобы не спамить каждую минуту при ошибке прав
                    ev["publish_at"] = (events_hub.now_msk() + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M")
                    save_state()

            # 2) Раз в 4 часа собираем свежие события и шлём новые карточки админу в личку
            now_ts = asyncio.get_running_loop().time()
            if now_ts - last_auto_scan >= 4 * 3600:
                last_auto_scan = now_ts
                loop = asyncio.get_running_loop()
                added, _ = await loop.run_in_executor(None, events_hub.scan_all_sources, EVENTS_HUB, 6)
                if added:
                    save_state()
                    fresh, past = events_hub.split_fresh_and_past(added)
                    for _uid in all_admin_ids():
                        try:
                            await send_events_digest(_uid, fresh, past)
                        except Exception as e:
                            logger.warning("Не удалось отправить сводку событий админу %s: %s", _uid, e)
        except Exception as e:
            logger.error("Ошибка в events_autopilot_loop: %s", e)
        await asyncio.sleep(60)


@dp.message()
async def fallback_message(message: types.Message, state: FSMContext):
    text = (message.text or message.caption or "").strip()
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


async def main():
    load_state()
    warn_insecure_files()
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

    global cache_task, maintenance_task, autopilot_task
    cache_task = asyncio.create_task(update_sheets_cache())
    maintenance_task = asyncio.create_task(daily_maintenance())
    autopilot_task = asyncio.create_task(events_autopilot_loop())
    # Чистое меню команд: юзер видит 5 пунктов, а не простыню из 40
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="🏠 Главное меню"),
            BotCommand(command="guide", description="ℹ️ Как пользоваться"),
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
