# -*- coding: utf-8 -*-
"""Тестовый бот City Routes 2.0.

Отдельный токен, отдельная база — основной бот и таблица не затрагиваются.
Управление: /start, /routes, /progress, /mod, /qr

Запуск:  TG_TOKEN_TEST=... ADMIN_IDS=... python app/bot_test.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command, CommandStart, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (BufferedInputFile, InlineKeyboardButton,
                           InlineKeyboardMarkup, KeyboardButton,
                           ReplyKeyboardMarkup, ReplyKeyboardRemove)

import routes20
import sheets_sync
from storage import JsonStore

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("routes-test")

TG_TOKEN = os.environ.get("TG_TOKEN_TEST", "")
ADMIN_IDS = {int(x) for x in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if x.strip()}
BOT_USERNAME = os.environ.get("BOT_USERNAME_TEST", "SevastopolAiBot")
# Тот же абсолютный путь, что в storage: база лежит в папке проекта
_DEFAULT_DB = str(Path(__file__).resolve().parents[1] / "test_db.json")
DB_PATH = os.environ.get("TEST_DB") or _DEFAULT_DB

bot: Bot | None = None
dp = Dispatcher(storage=MemoryStorage())
store = JsonStore(DB_PATH)
core = routes20.RoutesCore(store)


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


# ────────────────────── клавиатуры ──────────────────────

def kb_routes() -> InlineKeyboardMarkup:
    rows = []
    for r in core.published_routes():
        n = len(core.points(r["route_id"]))
        rows.append([InlineKeyboardButton(
            text=f"{r.get('title', r['route_id'])} · {n} точек",
            callback_data=f"rt:{r['route_id']}")])
    if is_admin_all_empty():
        rows.append([InlineKeyboardButton(text="📥 Загрузить демо-данные", callback_data="seed")])
    rows.append([InlineKeyboardButton(text="🏠 Меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def is_admin_all_empty() -> bool:
    return not core.published_routes()


def kb_route(route_id: str) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="▶️ Начать маршрут", callback_data=f"start:{route_id}")]]
    for p in core.points(route_id):
        rows.append([InlineKeyboardButton(
            text=f"{p.get('order', '')}. {p.get('title', '')}",
            callback_data=f"pt:{route_id}:{p['point_id']}")])
    rows.append([InlineKeyboardButton(text="📊 Мой прогресс", callback_data=f"pr:{route_id}")])
    rows.append([InlineKeyboardButton(text="◀️ К маршрутам", callback_data="routes"),
                 InlineKeyboardButton(text="🏠 Меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_point(route_id: str, point_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📍 Отметиться здесь",
                              callback_data=f"ci:{route_id}:{point_id}")],
        [InlineKeyboardButton(text="📷 Добавить фото",
                              callback_data=f"cf:{route_id}:{point_id}")],
        [InlineKeyboardButton(text="📝 Добавить заметку",
                              callback_data=f"cn:{route_id}:{point_id}")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data=f"rt:{route_id}"),
         InlineKeyboardButton(text="🏠 Меню", callback_data="menu")],
    ])


def kb_main() -> InlineKeyboardMarkup:
    """Главное меню. Есть всегда — чтобы выйти можно было откуда угодно."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗺 Маршруты", callback_data="routes")],
        [InlineKeyboardButton(text="📊 Мой прогресс", callback_data="myprogress"),
         InlineKeyboardButton(text="⚡ Мои XP", callback_data="myxp")],
    ])


def kb_main_after(user_id: int) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="🗺 Маршруты", callback_data="routes")],
            [InlineKeyboardButton(text="📊 Мой прогресс", callback_data="myprogress"),
             InlineKeyboardButton(text="⚡ Мои XP", callback_data="myxp")]]
    if is_admin(user_id):
        rows.append([InlineKeyboardButton(text="🛠 Модерация", callback_data="mod")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_progress(route_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ К маршруту", callback_data=f"rt:{route_id}"),
         InlineKeyboardButton(text="🏠 Меню", callback_data="menu")]])


async def notify_admins_contribution(cid: str) -> None:
    """Шлёт материал на модерацию ВСЕМ админам сразу — ждать /mod не нужно."""
    item = store.contribution(cid)
    if not item:
        return
    point = core.point(item["route_id"], item.get("point_id") or "") or {}
    route = core.route(item["route_id"]) or {}
    text = (f"📥 <b>Новый материал на проверку</b>\n\n"
            f"Тип: <b>{item['type']}</b>\n"
            f"Маршрут: {route.get('title', item['route_id'])}\n"
            f"Точка: {point.get('title', '—')}\n"
            f"От: @{item['username'] or item['user_id']}\n\n"
            f"{item.get('text') or '<i>без текста</i>'}\n\n"
            f"⚡ За одобрение автору: +{routes20.xp_for_contribution(item['type'])} XP")
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"ca:{cid}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"cr:{cid}"),
    ]])
    for admin_id in ADMIN_IDS:
        try:
            if item.get("file_id"):
                await bot.send_photo(admin_id, item["file_id"], caption=text,
                                     reply_markup=kb, parse_mode="HTML")
            else:
                await bot.send_message(admin_id, text, reply_markup=kb,
                                       parse_mode="HTML")
        except Exception as e:
            logger.warning("Не смог отправить модерацию админу %s: %s", admin_id, e)


# ────────────────────── состояния ──────────────────────

class Flow(StatesGroup):
    waiting_geo = State()
    contribution_text = State()
    contribution_photo = State()


# ────────────────────── экраны ──────────────────────

def main_menu_text(user_id: int) -> str:
    xp = store.user_xp(user_id)
    today = store.xp_today(user_id)
    return (f"🗺 <b>Маршруты Севастополя</b>\n\n"
            f"⚡ Твой XP: <b>{xp}</b> (сегодня +{today} из {routes20.DAILY_XP_CAP})\n\n"
            "Выбери, что делать:")


def xp_breakdown_text(user_id: int) -> str:
    """Откуда взялись XP — по событиям, а не одно число."""
    log = [e for e in store.xp_log() if int(e.get("user_id") or 0) == int(user_id)]
    if not log:
        return "⚡ XP пока нет. Начни маршрут и отметься на точке."
    titles = {
        "ROUTE_START": "старт маршрута",
        "ROUTE_CHECKIN_SUCCESS": "отметка на точке",
        "ROUTE_COMPLETED": "маршрут пройден",
        "ROUTE_CONTRIBUTION_APPROVED": "одобренный материал",
    }
    by_type: dict[str, list[int]] = {}
    for e in log:
        key = titles.get(e.get("event"), e.get("event") or "—")
        by_type.setdefault(key, []).append(int(e.get("xp") or 0))
    lines = [f"⚡ <b>Твои XP: {store.user_xp(user_id)}</b>",
             f"Сегодня: +{store.xp_today(user_id)} из {routes20.DAILY_XP_CAP}", ""]
    for name, amounts in sorted(by_type.items(), key=lambda kv: -sum(kv[1])):
        lines.append(f"• {name}: <b>{sum(amounts)}</b> XP ({len(amounts)} раз)")
    return "\n".join(lines)


def route_text(route_id: str) -> str:
    r = core.route(route_id) or {}
    pts = core.points(route_id)
    lines = [f"🗺 <b>{r.get('title', route_id)}</b>", ""]
    if r.get("description"):
        lines += [r["description"], ""]
    lines.append(f"Точек: {len(pts)} · XP за точку: {routes20.XP_POINT}")
    return "\n".join(lines)


def point_text(route_id: str, point_id: str, user_id: int) -> str:
    p = core.point(route_id, point_id) or {}
    visited = point_id in store.visited_point_ids(user_id, route_id)
    lines = [f"📍 <b>{p.get('title', point_id)}</b>", ""]
    if p.get("description"):
        lines += [p["description"], ""]
    lines.append(f"Радиус отметки: {int(p.get('radius_m', 100))} м")
    lines.append("✅ Уже отмечено" if visited else f"⚡ За отметку: +{routes20.XP_POINT} XP")
    approved = core.public_contributions(route_id, point_id)
    if approved:
        lines += ["", f"📸 Фото от людей: {len(approved)}"]
    return "\n".join(lines)


def progress_text(route_id: str, user_id: int) -> str:
    pr = core.progress(user_id, route_id)
    bar_len = 10
    filled = int(pr["progress_percent"] / 100 * bar_len)
    bar = "▓" * filled + "░" * (bar_len - filled)
    return (f"📊 <b>Прогресс</b> · {core.route(route_id).get('title', route_id)}\n\n"
            f"{bar} {pr['progress_percent']}%\n"
            f"Точек: {pr['points_visited']} из {pr['points_total']}\n"
            f"Статус: {pr['status']}\n"
            f"⚡ Всего XP: {store.user_xp(user_id)}")


# ────────────────────── хендлеры ──────────────────────

@dp.message(CommandStart(deep_link=True))
async def start_qr(message: types.Message, command: CommandObject):
    token = routes20.parse_qr_payload(command.args or "")
    if not token:
        await start(message)
        return
    res = core.checkin_qr(message.from_user.id, message.from_user.username or "", token)
    if not res["ok"]:
        reasons = {"unknown_token": "QR не найден",
                   "disabled_token": "QR отключён"}
        await message.answer(f"❌ {reasons.get(res['reason'], 'не получилось')}")
        return
    pt = core.point(res["route_id"], res["point_id"]) or {}
    text = f"✅ Отметка по QR: <b>{pt.get('title', '')}</b>"
    if res["already"]:
        text += "\n<i>Ты уже отмечался здесь — XP не начисляется повторно.</i>"
    elif res["xp"]:
        text += f"\n⚡ +{res['xp']} XP"
    await message.answer(text, parse_mode="HTML")


@dp.message(CommandStart())
async def start(message: types.Message):
    await message.answer(main_menu_text(message.from_user.id),
                         reply_markup=kb_main_after(message.from_user.id),
                         parse_mode="HTML")
    if is_admin(message.from_user.id):
        await message.answer(
            "<i>Тебе как админу: /sync — залить маршруты из таблицы, "
            "/mod — очередь модерации.</i>", parse_mode="HTML")


@dp.message(Command("routes"))
async def cmd_routes(message: types.Message):
    if not core.published_routes():
        await message.answer("Маршрутов пока нет. Загрузи демо:", reply_markup=kb_routes())
        return
    await message.answer("Выбери маршрут:", reply_markup=kb_routes())


@dp.message(Command("progress"))
async def cmd_progress(message: types.Message):
    rows = [pr for pr in store.progress_rows() if pr["user_id"] == message.from_user.id]
    if not rows:
        await message.answer("Пока нет прогресса. Открой /routes и начни маршрут.")
        return
    parts = [progress_text(pr["route_id"], message.from_user.id) for pr in rows]
    await message.answer("\n\n".join(parts), parse_mode="HTML")


@dp.message(Command("sync"))
async def cmd_sync(message: types.Message):
    """Залить маршруты и точки из таблицы. Только чтение — таблица не меняется."""
    if not is_admin(message.from_user.id):
        return
    table = os.environ.get("TABLE_FILE", "")
    if not table:
        await message.answer(
            "📄 <b>Не указан файл таблицы</b>\n\n"
            "В ячейке настроек добавь строку:\n"
            "<code>TABLE_FILE=/content/SevastopolAIbot/testroutes09.12/Маршруты.xlsx</code>\n\n"
            "Или положи таблицу рядом и укажи имя файла.",
            parse_mode="HTML")
        return
    path = Path(table)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    if not path.exists():
        await message.answer(f"❌ Файл не найден: <code>{path}</code>", parse_mode="HTML")
        return
    res = sheets_sync.sync_to_store(store, path)
    lines = [f"✅ <b>Загружено из таблицы</b>",
             f"Маршрутов: {res['routes']}",
             f"Точек: {res['points']}"]
    if res["routes_without_points"]:
        lines += ["", "⚠️ Маршруты без точек: " + ", ".join(res["routes_without_points"][:10])]
    if res["points_without_coords"]:
        lines += ["⚠️ Точки без координат: " + ", ".join(res["points_without_coords"][:10])]
        lines += ["<i>Такие точки не пройдут check-in — заполни Широту и Долготу.</i>"]
    await message.answer("\n".join(lines), parse_mode="HTML",
                         reply_markup=kb_main_after(message.from_user.id))


@dp.message(Command("mod"))
async def cmd_mod(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    pending = core.pending_contributions()
    if not pending:
        await message.answer("✅ Очередь пуста.")
        return
    for c in pending[:10]:
        text = (f"📥 <b>{c['type']}</b> от @{c['username'] or c['user_id']}\n"
                f"{c['route_id']} · {c.get('point_id') or '—'}\n\n"
                f"{c.get('text') or '<i>без текста</i>'}")
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Принять", callback_data=f"ca:{c['contribution_id']}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"cr:{c['contribution_id']}"),
        ]])
        if c.get("file_id"):
            try:
                await message.answer_photo(c["file_id"], caption=text,
                                           reply_markup=kb, parse_mode="HTML")
                continue
            except Exception:
                pass
        await message.answer(text, reply_markup=kb, parse_mode="HTML")


# ────────────────────── колбэки ──────────────────────

@dp.callback_query()
async def on_cb(call: types.CallbackQuery, state: FSMContext):
    data = call.data or ""
    uid = call.from_user.id

    try:
        if data == "seed":
            if not is_admin(uid):
                await call.answer("Только админ", show_alert=True)
                return
            seed_demo(store)
            await call.message.answer("✅ Демо-данные загружены. /routes")
            await call.answer()
            return

        if data == "menu":
            await call.message.answer(main_menu_text(uid), reply_markup=kb_main_after(uid),
                                      parse_mode="HTML")
            await call.answer()
            return

        if data == "myprogress":
            await cmd_progress(call.message)
            await call.answer()
            return

        if data == "myxp":
            await call.message.answer(xp_breakdown_text(uid), parse_mode="HTML",
                                      reply_markup=kb_main_after(uid))
            await call.answer()
            return

        if data == "mod":
            await cmd_mod(call.message)
            await call.answer()
            return

        if data == "routes":
            await call.message.answer("Выбери маршрут:", reply_markup=kb_routes())
            await call.answer()
            return

        if data.startswith("rt:"):
            rid = data.split(":", 1)[1]
            await call.message.answer(route_text(rid), reply_markup=kb_route(rid),
                                      parse_mode="HTML")
            await call.answer()
            return

        if data.startswith("pt:"):
            _, rid, pid = data.split(":", 2)
            await call.message.answer(point_text(rid, pid, uid),
                                      reply_markup=kb_point(rid, pid), parse_mode="HTML")
            await call.answer()
            return

        if data.startswith("pr:"):
            rid = data.split(":", 1)[1]
            await call.message.answer(progress_text(rid, uid),
                                      reply_markup=kb_progress(rid), parse_mode="HTML")
            await call.answer()
            return

        if data.startswith("start:"):
            rid = data.split(":", 1)[1]
            core.start_route(uid, rid)
            await call.message.answer(progress_text(rid, uid), parse_mode="HTML")
            await call.answer("Маршрут начат")
            return

        if data.startswith("ci:"):
            _, rid, pid = data.split(":", 2)
            await state.update_data(rid=rid, pid=pid)
            await state.set_state(Flow.waiting_geo)
            kb = ReplyKeyboardMarkup(
                keyboard=[[KeyboardButton(text="📍 Отправить геопозицию", request_location=True)]],
                resize_keyboard=True, one_time_keyboard=True)
            await call.message.answer(
                "Нажми кнопку ниже — пришлю координаты и проверю, что ты рядом "
                f"с точкой (радиус {int(core.point(rid, pid).get('radius_m', 100))} м).",
                reply_markup=kb)
            await call.answer()
            return

        if data.startswith("cf:"):
            _, rid, pid = data.split(":", 2)
            await state.update_data(rid=rid, pid=pid, kind="photo")
            await state.set_state(Flow.contribution_photo)
            await call.message.answer("📷 Пришли фото — оно уйдёт на проверку админу.")
            await call.answer()
            return

        if data.startswith("cn:"):
            _, rid, pid = data.split(":", 2)
            await state.update_data(rid=rid, pid=pid, kind="note")
            await state.set_state(Flow.contribution_text)
            await call.message.answer("📝 Напиши заметку — уйдёт на проверку.")
            await call.answer()
            return

        if data.startswith("ca:") or data.startswith("cr:"):
            if not is_admin(uid):
                await call.answer("Только админ", show_alert=True)
                return
            approve = data.startswith("ca:")
            cid = data.split(":", 1)[1]
            author_id = (store.contribution(cid) or {}).get("user_id")
            if approve:
                res = core.approve_contribution(cid, uid)
            else:
                core.reject_contribution(cid, uid)
                res = {"ok": True, "xp": 0}
            await call.message.edit_reply_markup(reply_markup=None)

            if not res.get("ok"):
                await call.message.answer("⚠️ Материал уже обработан или не найден.")
                await call.answer()
                return

            note = ("✅ Принято" if approve else "❌ Отклонено")
            if approve:
                note += f" · автору +{res.get('xp', 0)} XP"
            await call.message.answer(note)

            # Сообщаем автору, что решили — иначе он не понимает, что случилось
            if author_id:
                try:
                    if approve:
                        await bot.send_message(
                            author_id,
                            f"✅ Твой материал одобрен!\n⚡ +{res.get('xp', 0)} XP\n"
                            f"Всего XP: {store.user_xp(author_id)}")
                    else:
                        await bot.send_message(
                            author_id,
                            "❌ Твой материал не приняли.\n"
                            "Ничего страшного — попробуй добавить что-то другое.")
                except Exception as e:
                    logger.warning("Не смог уведомить автора %s: %s", author_id, e)
            await call.answer()
            return

        await call.answer()
    except Exception as e:
        logger.exception("Ошибка в колбэке %s", data)
        try:
            await call.answer("Упс, попробуй ещё раз", show_alert=True)
        except Exception:
            pass


@dp.message(F.location)
async def on_location(message: types.Message, state: FSMContext):
    st = await state.get_data()
    rid, pid = st.get("rid"), st.get("pid")
    if not rid or not pid:
        await state.clear()
        await message.answer("Геопозиция получена, но маршрут не выбран. /routes",
                             reply_markup=ReplyKeyboardRemove())
        return
    lat, lon = message.location.latitude, message.location.longitude
    acc = message.location.horizontal_accuracy
    res = core.checkin_gps(message.from_user.id, message.from_user.username or "",
                           rid, pid, lat, lon, acc)
    await state.clear()
    if not res["ok"]:
        hints = {
            "out_of_radius": (f"❌ Ты в {res.get('distance_m')} м от точки, "
                              f"а нужно быть в радиусе {res.get('radius_m')} м."),
            "route_not_found": "❌ Маршрут не найден или не опубликован.",
            "point_not_found": "❌ Точки нет в этом маршруте.",
        }
        await message.answer(hints.get(res["reason"], f"❌ Отказ: {res['reason']}"),
                             reply_markup=ReplyKeyboardRemove())
        return
    pt = core.point(rid, pid) or {}
    text = f"✅ Отмечено: <b>{pt.get('title', '')}</b>\nРасстояние: {res['distance_m']} м"
    if res["already"]:
        text += "\n<i>Ты уже отмечался здесь — XP не начисляется повторно.</i>"
    elif res["xp"]:
        text += f"\n⚡ +{res['xp']} XP"
    pr = res["progress"]
    text += f"\n\n📊 Прогресс: {pr['points_visited']}/{pr['points_total']} ({pr['progress_percent']}%)"
    await message.answer(text, reply_markup=ReplyKeyboardRemove(), parse_mode="HTML")


@dp.message(Flow.contribution_photo, F.photo)
async def on_photo(message: types.Message, state: FSMContext):
    st = await state.get_data()
    file_id = message.photo[-1].file_id
    res = core.submit_contribution(message.from_user.id, message.from_user.username or "",
                                   st["rid"], st.get("pid"), "photo",
                                   message.caption or "", file_id)
    await state.clear()
    await message.answer(
        "✅ Фото ушло на проверку.\n"
        f"После одобрения автору +{routes20.xp_for_contribution('photo')} XP, "
        "и кадр появится в карточке точки.",
        reply_markup=kb_main_after(message.from_user.id))
    if res.get("ok"):
        await notify_admins_contribution(res["contribution_id"])


@dp.message(Flow.contribution_text)
async def on_note(message: types.Message, state: FSMContext):
    st = await state.get_data()
    res = core.submit_contribution(message.from_user.id, message.from_user.username or "",
                                   st["rid"], st.get("pid"), "note", message.text or "", "")
    await state.clear()
    await message.answer(
        "✅ Заметка ушла на проверку.\n"
        f"После одобрения автору +{routes20.xp_for_contribution('note')} XP.",
        reply_markup=kb_main_after(message.from_user.id))
    if res.get("ok"):
        await notify_admins_contribution(res["contribution_id"])


# ────────────────────── демо-данные ──────────────────────

def seed_demo(store: JsonStore) -> None:
    demo = [
        ("R0001", "Нижнее озеро → Козырёк", 2),
        ("R0002", "Большая Севастопольская тропа", 5),
        ("R0003", "Фиолент: 15 точек", 15),
    ]
    for rid, title, n in demo:
        store.upsert_route({"route_id": rid, "title": title, "status": "published",
                            "order": int(rid[-1]),
                            "description": "Демо-маршрут для проверки."})
        for i in range(1, n + 1):
            store.upsert_point(rid, {
                "point_id": f"{rid}_P{i:02d}", "order": i,
                "title": f"Точка {i}", "description": f"Демо-точка {i}",
                "lat": 44.6000 + i * 0.001, "lon": 33.5200 + i * 0.001,
                "radius_m": 100, "mandatory": True})
    # один QR для проверки
    tok = routes20.make_qr_token()
    store.add_qr(tok, "R0001", "R0001_P01")
    logger.info("Демо загружено. QR deep link: %s",
                routes20.qr_deep_link(BOT_USERNAME, tok))


# ────────────────────── запуск ──────────────────────

async def main():
    global bot
    if not TG_TOKEN:
        print("Нет TG_TOKEN_TEST. Пример:\n"
              "  export TG_TOKEN_TEST=123:ABC\n  export ADMIN_IDS=6106999216\n"
              "  python app/bot_test.py", flush=True)
        raise SystemExit(2)
    if not re.fullmatch(r"\d{8,12}:[A-Za-z0-9_-]{35}", TG_TOKEN):
        print("❌ TG_TOKEN_TEST не похож на настоящий токен.\n"
              "   Ожидается вид 1234567890:AAH... (10 цифр, двоеточие, 35 символов).\n"
              "   Похоже, в ячейке остался текст-заглушка.", flush=True)
        raise SystemExit(2)
    bot = Bot(token=TG_TOKEN)
    me = await bot.get_me()
    logger.info("Запущен тестовый бот @%s (id %s)", me.username, me.id)

    # Защита от путаницы с основным ботом: сверяем имя, если оно задано.
    # Основной бот — SevastopolAIBot. Тестовый должен называться иначе.
    expected = os.environ.get("BOT_USERNAME_TEST", "").strip().lstrip("@")
    if expected and expected.lower() != "your_test_bot" and me.username.lower() != expected.lower():
        print(f"❌ Токен принадлежит @{me.username}, а ожидался @{expected}.\n"
              f"   Похоже, вставлен токен другого бота. Остановился, чтобы не мешать основному.",
              flush=True)
        await bot.session.close()
        raise SystemExit(3)
    if me.username.lower() == "sevastopolaibot":
        print("⚠️  ВНИМАНИЕ: это токен ОСНОВНОГО бота! Остановился.\n"
              "   Возьми токен тестового бота у @BotFather.", flush=True)
        await bot.session.close()
        raise SystemExit(4)
    if not ADMIN_IDS:
        logger.warning("ADMIN_IDS не задан — модерация и /mod отключены")
    await bot.delete_webhook(drop_pending_updates=True)
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        store.save()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Остановлен.")
