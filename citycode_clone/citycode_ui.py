# -*- coding: utf-8 -*-
"""CITY CODE 2.0 — экраны Telegram.

Здесь только тексты и клавиатуры. Никакой бизнес-логики: все расчёты в
citycode_core.py. Если понадобится поправить процент или округление — идём
туда, а не сюда.

Правило доступа: пользователь видит только свою роль. Кнопки скрываются для
удобства, но проверка прав всё равно делается в обработчике — скрытая кнопка
не защита.
"""

from __future__ import annotations

import html

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

import citycode_core as cc


def esc(text) -> str:
    return html.escape(str(text or ""), quote=False)


def section_is_on(settings: dict, key: str) -> bool:
    """Фича-флаг. По умолчанию выключено — включает владелец."""
    return bool((settings.get("citycode") or {}).get(key))


# ────────────────────── клавиатуры ──────────────────────

def menu_kb(*, is_blogger: bool = False, is_partner: bool = False,
            is_admin: bool = False, app_url: str = ""):
    """Меню CITY CODE.

    app_url — адрес Mini App. Если он не задан, кнопки просто нет:
    бот ведёт себя ровно как раньше, без пустых «открыть приложение».
    """
    rows = []
    if app_url:
        rows.append([InlineKeyboardButton(
            text="🪪 Открыть паспорт", web_app=WebAppInfo(url=app_url))])
    rows += [
        [InlineKeyboardButton(text="🪪 Мой паспорт", callback_data="ccx:passport")],
        [InlineKeyboardButton(text="🎁 Мои вознаграждения", callback_data="ccx:rewards")],
        [InlineKeyboardButton(text="🏪 Партнёры CITY CODE", callback_data="ccx:partners")],
    ]
    if is_blogger:
        rows.append([InlineKeyboardButton(text="📣 Кабинет блогера", callback_data="ccx:blogger")])
    if is_partner:
        rows.append([InlineKeyboardButton(text="🏬 Кабинет партнёра", callback_data="ccx:partner")])
    if is_admin:
        rows.append([InlineKeyboardButton(text="⚙️ Админка CITY CODE", callback_data="ccx:admin")])
    rows.append([InlineKeyboardButton(text="⬅️ В главное меню", callback_data="main_menu"),
                 ] if not app_url else
                [InlineKeyboardButton(text="🔗 Копировать адрес", url=app_url),
                 InlineKeyboardButton(text="⬅️ В главное меню", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_kb(target: str = "ccx:menu", extra: list | None = None):
    rows = list(extra or [])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data=target)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def partners_kb(partners: list[dict]):
    rows = []
    for p in partners[:12]:
        rows.append([InlineKeyboardButton(
            text=f"{p['title']} · {p['budget_percent']:g}%",
            callback_data=f"ccx:p:{p['partner_id']}",
        )])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="ccx:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏪 Партнёры", callback_data="ccx:adm_partners")],
        [InlineKeyboardButton(text="📣 Блогеры", callback_data="ccx:adm_bloggers")],
        [InlineKeyboardButton(text="🧾 Покупки", callback_data="ccx:adm_txns")],
        [InlineKeyboardButton(text="💰 Финансы", callback_data="ccx:adm_finance")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="ccx:menu")],
    ])


def txns_kb(txns: list[dict]):
    """Кнопки подтверждения — только для pending. Дважды нажать не выйдет:
    обработчик проверяет статус и вернёт 'уже подтверждено'."""
    rows = []
    for t in txns[:8]:
        if t["status"] == "pending":
            rows.append([
                InlineKeyboardButton(
                    text=f"✅ {cc.fmt_money(t['amount'])}",
                    callback_data=f"ccx:conf:{t['txn_id']}",
                ),
                InlineKeyboardButton(text="✖️", callback_data=f"ccx:rej:{t['txn_id']}"),
            ])
        elif t["status"] == "confirmed":
            rows.append([
                InlineKeyboardButton(
                    text=f"↩️ отменить {cc.fmt_money(t['amount'])}",
                    callback_data=f"ccx:rev:{t['txn_id']}",
                ),
            ])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="ccx:admin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def bloggers_admin_kb(bloggers: list[dict]):
    rows = []
    for b in bloggers[:10]:
        rows.append([InlineKeyboardButton(
            text=f"{b['name']} · {b['code']}",
            callback_data=f"ccx:bl:{b['blogger_id']}",
        )])
    rows.append([InlineKeyboardButton(text="➕ Новый блогер", callback_data="ccx:bl_new")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="ccx:admin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def partners_admin_kb(partners: list[dict]):
    rows = []
    for p in partners[:10]:
        rows.append([InlineKeyboardButton(
            text=f"{p['title']} · {p['status']}",
            callback_data=f"ccx:padm:{p['partner_id']}",
        )])
    rows.append([InlineKeyboardButton(text="➕ Новый партнёр", callback_data="ccx:p_new")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="ccx:admin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def partner_edit_kb(partner: dict):
    rows = []
    if partner["status"] == "active":
        rows.append([InlineKeyboardButton(text="⏸ Приостановить", callback_data=f"ccx:ppause:{partner['partner_id']}")])
    else:
        rows.append([InlineKeyboardButton(text="▶️ Активировать", callback_data=f"ccx:pact:{partner['partner_id']}")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="ccx:adm_partners")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ────────────────────── тексты ──────────────────────

def menu_text(citycode: dict, user_id, passport: dict | None, is_admin: bool) -> str:
    stats = cc.system_stats(citycode)
    lines = [
        "🏙 <b>CITY CODE</b>",
        "",
        "Клубный слой поверх городского бота: паспорт, партнёры и вознаграждения.",
        "",
        f"🏪 Партнёров: <b>{stats['partners']}</b> · активных <b>{stats['partners_active']}</b>",
        f"🧾 Подтверждённых покупок: <b>{stats['confirmed']}</b>",
    ]
    if passport:
        lines.append(f"⚡ XP за город: <b>{passport.get('xp', 0)}</b>")
    attribution = cc.attribution_of(citycode, user_id)
    if attribution:
        blogger = citycode["bloggers"].get(attribution["blogger_id"])
        if blogger:
            lines.append(f"📣 Приглашён: <b>{esc(blogger['name'])}</b>")
    lines.append("")
    lines.append("<i>Баллы и начисления — внутренний учёт. Реальных денег бот не списывает.</i>")
    return "\n".join(lines)


def passport_text(passport: dict | None, citycode: dict, user_id) -> str:
    if not passport:
        return "Паспорт ещё не создан. Нажми /start — и он появится."
    lines = [
        "🪪 <b>Мой паспорт CITY CODE</b>",
        "",
        f"Номер: <code>{esc(passport.get('passport_id'))}</code>",
        f"Имя: <b>{esc(passport.get('name'))}</b>",
        f"Статус: <b>{esc(passport.get('status'))}</b>",
        f"⚡ XP: <b>{passport.get('xp', 0)}</b>",
    ]
    attr = cc.attribution_of(citycode, user_id)
    if attr:
        blogger = citycode["bloggers"].get(attr["blogger_id"])
        lines += ["", f"📣 Источник: <b>{esc(blogger['name']) if blogger else '—'}</b>",
                  f"<i>Закреплён {attr['attached_at'][:10]}, изменить нельзя</i>"]
    else:
        lines += ["", "<i>Источник привлечения не закреплён.</i>"]
    return "\n".join(lines)


def rewards_text(citycode: dict, passport: dict | None) -> str:
    if not passport:
        return "Сначала нужен паспорт — нажми /start."
    balance = cc.customer_balance(citycode, passport.get("passport_id"))
    lines = [
        "🎁 <b>Мои вознаграждения</b>",
        "",
        f"Баллов: <b>{balance['points']}</b>",
        "",
        "<i>Баллы — не деньги. Их дают партнёры за покупки, тратятся у того же "
        "партнёра по его правилам.</i>",
    ]
    if balance["by_partner"]:
        lines.append("")
        lines.append("<b>По партнёрам:</b>")
        for pid, points in balance["by_partner"].items():
            partner = citycode["partners"].get(pid)
            name = partner["title"] if partner else pid
            lines.append(f"• {esc(name)} — <b>{points}</b>")
    return "\n".join(lines)


def partners_text(citycode: dict) -> str:
    active = [p for p in citycode["partners"].values() if cc.partner_active(p)]
    if not active:
        return "🏪 <b>Партнёры CITY CODE</b>\n\nПока никого нет. Как только подключатся — появятся здесь."
    lines = ["🏪 <b>Партнёры CITY CODE</b>", ""]
    for p in active:
        lines.append(f"<b>{esc(p['title'])}</b> · {esc(p['category']) or '—'}")
        lines.append(f"  бюджет <b>{p['budget_percent']:g}%</b> · "
                     f"{cc.REWARD_LABELS.get(p['reward_type'], p['reward_type'])}")
    return "\n".join(lines)


def partner_card_text(citycode: dict, partner: dict) -> str:
    split = partner["split"]
    lines = [
        f"🏪 <b>{esc(partner['title'])}</b>",
        "",
        f"Категория: {esc(partner['category']) or '—'}",
        f"Статус: <b>{esc(partner['status'])}</b>",
        "",
        f"Коммерческий бюджет: <b>{partner['budget_percent']:g}%</b> от чека",
        f"Вознаграждение клиенту: <b>{cc.REWARD_LABELS.get(partner['reward_type'], partner['reward_type'])}</b>",
        "",
        "<b>Распределение Growth Pool:</b>",
    ]
    for key in cc.SPLIT_KEYS:
        share = split.get(key, 0)
        mark = "" if share else " <i>(отключено)</i>"
        lines.append(f"  {cc.SPLIT_LABELS[key]} — <b>{share:g}%</b>{mark}")
    stats = cc.partner_stats(citycode, partner["partner_id"])
    if stats["confirmed"]:
        lines += ["", f"Покупок: <b>{stats['confirmed']}</b> · "
                      f"оборот {cc.fmt_money(stats['turnover'])} · "
                      f"пул {cc.fmt_money(stats['pool'])}"]
    return "\n".join(lines)


def blogger_cabinet_text(citycode: dict, blogger: dict, bot_username: str) -> str:
    stats = cc.blogger_stats(citycode, blogger["blogger_id"])
    balance = cc.blogger_balance(citycode, blogger["blogger_id"])
    return "\n".join([
        "📣 <b>Кабинет блогера</b>",
        "",
        f"Код: <code>{esc(blogger['code'])}</code>",
        f"Ссылка: {esc(cc.blogger_link(blogger, bot_username))}",
        "",
        f"👥 Приглашено: <b>{stats['invited']}</b>",
        f"🛒 Из них покупали: <b>{stats['buyers']}</b>",
        f"🧾 Покупок: <b>{stats['purchases']}</b> · оборот {cc.fmt_money(stats['turnover'])}",
        "",
        f"💰 Начислено: <b>{cc.fmt_money(balance['accrued'])}</b>",
        f"✅ Выплачено: {cc.fmt_money(balance['paid'])}",
        f"⏳ Доступно: <b>{cc.fmt_money(balance['available'])}</b>",
        "",
        "<i>Начисления — внутренний учёт. Выплаты фиксирует администратор.</i>",
    ])


def partner_cabinet_text(citycode: dict, partner: dict) -> str:
    stats = cc.partner_stats(citycode, partner["partner_id"])
    return "\n".join([
        f"🏬 <b>Кабинет партнёра · {esc(partner['title'])}</b>",
        "",
        f"Статус: <b>{esc(partner['status'])}</b>",
        f"Бюджет: <b>{partner['budget_percent']:g}%</b> от чека",
        "",
        f"🧾 Покупок всего: <b>{stats['transactions']}</b>",
        f"✅ Подтверждено: <b>{stats['confirmed']}</b>",
        f"💵 Оборот: <b>{cc.fmt_money(stats['turnover'])}</b>",
        f"📊 Средний чек: {cc.fmt_money(stats['avg_check'])}",
        f"🎯 Growth Pool: <b>{cc.fmt_money(stats['pool'])}</b>",
        f"👥 Клиентов: <b>{stats['clients']}</b>",
    ])


def admin_text(citycode: dict) -> str:
    s = cc.system_stats(citycode)
    return "\n".join([
        "⚙️ <b>Админка CITY CODE</b>",
        "",
        f"🏪 Партнёров: <b>{s['partners']}</b> (активных {s['partners_active']})",
        f"📣 Блогеров: <b>{s['bloggers']}</b>",
        f"🔗 Закреплено клиентов: <b>{s['attributed']}</b>",
        f"🧾 Подтверждённых покупок: <b>{s['confirmed']}</b>",
        f"💵 Оборот: <b>{cc.fmt_money(s['turnover'])}</b>",
        "",
        "<b>Обязательства:</b>",
        f"  Блогерам: <b>{cc.fmt_money(s['blogger_owed'])}</b>",
        f"  Баллов клиентам: <b>{s['customer_points']}</b>",
        f"  CITY CODE: {cc.fmt_money(s['citycode'])}",
        f"  Резерв: {cc.fmt_money(s['reserve'])}",
    ])


def finance_text(citycode: dict) -> str:
    s = cc.system_stats(citycode)
    lines = [
        "💰 <b>Финансовый учёт</b>",
        "",
        f"Общий Growth Pool: <b>{cc.fmt_money(s['blogger_owed'] + s['citycode'] + s['reserve'])}</b>",
        "",
        "<b>По направлениям:</b>",
        f"  📣 Блогерам: <b>{cc.fmt_money(s['blogger_owed'])}</b>",
        f"  🏙 CITY CODE: {cc.fmt_money(s['citycode'])}",
        f"  🎁 Клиентам: {s['customer_points']} баллов",
        f"  🛟 Резерв: {cc.fmt_money(s['reserve'])}",
        "",
        "<b>Партнёры:</b>",
    ]
    for p in citycode["partners"].values():
        st = cc.partner_stats(citycode, p["partner_id"])
        if st["confirmed"]:
            lines.append(f"  {esc(p['title'])}: {cc.fmt_money(st['pool'])} с {st['confirmed']} покупок")
    return "\n".join(lines)


def txns_text(citycode: dict) -> str:
    txns = sorted(citycode["transactions"].values(), key=lambda t: t["created_at"], reverse=True)
    if not txns:
        return ("🧾 <b>Покупки</b>\n\nПока нет. Добавить: "
                "<code>/cc_buy PT-xxxxx CC-123456 5000</code>")
    marks = {"pending": "⏳", "confirmed": "✅", "rejected": "✖️", "reversed": "↩️"}
    lines = ["🧾 <b>Покупки</b>", ""]
    for t in txns[:15]:
        partner = citycode["partners"].get(t["partner_id"], {})
        lines.append(
            f"{marks.get(t['status'], '•')} {cc.fmt_money(t['amount'])} · "
            f"{esc(partner.get('title', t['partner_id']))} · {t['passport_id']}"
        )
    lines.append("")
    lines.append("<i>✅ подтвердить · ✖️ отклонить · ↩️ отменить</i>")
    return "\n".join(lines)


def bloggers_admin_text(citycode: dict) -> str:
    if not citycode["bloggers"]:
        return ("📣 <b>Блогеры</b>\n\nПока нет. Создать: "
                "<code>/cc_blogger Имя</code>")
    lines = ["📣 <b>Блогеры</b>", ""]
    for b in citycode["bloggers"].values():
        st = cc.blogger_stats(citycode, b["blogger_id"])
        lines.append(
            f"<b>{esc(b['name'])}</b> · <code>{esc(b['code'])}</code>\n"
            f"  👥 {st['invited']} · 🛒 {st['buyers']} · "
            f"💰 {cc.fmt_money(st['accrued'])}"
        )
    return "\n".join(lines)


def payout_report_text(citycode: dict, blogger: dict) -> str:
    balance = cc.blogger_balance(citycode, blogger["blogger_id"])
    payouts = cc.payouts_of(citycode, blogger["blogger_id"])
    lines = [
        f"💸 <b>Выплаты · {esc(blogger['name'])}</b>",
        "",
        f"Начислено: <b>{cc.fmt_money(balance['accrued'])}</b>",
        f"Выплачено: {cc.fmt_money(balance['paid'])}",
        f"Осталось: <b>{cc.fmt_money(balance['available'])}</b>",
    ]
    if payouts:
        lines += ["", "<b>История выплат:</b>"]
        for p in payouts[-10:]:
            lines.append(f"  {p['paid_at'][:10]} — {cc.fmt_money(p['amount'])} · {p['status']}")
    return "\n".join(lines)
