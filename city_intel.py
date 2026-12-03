# -*- coding: utf-8 -*-
"""Аналитика, посуточная история, выгрузки бекапов и генератор карточек SEVASTOPOLAI / CITY INTELLIGENCE."""

from __future__ import annotations

import csv
import io
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

MSK_OFFSET = timedelta(hours=3)
MSK_TZ = timezone(MSK_OFFSET)

# Человеческие подписи для всех технических кодов действий
ACTION_LABELS: dict[str, str] = {
    "BTN_FOOD": "🍽 Где поесть",
    "BTN_LOCATIONS": "📍 Локации города",
    "BTN_ROUTES": "🗺 Маршруты",
    "BTN_EVENTS": "📅 Афиша событий",
    "BTN_MAIN_MENU": "🏠 Назад в меню",
    "MAIN_MENU": "🏠 Главное меню",
    "START": "🚀 Запуск бота (/start)",
    "CLUB_INFO": "🔑 Просмотр клуба City Code",
    "CLUB_JOIN": "✋ Заявка в лист ожидания",
    "PASSPORT_OPEN": "🛂 Открытие City Passport",
    "CONTACT": "💬 Связь с командой",
    "SUGGEST_PLACE": "✍️ Форма предложения места",
    "SUGGEST_WEB_SUBMIT": "📥 Отправлено новое место",
    "GEO_FIND": "📡 Поиск заведений рядом (GPS)",
    "NEARBY_FOOD": "🍔 Съестное рядом с точкой",
    "RANDOM_PICK": "🎲 Случайный выбор",
    "ALIVE_MAP": "🌿 Живая карта",
    "CITYCODE_GRANT_CLAIM": "🎁 Активация гранта City Code",
    "CITYCODE_GRANT_DENIED": "⏳ Проверка гранта City Code",
}

FOOD_CAT_LABELS: dict[str, str] = {
    "coffee": "☕ Кофе",
    "rest": "🍽 Рестораны",
    "cafe": "🍕 Кафе",
    "bakery": "🥐 Пекарни",
    "sweets": "🍰 Кондитерские",
    "delivery": "📦 Доставки",
    "nearfood": "🍔 Рядом с локацией",
}

# Группировка верхнего уровня для чистых дашбордов (без мусорных дублей кнопок)
FEATURE_GROUPS: list[tuple[str, str, set[str]]] = [
    ("food", "Где поесть", {"BTN_FOOD", "NEARBY_FOOD", "GEO_FIND"}),
    ("menu", "Навигация и меню", {"BTN_MAIN_MENU", "MAIN_MENU"}),
    ("locations", "Локации города", {"BTN_LOCATIONS"}),
    ("start", "Запуски и рефералы", {"START"}),
    ("routes", "Маршруты", {"BTN_ROUTES"}),
    ("events", "Афиша событий", {"BTN_EVENTS"}),
    ("club", "Клуб City Code", {"CLUB_INFO", "CLUB_JOIN", "CITYCODE_GRANT_CLAIM"}),
    ("passport", "City Passport", {"PASSPORT_OPEN"}),
    ("community", "Связь и предложения", {"CONTACT", "SUGGEST_PLACE", "SUGGEST_WEB_SUBMIT"}),
]


def human_action(code: str) -> str:
    code = str(code or "").strip()
    if code in ACTION_LABELS:
        return ACTION_LABELS[code]
    if code.startswith("START_SRC:"):
        src = code.split(":", 1)[1]
        if src == "ref":
            return "🔗 Переход по реф-ссылке"
        return f"🎯 Источник: {src}"
    if code.startswith("FOOD_CAT:"):
        key = code.split(":", 1)[1]
        return FOOD_CAT_LABELS.get(key, f"🍽 Категория: {key}")
    if code.startswith("DISTRICT:"):
        return f"🏘 Район: {code.split(':', 1)[1]}"
    if code.startswith("LOC_CAT:"):
        return f"📍 Локация: {code.split(':', 1)[1]}"
    if code.startswith("ROUTE_CAT:"):
        return f"🥾 Маршрут: {code.split(':', 1)[1]}"
    if code.startswith("SUB_CAT:"):
        return f"🔎 Подкатегория: {code.split(':', 1)[1]}"
    if code.startswith("EVENT_BUY:"):
        return f"🎟 Билеты: {code.split(':', 1)[1]}"
    return code


def is_sub_event(code: str) -> bool:
    """Детальные срезы (категория/район) считаем в отдельную аналитику, чтобы не раздувать главный счётчик кликов."""
    return str(code).startswith(("FOOD_CAT:", "DISTRICT:", "LOC_CAT:", "ROUTE_CAT:", "SUB_CAT:", "EVENT_BUY:"))


def record_daily_rollup(daily_stats: dict, user_id: int | str, action: str, ts: datetime | None = None) -> None:
    """Накапливает вечную посуточную сводку (в часовом поясе Севастополя МСК, UTC+3)."""
    now_utc = ts or datetime.now(timezone.utc).replace(tzinfo=None)
    msk_dt = now_utc + MSK_OFFSET
    day_key = msk_dt.strftime("%Y-%m-%d")
    hour_key = msk_dt.strftime("%H")

    bucket = daily_stats.setdefault(
        day_key,
        {
            "total": 0,
            "users": [],
            "actions": {},
            "hours": {},
            "districts": {},
            "categories": {},
        },
    )
    uid_str = str(user_id)
    users_list: list = bucket.setdefault("users", [])
    if uid_str not in users_list:
        users_list.append(uid_str)

    if is_sub_event(action):
        kind, _, val = action.partition(":")
        if kind == "DISTRICT" and val:
            d_map = bucket.setdefault("districts", {})
            d_map[val] = int(d_map.get(val, 0)) + 1
        elif val:
            c_map = bucket.setdefault("categories", {})
            label = FOOD_CAT_LABELS.get(val, val) if kind == "FOOD_CAT" else f"{val}"
            c_map[label] = int(c_map.get(label, 0)) + 1
        return

    bucket["total"] = int(bucket.get("total", 0)) + 1
    acts = bucket.setdefault("actions", {})
    acts[action] = int(acts.get(action, 0)) + 1
    hrs = bucket.setdefault("hours", {})
    hrs[hour_key] = int(hrs.get(hour_key, 0)) + 1


def backfill_daily_from_rows(daily_stats: dict, analytics_rows: list[dict]) -> None:
    """При первом запуске после обновления аккуратно восстанавливает посуточную историю из сырых логов."""
    if daily_stats or not analytics_rows:
        return
    for row in analytics_rows:
        raw_dt = str(row.get("date", ""))
        uid = row.get("user_id")
        act = str(row.get("action", ""))
        if not raw_dt or uid is None or not act:
            continue
        try:
            dt = datetime.strptime(raw_dt[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        record_daily_rollup(daily_stats, uid, act, ts=dt)


def compute_snapshot(
    passports: dict[int, dict],
    referrals: dict[int, dict],
    analytics_rows: list[dict],
    daily_stats: dict,
    last_cache_update: datetime | None = None,
) -> dict:
    """Собирает все подтверждённые метрики и квантовые индексы для отчёта и карточек."""
    backfill_daily_from_rows(daily_stats, analytics_rows)

    core_rows = [r for r in analytics_rows if not is_sub_event(str(r.get("action", "")))]
    sub_rows = [r for r in analytics_rows if is_sub_event(str(r.get("action", "")))]

    # Суммарные действия из daily_stats (если история длиннее 2000 строк) либо из core_rows
    rollup_total = sum(int(b.get("total", 0)) for b in daily_stats.values())
    total_actions = max(rollup_total, len(core_rows))

    all_uids = {str(k) for k in passports.keys()} | {str(r.get("user_id")) for r in core_rows if r.get("user_id")}
    total_users = max(len(passports), len(all_uids))
    passports_count = len(passports)
    avg_intensity = round(total_actions / max(1, total_users), 2)

    # Распределение по действиям
    act_counter: Counter = Counter()
    if daily_stats:
        for b in daily_stats.values():
            for k, v in (b.get("actions") or {}).items():
                act_counter[k] += int(v)
    else:
        for r in core_rows:
            act_counter[str(r.get("action", "UNKNOWN"))] += 1

    # Группировка по продуктовым сценариям
    grouped: Counter = Counter()
    for act, cnt in act_counter.items():
        placed = False
        if act.startswith("START_SRC:"):
            grouped["Запуски и рефералы"] += cnt
            placed = True
        else:
            for _slug, title, codes in FEATURE_GROUPS:
                if act in codes:
                    grouped[title] += cnt
                    placed = True
                    break
        if not placed:
            grouped[human_action(act)] += cnt

    # Часовая сетка МСК 00..23
    hourly = [0] * 24
    if daily_stats:
        for b in daily_stats.values():
            for h_str, v in (b.get("hours") or {}).items():
                try:
                    h_idx = int(h_str) % 24
                    hourly[h_idx] += int(v)
                except ValueError:
                    pass
    else:
        for r in core_rows:
            raw_dt = str(r.get("date", ""))
            try:
                dt = datetime.strptime(raw_dt[:19], "%Y-%m-%d %H:%M:%S") + MSK_OFFSET
                hourly[dt.hour] += 1
            except ValueError:
                pass

    peak_hour = max(range(24), key=lambda h: hourly[h]) if any(hourly) else 21
    peak_hour_val = hourly[peak_hour]

    # Посуточный ряд (последние 14 дней)
    sorted_days = sorted(daily_stats.keys())[-14:]
    daily_series = []
    prev_users: set[str] = set()
    for idx, d_key in enumerate(sorted_days):
        b = daily_stats[d_key]
        u_set = set(b.get("users") or [])
        retained = len(u_set & prev_users) if idx > 0 else 0
        ret_rate = round(100.0 * retained / len(prev_users), 1) if prev_users else 0.0
        daily_series.append(
            {
                "date": d_key,
                "dau": len(u_set),
                "actions": int(b.get("total", 0)),
                "retained": retained,
                "retention_d1": ret_rate,
            }
        )
        prev_users = u_set

    # Районы и категории
    districts: Counter = Counter()
    categories: Counter = Counter()
    for b in daily_stats.values():
        for k, v in (b.get("districts") or {}).items():
            districts[k] += int(v)
        for k, v in (b.get("categories") or {}).items():
            categories[k] += int(v)
    for r in sub_rows:
        act = str(r.get("action", ""))
        kind, _, val = act.partition(":")
        if kind == "DISTRICT" and val and not daily_stats:
            districts[val] += 1
        elif val and not daily_stats:
            categories[val] += 1

    # Экономика паспортов и клуб
    xps = sorted([int(p.get("xp") or 0) for p in passports.values()], reverse=True)
    total_xp = sum(xps)
    median_xp = xps[len(xps) // 2] if xps else 0
    waitlist_count = sum(1 for p in passports.values() if p.get("club_applied_at"))
    members_count = sum(1 for p in passports.values() if p.get("status") in ("MEMBER", "PARTNER"))
    club_views = act_counter.get("CLUB_INFO", 0)
    club_conv = round(100.0 * waitlist_count / club_views, 1) if club_views else 0.0
    ref_clicks = sum(v for k, v in act_counter.items() if k == "START_SRC:ref")

    # Квант-метрики: индекс концентрации (HHI / топ-3) и вектор вовлечённости
    top3_sum = sum(v for _, v in act_counter.most_common(3))
    top3_share = round(100.0 * top3_sum / max(1, total_actions), 1)
    shares = [v / max(1, total_actions) for v in act_counter.values() if v > 0]
    entropy = -sum(p * math.log2(p) for p in shares) if shares else 0.0
    max_entropy = math.log2(len(shares)) if len(shares) > 1 else 1.0
    diversity_idx = round(100.0 * entropy / max_entropy, 1) if max_entropy else 0.0

    # Сегодня / Вчера (по МСК)
    now_msk = datetime.now(timezone.utc).replace(tzinfo=None) + MSK_OFFSET
    today_str = now_msk.strftime("%Y-%m-%d")
    yest_str = (now_msk - timedelta(days=1)).strftime("%Y-%m-%d")
    today_bucket = daily_stats.get(today_str, {})
    yest_bucket = daily_stats.get(yest_str, {})

    return {
        "generated_at_msk": now_msk.strftime("%d.%m.%Y %H:%M MSK"),
        "report_date": now_msk.strftime("%d %b %Y").upper(),
        "total_actions": total_actions,
        "total_users": total_users,
        "passports_count": passports_count,
        "avg_intensity": avg_intensity,
        "total_xp": total_xp,
        "median_xp": median_xp,
        "top_xps": xps[:5],
        "waitlist_count": waitlist_count,
        "members_count": members_count,
        "club_views": club_views,
        "club_conv": club_conv,
        "ref_clicks": ref_clicks,
        "referrers_count": len(referrals),
        "top3_share": top3_share,
        "diversity_idx": diversity_idx,
        "peak_hour": f"{peak_hour:02d}:00–{(peak_hour + 1) % 24:02d}:00",
        "peak_hour_val": peak_hour_val,
        "hourly": hourly,
        "actions_ranked": [
            {
                "code": code,
                "label": human_action(code),
                "count": cnt,
                "share": round(100.0 * cnt / max(1, total_actions), 1),
            }
            for code, cnt in act_counter.most_common()
        ],
        "groups_ranked": [
            {
                "label": label,
                "count": cnt,
                "share": round(100.0 * cnt / max(1, total_actions), 1),
            }
            for label, cnt in grouped.most_common()
        ],
        "daily_series": daily_series,
        "districts": districts.most_common(8),
        "categories": categories.most_common(8),
        "today": {
            "date": today_str,
            "dau": len(today_bucket.get("users") or []),
            "actions": int(today_bucket.get("total", 0)),
        },
        "yesterday": {
            "date": yest_str,
            "dau": len(yest_bucket.get("users") or []),
            "actions": int(yest_bucket.get("total", 0)),
        },
        "cache_updated": last_cache_update.strftime("%d.%m %H:%M") if last_cache_update else "—",
    }


def format_admin_dashboard(snap: dict) -> str:
    """Чистый человеческий отчёт для /admin без единого сырого класснейма."""
    t = snap["today"]
    y = snap["yesterday"]
    delta_act = t["actions"] - y["actions"]
    sign = "+" if delta_act >= 0 else ""

    lines = [
        "🛰 <b>SEVASTOPOL AI · CITY INTELLIGENCE</b>",
        f"<i>Срез на {snap['generated_at_msk']}</i>",
        "",
        "<b>Главные показатели:</b>",
        f"• 👥 Жителей в базе (паспорта): <b>{snap['passports_count']}</b>",
        f"• ⚡ Всего действий: <b>{snap['total_actions']}</b> (<b>{snap['avg_intensity']}</b> на человека)",
        f"• 📆 Сегодня: <b>{t['actions']}</b> действ. / <b>{t['dau']}</b> чел. (вчера: {y['actions']} / {y['dau']}, {sign}{delta_act})",
        f"• ⏰ Пиковый час (МСК): <b>{snap['peak_hour']}</b> ({snap['peak_hour_val']} действ.)",
        "",
        "<b>Экономика и клуб City Code:</b>",
        f"• 🏅 Выдано XP: <b>{snap['total_xp']} XP</b> (медиана {snap['median_xp']} XP)",
        f"• 🔑 Воронка клуба: <b>{snap['club_views']}</b> просм. → <b>{snap['waitlist_count']}</b> в очереди ({snap['club_conv']}%)",
        f"• 🔗 Реферальных входов: <b>{snap['ref_clicks']}</b>",
        "",
        "<b>Востребованность функций:</b>",
    ]
    for item in snap["actions_ranked"][:12]:
        lines.append(f"• {item['label']} — <b>{item['count']}</b> <i>({item['share']}%)</i>")

    if snap["categories"]:
        cats_str = ", ".join(f"{k}: {v}" for k, v in snap["categories"][:5])
        lines += ["", f"<b>Внутри разделов:</b> {cats_str}"]
    if snap["districts"]:
        dist_str = ", ".join(f"{k}: {v}" for k, v in snap["districts"][:5])
        lines += [f"<b>Районы:</b> {dist_str}"]

    lines += [
        "",
        f"🔄 Кэш базы: {snap['cache_updated']}",
        "🖼 Карточки для соцсетей: /pulse · /quant",
        "💾 Полный бэкап паспортов и таблицы людей: /backup",
    ]
    return "\n".join(lines)


def export_passports_csv(passports: dict[int, dict]) -> bytes:
    """Готовая таблица всех пользователей (UTF-8 с BOM — сразу красиво открывается в Excel)."""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "Telegram ID",
            "Паспорт",
            "Имя",
            "Username",
            "Когорта",
            "Статус",
            "XP",
            "Активных дней",
            "Откуда пришёл",
            "В очереди City Code",
            "Дата регистрации",
        ]
    )
    rows = sorted(passports.items(), key=lambda kv: int(kv[1].get("xp") or 0), reverse=True)
    for uid, p in rows:
        writer.writerow(
            [
                uid,
                p.get("passport_id", ""),
                p.get("name", ""),
                f"@{p['username']}" if p.get("username") else "",
                p.get("cohort", "beta"),
                p.get("status", "GUEST"),
                int(p.get("xp") or 0),
                len(p.get("active_days") or []),
                p.get("source") or "direct",
                p.get("club_applied_at") or "",
                str(p.get("created_at") or "")[:19],
            ]
        )
    return buf.getvalue().encode("utf-8")


# ────────────────────── ГЕНЕРАТОР ВИЗУАЛОВ (CITY INTELLIGENCE) ──────────────────────

FONT_SANS_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_SANS_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_MONO_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_MONO_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"


def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size=size)
    except OSError:
        return ImageFont.load_default()


# Палитра SEVASTOPOLAI / CITY INTELLIGENCE (графит + холодная бирюза/мята)
BG_DARK = (11, 15, 20)
BG_PANEL = (17, 23, 31)
BG_PANEL_ALT = (21, 29, 39)
GRID_LINE = (27, 36, 48)
BORDER_SUBTLE = (38, 52, 69)
ACCENT_TEAL = (32, 227, 178)
ACCENT_CYAN = (41, 182, 246)
ACCENT_AMBER = (245, 185, 66)
TEXT_MAIN = (236, 242, 248)
TEXT_DIM = (138, 155, 175)
TEXT_MUTED = (84, 101, 122)


def _strip_emoji(label: str) -> str:
    """Оставляет чистую кириллицу/латиницу для строгой технической типографики."""
    cleaned = "".join(ch for ch in label if ord(ch) < 0x2600 or ch in "—–·•№₽%")
    # Убираем ведущие пробелы и сиротские вариационные селекторы
    cleaned = cleaned.replace("\ufe0f", "").strip()
    return cleaned


def _draw_tech_grid(draw: ImageDraw.ImageDraw, w: int, h: int, step: int = 40) -> None:
    for x in range(0, w, step):
        draw.line([(x, 0), (x, h)], fill=GRID_LINE, width=1)
    for y in range(0, h, step):
        draw.line([(0, y), (w, y)], fill=GRID_LINE, width=1)
    # Технические перекрестия по углам
    for cx in (48, w - 48):
        for cy in (48, h - 48):
            draw.line([(cx - 8, cy), (cx + 8, cy)], fill=ACCENT_TEAL, width=1)
            draw.line([(cx, cy - 8), (cx, cy + 8)], fill=ACCENT_TEAL, width=1)


def _panel(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], fill=BG_PANEL, border=BORDER_SUBTLE) -> None:
    draw.rounded_rectangle(box, radius=14, fill=fill, outline=border, width=1)


def render_daily_pulse_card(snap: dict, out_path: str | Path | None = None) -> bytes:
    """Вертикальный дашборд 01 / DAILY PULSE (1080x1350 — идеально для ТГ, X и Instagram 4:5)."""
    W, H = 1080, 1350
    img = Image.new("RGB", (W, H), BG_DARK)
    draw = ImageDraw.Draw(img)
    _draw_tech_grid(draw, W, H, step=45)

    f_mono_xs = _font(FONT_MONO_REG, 16)
    f_mono_sm = _font(FONT_MONO_BOLD, 18)
    f_mono_md = _font(FONT_MONO_BOLD, 22)
    f_title = _font(FONT_SANS_BOLD, 42)
    f_kpi_val = _font(FONT_MONO_BOLD, 56)
    f_kpi_lbl = _font(FONT_SANS_REG, 19)
    f_sec = _font(FONT_MONO_BOLD, 20)
    f_row = _font(FONT_SANS_REG, 21)
    f_row_b = _font(FONT_MONO_BOLD, 21)

    # Верхний технический хедер
    draw.rounded_rectangle((54, 48, 250, 82), radius=6, fill=(16, 44, 42), outline=ACCENT_TEAL, width=1)
    draw.ellipse((68, 59, 80, 71), fill=ACCENT_TEAL)
    draw.text((90, 55), "SYSTEM ACTIVE", font=f_mono_xs, fill=ACCENT_TEAL)
    draw.text((W - 54, 55), "44.6167° N · 33.5254° E", font=f_mono_xs, fill=TEXT_DIM, anchor="ra")

    draw.text((54, 102), "SEVASTOPOL AI // CITY INTELLIGENCE", font=f_mono_sm, fill=ACCENT_CYAN)
    draw.text((54, 132), "01 / DAILY BOT PULSE", font=f_title, fill=TEXT_MAIN)
    draw.text((W - 54, 152), f"SNAPSHOT: {snap['generated_at_msk']}", font=f_mono_xs, fill=TEXT_DIM, anchor="ra")

    # 4 главных KPI
    kpis = [
        ("ВСЕГО ДЕЙСТВИЙ", f"{snap['total_actions']}", f"ПИК {snap['peak_hour']}", ACCENT_TEAL),
        ("ЖИТЕЛЕЙ (ПАСПОРТА)", f"{snap['passports_count']}", "100% ACTIVATED", ACCENT_CYAN),
        ("ИНТЕНСИВНОСТЬ", f"{snap['avg_intensity']}", "ДЕЙСТВИЙ / ЧЕЛ.", ACCENT_TEAL),
        ("КЛУБ CITY CODE", f"{snap['club_conv']}%", f"WAITLIST: {snap['waitlist_count']} ЧЕЛ.", ACCENT_AMBER),
    ]
    card_w = (W - 108 - 36) // 4
    y_kpi = 205
    for i, (lbl, val, sub, col) in enumerate(kpis):
        x0 = 54 + i * (card_w + 12)
        x1 = x0 + card_w
        _panel(draw, (x0, y_kpi, x1, y_kpi + 168))
        draw.line([(x0 + 18, y_kpi), (x0 + 84, y_kpi)], fill=col, width=3)
        draw.text((x0 + 20, y_kpi + 20), lbl, font=f_mono_xs, fill=TEXT_DIM)
        draw.text((x0 + 20, y_kpi + 54), val, font=f_kpi_val, fill=TEXT_MAIN)
        draw.text((x0 + 20, y_kpi + 130), sub, font=f_mono_xs, fill=col)

    # Левая панель: Рейтинг функций (все подтверждённые действия)
    _panel(draw, (54, 398, 635, 975))
    draw.text((78, 420), "FEATURE DEMAND // РАСПРЕДЕЛЕНИЕ СЦЕНАРИЕВ", font=f_sec, fill=ACCENT_TEAL)
    items = snap["actions_ranked"][:10]
    max_cnt = max((it["count"] for it in items), default=1)
    row_y = 468
    for idx, it in enumerate(items, 1):
        name = _strip_emoji(it["label"])[:26]
        cnt = it["count"]
        share = it["share"]
        draw.text((78, row_y), f"{idx:02d}", font=f_mono_xs, fill=TEXT_MUTED)
        draw.text((112, row_y - 2), name, font=f_row, fill=TEXT_MAIN)
        draw.text((610, row_y - 1), f"{cnt:>3}  ({share:>4.1f}%)", font=f_row_b, fill=ACCENT_TEAL, anchor="ra")
        # Прогресс-бар
        bar_x0, bar_x1 = 112, 610
        bar_y = row_y + 28
        draw.rounded_rectangle((bar_x0, bar_y, bar_x1, bar_y + 7), radius=3, fill=BG_DARK)
        fill_w = max(8, int((bar_x1 - bar_x0) * (cnt / max_cnt)))
        bar_col = ACCENT_TEAL if idx <= 3 else ACCENT_CYAN if idx <= 6 else (78, 114, 148)
        draw.rounded_rectangle((bar_x0, bar_y, bar_x0 + fill_w, bar_y + 7), radius=3, fill=bar_col)
        row_y += 49

    # Правая верхняя панель: Структурные индексы & Экономика паспортов
    _panel(draw, (655, 398, W - 54, 680))
    draw.text((678, 420), "PASSPORT & QUANT INDEX", font=f_sec, fill=ACCENT_CYAN)
    q_rows = [
        ("ТОП-3 СЦЕНАРИЯ", f"{snap['top3_share']}%"),
        ("ИНДЕКС ОХВАТА МЕНЮ", f"{snap['diversity_idx']}%"),
        ("СУММАРНЫЙ XP В СЕТИ", f"{snap['total_xp']} XP"),
        ("МЕДИАННЫЙ БАЛАНС", f"{snap['median_xp']} XP"),
        ("РЕФЕРАЛЬНЫЕ ВХОДЫ", f"{snap['ref_clicks']}"),
        ("КЭШ ТАБЛИЦЫ", f"{snap['cache_updated']}"),
    ]
    qy = 468
    for k_lbl, k_val in q_rows:
        draw.text((678, qy), k_lbl, font=f_mono_xs, fill=TEXT_DIM)
        draw.text((W - 78, qy - 2), k_val, font=f_mono_md, fill=TEXT_MAIN, anchor="ra")
        draw.line([(678, qy + 26), (W - 78, qy + 26)], fill=GRID_LINE, width=1)
        qy += 34

    # Правая нижняя панель: Динамика по дням (подтверждённые срезы)
    _panel(draw, (655, 700, W - 54, 975))
    draw.text((678, 722), "DAILY COHORTS // DAU & D1", font=f_sec, fill=ACCENT_TEAL)
    d_series = snap["daily_series"][-5:]
    dy = 768
    f_cohort = _font(FONT_MONO_REG, 14)
    for d_row in d_series:
        d_short = d_row["date"][5:].replace("-", ".")
        dau_v = d_row["dau"]
        act_v = d_row["actions"]
        ret_str = f"D1 {d_row['retention_d1']}%" if d_row["retained"] else "START"
        draw.rounded_rectangle((678, dy, W - 78, dy + 34), radius=6, fill=BG_PANEL_ALT)
        draw.text((690, dy + 9), d_short, font=_font(FONT_MONO_BOLD, 15), fill=ACCENT_CYAN)
        draw.text((764, dy + 9), f"DAU {dau_v}", font=f_cohort, fill=TEXT_MAIN)
        draw.text((846, dy + 9), f"{act_v} ops", font=f_cohort, fill=ACCENT_TEAL)
        draw.text((W - 88, dy + 9), ret_str, font=f_cohort, fill=TEXT_DIM, anchor="ra")
        dy += 40

    # Нижняя широкая панель: Почасовой ритм Севастополя (24 часа МСК)
    _panel(draw, (54, 998, W - 54, 1265))
    draw.text((78, 1020), "HOURLY TELEMETRY // ПОЧАСОВАЯ АКТИВНОСТЬ (МСК, UTC+3)", font=f_sec, fill=ACCENT_TEAL)
    draw.text((W - 78, 1022), f"PEAK WINDOW: {snap['peak_hour']}", font=f_mono_xs, fill=ACCENT_AMBER, anchor="ra")

    hourly = snap["hourly"]
    h_max = max(hourly) if any(hourly) else 1
    chart_x0, chart_x1 = 84, W - 84
    chart_y0, chart_y1 = 1070, 1215
    col_step = (chart_x1 - chart_x0) / 24.0
    for h_i, h_val in enumerate(hourly):
        bx0 = int(chart_x0 + h_i * col_step + 4)
        bx1 = int(chart_x0 + (h_i + 1) * col_step - 4)
        bh = int((chart_y1 - chart_y0) * (h_val / h_max)) if h_val > 0 else 3
        by0 = chart_y1 - bh
        is_peak = h_val == h_max and h_val > 0
        bcol = ACCENT_AMBER if is_peak else ACCENT_TEAL if h_val >= h_max * 0.45 else (45, 86, 112)
        draw.rounded_rectangle((bx0, by0, bx1, chart_y1), radius=4, fill=bcol)
        if h_val > 0:
            draw.text(((bx0 + bx1) // 2, by0 - 18), str(h_val), font=_font(FONT_MONO_REG, 13), fill=TEXT_DIM, anchor="ma")
        if h_i % 2 == 0:
            draw.text(((bx0 + bx1) // 2, chart_y1 + 10), f"{h_i:02d}", font=_font(FONT_MONO_REG, 14), fill=TEXT_MUTED, anchor="ma")

    # Подвал (с отступом от угловых перекрестий)
    draw.text((68, 1292), "VERIFIED TELEMETRY · t.me/Sevastopol_AI · @SevastopolAiBot", font=f_mono_xs, fill=TEXT_DIM)
    draw.text((W - 68, 1292), "CITY CODE ANALYTICS ENGINE v2.0", font=f_mono_xs, fill=TEXT_MUTED, anchor="ra")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    raw = buf.getvalue()
    if out_path:
        Path(out_path).write_bytes(raw)
    return raw


def render_quant_matrix_card(snap: dict, out_path: str | Path | None = None) -> bytes:
    """Широкоформатный Quant Intelligence терминал (1600x900 — идеально под X / Twitter и обложку ТГ-поста)."""
    W, H = 1600, 900
    img = Image.new("RGB", (W, H), BG_DARK)
    draw = ImageDraw.Draw(img)
    _draw_tech_grid(draw, W, H, step=40)

    f_mono_xs = _font(FONT_MONO_REG, 15)
    f_mono_sm = _font(FONT_MONO_BOLD, 18)
    f_title = _font(FONT_SANS_BOLD, 38)
    f_big = _font(FONT_MONO_BOLD, 48)
    f_row = _font(FONT_SANS_REG, 19)
    f_row_b = _font(FONT_MONO_BOLD, 19)

    # Шапка терминала
    draw.text((68, 38), "SEVASTOPOL AI // QUANTITATIVE URBAN TELEMETRY", font=f_mono_sm, fill=ACCENT_TEAL)
    draw.text((68, 68), "04 / FEATURE & COHORT INTELLIGENCE MATRIX", font=f_title, fill=TEXT_MAIN)
    draw.rounded_rectangle((W - 406, 44, W - 66, 84), radius=8, fill=(16, 38, 46), outline=ACCENT_CYAN, width=1)
    draw.text((W - 236, 55), f"UTC+3 · {snap['generated_at_msk']}", font=f_mono_xs, fill=ACCENT_CYAN, anchor="ma")

    # Левая колонка: Продуктовая матрица (группы сценариев)
    _panel(draw, (50, 135, 560, 560))
    draw.text((74, 158), "SCENARIO CLUSTERS // ДОЛЯ ВНИМАНИЯ", font=f_mono_sm, fill=ACCENT_TEAL)
    groups = snap["groups_ranked"][:7]
    g_max = max((g["count"] for g in groups), default=1)
    gy = 204
    for g in groups:
        lbl = _strip_emoji(g["label"])[:24]
        draw.text((74, gy), lbl, font=f_row, fill=TEXT_MAIN)
        draw.text((536, gy), f"{g['count']} ({g['share']}%)", font=f_row_b, fill=ACCENT_TEAL, anchor="ra")
        bx0, bx1 = 74, 536
        draw.rounded_rectangle((bx0, gy + 27, bx1, gy + 35), radius=4, fill=BG_DARK)
        fw = max(8, int((bx1 - bx0) * (g["count"] / g_max)))
        draw.rounded_rectangle((bx0, gy + 27, bx0 + fw, gy + 35), radius=4, fill=ACCENT_CYAN)
        gy += 48

    # Центральная панель: Кривая интенсивности за 24 часа (Area / Line Quant Plot)
    _panel(draw, (584, 135, 1130, 560))
    draw.text((608, 158), "INTRADAY SIGNAL // ПОЧАСОВОЙ ИМПУЛЬС ГОРОДА", font=f_mono_sm, fill=ACCENT_CYAN)
    hourly = snap["hourly"]
    h_max = max(hourly) if any(hourly) else 1
    px0, px1 = 620, 1098
    py0, py1 = 225, 505
    # Горизонтальные уровни квантования
    for lvl in (0.25, 0.5, 0.75, 1.0):
        ly = int(py1 - (py1 - py0) * lvl)
        draw.line([(px0, ly), (px1, ly)], fill=GRID_LINE, width=1)
        draw.text((px0 - 6, ly - 7), f"{int(h_max * lvl)}", font=f_mono_xs, fill=TEXT_MUTED, anchor="ra")

    pts = []
    for i, v in enumerate(hourly):
        x = int(px0 + i * (px1 - px0) / 23.0)
        y = int(py1 - (py1 - py0) * (v / h_max))
        pts.append((x, y))

    # Заливка столбиками тонкого спектра + ломаная кривая
    for (x, y), v in zip(pts, hourly):
        if v > 0:
            draw.line([(x, y), (x, py1)], fill=(26, 78, 88), width=4)
    if len(pts) > 1:
        draw.line(pts, fill=ACCENT_TEAL, width=3)
    for idx_h, ((x, y), v) in enumerate(zip(pts, hourly)):
        r = 5 if v == h_max and v > 0 else 3
        col = ACCENT_AMBER if v == h_max and v > 0 else ACCENT_TEAL
        draw.ellipse((x - r, y - r, x + r, y + r), fill=col)
        if idx_h % 3 == 0:
            draw.text((x, py1 + 12), f"{idx_h:02d}:00", font=f_mono_xs, fill=TEXT_MUTED, anchor="ma")

    # Правая колонка: Квантовые KPI и когортная воронка клуба
    _panel(draw, (1154, 135, W - 50, 560))
    draw.text((1178, 158), "SYSTEM METRICS // KPI", font=f_mono_sm, fill=ACCENT_AMBER)
    right_metrics = [
        ("TOTAL ACTIONS", f"{snap['total_actions']}", ACCENT_TEAL),
        ("CITY PASSPORTS", f"{snap['passports_count']}", ACCENT_CYAN),
        ("ACTIONS / USER", f"{snap['avg_intensity']}", TEXT_MAIN),
        ("SHANNON DIVERSITY", f"{snap['diversity_idx']}%", ACCENT_TEAL),
        ("CLUB CONVERSION", f"{snap['club_conv']}%", ACCENT_AMBER),
    ]
    ry = 202
    for m_lbl, m_val, m_col in right_metrics:
        draw.rounded_rectangle((1178, ry, W - 74, ry + 58), radius=8, fill=BG_PANEL_ALT)
        draw.text((1196, ry + 18), m_lbl, font=f_mono_xs, fill=TEXT_DIM)
        draw.text((W - 92, ry + 12), m_val, font=_font(FONT_MONO_BOLD, 28), fill=m_col, anchor="ra")
        ry += 68

    # Нижний ряд: 3 аналитических блока (Топ-паспорта XP · Посуточный тренд · Воронка экосистемы)
    _panel(draw, (50, 584, 560, 825))
    draw.text((74, 606), "XP DISTRIBUTION // ЛИДЕРЫ СЕТИ", font=f_mono_sm, fill=ACCENT_TEAL)
    draw.text((74, 646), f"Суммарная эмиссия: {snap['total_xp']} XP", font=f_row, fill=TEXT_DIM)
    top_xps = snap["top_xps"] or [0]
    tx_max = max(top_xps) or 1
    bx = 74
    for rank_i, xp_v in enumerate(top_xps[:5], 1):
        bw = 78
        bh = max(14, int(95 * (xp_v / tx_max)))
        by0 = 785 - bh
        draw.rounded_rectangle((bx, by0, bx + bw, 785), radius=6, fill=ACCENT_TEAL if rank_i == 1 else (38, 112, 132))
        draw.text((bx + bw // 2, by0 - 20), f"{xp_v} XP", font=f_mono_xs, fill=TEXT_MAIN, anchor="ma")
        draw.text((bx + bw // 2, 793), f"#{rank_i}", font=f_mono_xs, fill=TEXT_MUTED, anchor="ma")
        bx += 92

    _panel(draw, (584, 584, 1130, 825))
    draw.text((608, 606), "COHORT VELOCITY // СУТОЧНЫЕ СРЕЗЫ", font=f_mono_sm, fill=ACCENT_CYAN)
    cy = 650
    for d_row in snap["daily_series"][-4:]:
        per_u = round(d_row["actions"] / max(1, d_row["dau"]), 1)
        draw.rounded_rectangle((608, cy, 1106, cy + 36), radius=6, fill=BG_PANEL_ALT)
        draw.text((624, cy + 9), d_row["date"], font=f_mono_xs, fill=ACCENT_CYAN)
        draw.text((765, cy + 9), f"DAU: {d_row['dau']}", font=f_mono_xs, fill=TEXT_MAIN)
        draw.text((885, cy + 9), f"OPS: {d_row['actions']}", font=f_mono_xs, fill=ACCENT_TEAL)
        draw.text((1090, cy + 9), f"{per_u} / чел", font=f_mono_xs, fill=ACCENT_AMBER, anchor="ra")
        cy += 42

    _panel(draw, (1154, 584, W - 50, 825))
    draw.text((1178, 606), "ACQUISITION & FUNNEL", font=f_mono_sm, fill=ACCENT_AMBER)
    funnel = [
        ("ВСЕГО ПАСПОРТОВ", f"{snap['passports_count']}"),
        ("РЕФЕРАЛЬНЫЕ ПЕРЕХОДЫ", f"{snap['ref_clicks']}"),
        ("ИНТЕРЕС К CITY CODE", f"{snap['club_views']}"),
        ("ЗАЯВКИ В WAITLIST", f"{snap['waitlist_count']}"),
    ]
    fy = 650
    for fl, fv in funnel:
        draw.text((1178, fy), fl, font=f_mono_xs, fill=TEXT_DIM)
        draw.text((W - 74, fy - 2), fv, font=f_row_b, fill=TEXT_MAIN, anchor="ra")
        draw.line([(1178, fy + 26), (W - 74, fy + 26)], fill=GRID_LINE, width=1)
        fy += 40

    draw.text((68, 848), "SEVASTOPOL AI · VERIFIED ON-SERVER STATE · NO SYNTHETIC EXTRAPOLATION", font=f_mono_xs, fill=TEXT_MUTED)
    draw.text((W - 68, 848), "t.me/Sevastopol_AI", font=f_mono_sm, fill=ACCENT_TEAL, anchor="ra")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    raw = buf.getvalue()
    if out_path:
        Path(out_path).write_bytes(raw)
    return raw


def render_city_map_card(snap: dict, out_path: str | Path | None = None) -> bytes:
    """Квадратный тактический дашборд 03 / CITY MAP & URBAN DEMAND (1080x1080 — под Instagram / ТГ / X)."""
    W, H = 1080, 1080
    img = Image.new("RGB", (W, H), BG_DARK)
    draw = ImageDraw.Draw(img)
    _draw_tech_grid(draw, W, H, step=45)

    f_mono_xs = _font(FONT_MONO_REG, 15)
    f_mono_sm = _font(FONT_MONO_BOLD, 18)
    f_title = _font(FONT_SANS_BOLD, 38)
    f_row = _font(FONT_SANS_REG, 19)
    f_row_b = _font(FONT_MONO_BOLD, 19)

    draw.text((68, 44), "SEVASTOPOL AI // SPATIAL & SCENARIO RADAR", font=f_mono_sm, fill=ACCENT_TEAL)
    draw.text((68, 74), "03 / CITY DEMAND TELEMETRY", font=f_title, fill=TEXT_MAIN)
    draw.text((W - 68, 52), "SECTOR: SEVASTOPOL BAY", font=f_mono_xs, fill=ACCENT_CYAN, anchor="ra")
    draw.text((W - 68, 76), snap["generated_at_msk"], font=f_mono_xs, fill=TEXT_DIM, anchor="ra")

    # Левый радар: Схематичная координатная карта бухты и узлов интереса Севастополя
    _panel(draw, (54, 145, 555, 650))
    draw.text((78, 168), "URBAN RADAR // УЗЛЫ ПРИТЯЖЕНИЯ", font=f_mono_sm, fill=ACCENT_CYAN)
    cx, cy = 304, 412
    for rad in (70, 130, 190):
        draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), outline=GRID_LINE, width=1)
    draw.line([(cx - 205, cy), (cx + 205, cy)], fill=GRID_LINE, width=1)
    draw.line([(cx, cy - 205), (cx, cy + 205)], fill=GRID_LINE, width=1)

    bay_coast = [
        (125, 355), (185, 368), (245, 378), (315, 372), (390, 360), (455, 352),
    ]
    south_coast = [
        (125, 425), (175, 408), (235, 418), (282, 445), (302, 405), (368, 398), (445, 385),
    ]
    draw.line(bay_coast, fill=(44, 108, 132), width=2)
    draw.line(south_coast, fill=ACCENT_CYAN, width=2)

    nodes = [
        ("ЦЕНТР / АРТБУХТА", 308, 404, ACCENT_TEAL, 10, "right"),
        ("ХЕРСОНЕС", 205, 418, ACCENT_CYAN, 8, "top"),
        ("КАМЫШОВАЯ / ОМЕГА", 150, 456, ACCENT_TEAL, 7, "right"),
        ("ОСТРЯКОВА", 342, 482, ACCENT_CYAN, 7, "right"),
        ("СЕВЕРНАЯ СТОРОНА", 285, 338, (90, 165, 200), 6, "right"),
        ("БАЛАКЛАВА", 378, 552, ACCENT_AMBER, 8, "right"),
        ("ФИОЛЕНТ", 195, 540, ACCENT_TEAL, 7, "right"),
    ]
    for n_lbl, nx, ny, ncol, nr, pos in nodes:
        draw.ellipse((nx - nr - 5, ny - nr - 5, nx + nr + 5, ny + nr + 5), outline=ncol, width=1)
        draw.ellipse((nx - nr, ny - nr, nx + nr, ny + nr), fill=ncol)
        if pos == "top":
            draw.text((nx, ny - nr - 18), n_lbl, font=_font(FONT_MONO_REG, 12), fill=TEXT_MAIN, anchor="ma")
        else:
            draw.text((nx + nr + 10, ny - 6), n_lbl, font=_font(FONT_MONO_REG, 12), fill=TEXT_MAIN)

    draw.text((78, 614), "44°36'N 33°31'E · GEOSPATIAL LAYER READY", font=_font(FONT_MONO_REG, 13), fill=TEXT_MUTED)

    # Правая панель: Вектор пользовательских запросов (Еда / Локации / Маршруты / Афиша)
    _panel(draw, (578, 145, W - 54, 650))
    draw.text((602, 168), "URBAN INTENT // ЧТО ИЩУТ В ГОРОДЕ", font=f_mono_sm, fill=ACCENT_TEAL)

    core_map = {it["code"]: it["count"] for it in snap["actions_ranked"]}
    urban_vectors = [
        ("Гастрономия и кофе", core_map.get("BTN_FOOD", 0) + core_map.get("NEARBY_FOOD", 0) + core_map.get("GEO_FIND", 0), ACCENT_TEAL),
        ("Городские локации", core_map.get("BTN_LOCATIONS", 0), ACCENT_CYAN),
        ("Авторские маршруты", core_map.get("BTN_ROUTES", 0), ACCENT_TEAL),
        ("Клуб City Code", core_map.get("CLUB_INFO", 0) + core_map.get("CLUB_JOIN", 0), ACCENT_AMBER),
        ("Афиша и события", core_map.get("BTN_EVENTS", 0), ACCENT_CYAN),
        ("Прямой контакт и база", core_map.get("CONTACT", 0) + core_map.get("SUGGEST_PLACE", 0), (96, 140, 178)),
    ]
    uv_sum = max(1, sum(v for _, v, _ in urban_vectors))
    uv_max = max((v for _, v, _ in urban_vectors), default=1) or 1
    uy = 220
    for u_lbl, u_val, u_col in urban_vectors:
        u_pct = round(100.0 * u_val / uv_sum, 1)
        draw.text((602, uy), u_lbl, font=f_row, fill=TEXT_MAIN)
        draw.text((W - 78, uy), f"{u_val}  ({u_pct}%)", font=f_row_b, fill=u_col, anchor="ra")
        bx0, bx1 = 602, W - 78
        draw.rounded_rectangle((bx0, uy + 28, bx1, uy + 38), radius=5, fill=BG_DARK)
        fw = max(8, int((bx1 - bx0) * (u_val / uv_max)))
        draw.rounded_rectangle((bx0, uy + 28, bx0 + fw, uy + 38), radius=5, fill=u_col)
        uy += 66

    # Нижняя широкая панель: Сводка городской экосистемы
    _panel(draw, (54, 674, W - 54, 985))
    draw.text((78, 698), "ECOSYSTEM PULSE // СРЕЗ ПЛАТФОРМЫ SEVASTOPOL AI", font=f_mono_sm, fill=ACCENT_AMBER)

    tiles = [
        ("ПАСПОРТА", f"{snap['passports_count']}", "Подтверждённые жители и гости", ACCENT_TEAL),
        ("ЗАПРОСЫ МЕСТ", f"{uv_sum}", "Обращения к базе точек города", ACCENT_CYAN),
        ("ГЛУБИНА", f"{snap['avg_intensity']}", "Среднее действий на паспорт", ACCENT_TEAL),
        ("CITY CODE", f"{snap['club_conv']}%", f"Заявок в waitlist: {snap['waitlist_count']}", ACCENT_AMBER),
    ]
    tw = (W - 156 - 36) // 4
    tx = 78
    for t_lbl, t_val, t_desc, t_col in tiles:
        draw.rounded_rectangle((tx, 742, tx + tw, 955), radius=10, fill=BG_PANEL_ALT, outline=BORDER_SUBTLE, width=1)
        draw.text((tx + 16, 760), t_lbl, font=_font(FONT_MONO_BOLD, 14), fill=TEXT_DIM)
        draw.text((tx + 16, 804), t_val, font=_font(FONT_MONO_BOLD, 44), fill=t_col)
        words = t_desc.split()
        mid = max(1, len(words) // 2)
        draw.text((tx + 16, 888), " ".join(words[:mid]), font=_font(FONT_SANS_REG, 14), fill=TEXT_DIM)
        draw.text((tx + 16, 910), " ".join(words[mid:]), font=_font(FONT_SANS_REG, 14), fill=TEXT_DIM)
        tx += tw + 12

    draw.text((68, 1018), "SEVASTOPOL AI · ГОРОДСКАЯ АНАЛИТИЧЕСКАЯ ПЛАТФОРМА", font=f_mono_xs, fill=TEXT_DIM)
    draw.text((W - 68, 1018), "t.me/Sevastopol_AI", font=f_mono_sm, fill=ACCENT_TEAL, anchor="ra")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    raw = buf.getvalue()
    if out_path:
        Path(out_path).write_bytes(raw)
    return raw
