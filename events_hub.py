# -*- coding: utf-8 -*-
"""Сбор событий Севастополя, модерация в личке админа и автопостинг в канал @Sevastopol_AI."""

from __future__ import annotations

import hashlib
import html
import re
import urllib.parse
from datetime import date, datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

MSK_OFFSET = timedelta(hours=3)
MSK_TZ = timezone(MSK_OFFSET)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

# Предустановленные источники Севастополя (сайты с билетами + публичные ТГ-каналы через t.me/s/...)
DEFAULT_EVENT_SOURCES: list[dict] = [
    {
        "url": "https://sev.afishagoroda.ru/events",
        "kind": "afishagoroda",
        "title": "Афиша Города · Севастополь",
        "enabled": True,
    },
    {
        "url": "https://quicktickets.ru/sevastopol-teatr-lunacharskogo",
        "kind": "quicktickets",
        "title": "Театр им. Луначарского (QuickTickets)",
        "enabled": True,
    },
    {
        "url": "https://quicktickets.ru/sevastopol-cki",
        "kind": "quicktickets",
        "title": "СЦКиИ · Ленина 25 (QuickTickets)",
        "enabled": True,
    },
    {
        "url": "https://sevastopol.kassa24.ru/",
        "kind": "kassa24",
        "title": "Kassa24 · Севастополь",
        "enabled": True,
    },
    {
        "url": "https://t.me/s/afisha_payberry",
        "kind": "tg_channel",
        "title": "Payberry Афиша (Telegram)",
        "enabled": True,
    },
    {
        "url": "https://t.me/s/new_chersones",
        "kind": "tg_channel",
        "title": "Новый Херсонес (Telegram)",
        "enabled": True,
    },
    {
        "url": "https://t.me/s/concert_crimea",
        "kind": "tg_channel",
        "title": "Музыка на закате (Telegram)",
        "enabled": True,
    },
    {
        "url": "https://t.me/s/zolotayabalka1889",
        "kind": "tg_channel",
        "title": "Золотая Балка · винодельня (Telegram)",
        "enabled": True,
    },
    {
        "url": "https://t.me/s/teatrlunacharskogo",
        "kind": "tg_channel",
        "title": "Театр Луначарского (Telegram)",
        "enabled": True,
    },
    # Городские каналы: то, что интересно читать, а не только афиша
    {
        "url": "https://t.me/s/sevastopol",
        "kind": "tg_channel",
        "title": "Севастополь (Telegram)",
        "enabled": True,
    },
    {
        "url": "https://t.me/s/sevnews",
        "kind": "tg_channel",
        "title": "Новости Севастополя (Telegram)",
        "enabled": True,
    },
    {
        "url": "https://t.me/s/obl_gov_sevastopol",
        "kind": "tg_channel",
        "title": "Правительство Севастополя (Telegram)",
        "enabled": True,
    },
    {
        "url": "https://t.me/s/mgts_sevastopol",
        "kind": "tg_channel",
        "title": "Молодёжный центр Севастополя (Telegram)",
        "enabled": True,
    },
]

RU_MONTHS: dict[str, int] = {
    "январ": 1,
    "янв": 1,
    "феврал": 2,
    "фев": 2,
    "март": 3,
    "мар": 3,
    "апрел": 4,
    "апр": 4,
    "мая": 5,
    "май": 5,
    "июн": 6,
    "июл": 7,
    "август": 8,
    "авг": 8,
    "сентябр": 9,
    "сен": 9,
    "сент": 9,
    "октябр": 10,
    "окт": 10,
    "ноябр": 11,
    "ноя": 11,
    "декабр": 12,
    "дек": 12,
}

RU_WEEKDAYS = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
RU_MONTH_GEN = (
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)

TICKET_DOMAINS = (
    "kassa24.ru",
    "quicktickets.ru",
    "payberry.ru",
    "afishagoroda.ru",
    "ticketscloud.com",
    "nethouse.ru",
    "timepad.ru",
    "qtickets.ru",
    "radario.ru",
    "intickets.ru",
    "orbilet.ru",
    "afisha.yandex.ru",
)

STOP_WORDS_GIVEAWAY = (
    "итоги розыгрыша",
    "победитель розыгрыша",
    "условия розыгрыша",
    "поздравляем с днем рождения",
    "свой день рождения отмечает",
)


def now_msk() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None) + MSK_OFFSET


def normalize_source_input(raw: str) -> dict | None:
    """Превращает @channel, t.me/channel или любой https://... в аккуратный источник парсера."""
    s = (raw or "").strip()
    if not s:
        return None
    if s.startswith("@"):
        slug = re.sub(r"[^A-Za-z0-9_]", "", s[1:])
        if not slug:
            return None
        return {"url": f"https://t.me/s/{slug}", "kind": "tg_channel", "title": f"@{slug} (Telegram)", "enabled": True}

    if s.startswith(("t.me/", "https://t.me/", "http://t.me/")):
        parsed = urllib.parse.urlparse(s if "://" in s else "https://" + s)
        parts = [p for p in parsed.path.split("/") if p]
        if not parts:
            return None
        slug = parts[1] if parts[0] == "s" and len(parts) > 1 else parts[0]
        slug = re.sub(r"[^A-Za-z0-9_]", "", slug)
        if not slug:
            return None
        return {"url": f"https://t.me/s/{slug}", "kind": "tg_channel", "title": f"@{slug} (Telegram)", "enabled": True}

    if not s.startswith(("http://", "https://")):
        s = "https://" + s
    parsed = urllib.parse.urlparse(s)
    host = (parsed.netloc or "").lower()
    if not host:
        return None
    if "afishagoroda.ru" in host:
        kind = "afishagoroda"
    elif "quicktickets.ru" in host:
        kind = "quicktickets"
    elif "kassa24.ru" in host:
        kind = "kassa24"
    else:
        kind = "web_generic"
    return {"url": s, "kind": kind, "title": host, "enabled": True}


def ensure_events_store(state_dict: dict) -> dict:
    """Гарантирует структуру хранилища событий внутри состояния бота."""
    hub = state_dict.setdefault("events_hub", {})
    if not hub.get("sources"):
        hub["sources"] = [dict(x) for x in DEFAULT_EVENT_SOURCES]
    hub.setdefault("items", {})  # {event_id: dict}
    hub.setdefault("seen_hashes", [])  # последние 1500 ключей дедупликации
    hub.setdefault("channel", "@Sevastopol_AI")
    hub.setdefault("auto_Digest_fri", True)
    hub.setdefault("last_scan_at", None)
    hub.setdefault("last_digest_week", None)
    return hub


def sweep_past_events(hub: dict, ref: datetime | None = None) -> int:
    """Помечает прошедшие ожидающие события как expired. Возвращает, сколько вычистил."""
    ref = ref or now_msk()
    cleaned = 0
    for ev in (hub.get("items") or {}).values():
        if ev.get("status") in ("pending", "bot_only", "scheduled") and is_past_event(ev, ref):
            ev["status"] = "expired"
            cleaned += 1
    return cleaned


def make_event_id(title: str, event_date: str) -> str:
    norm = re.sub(r"\s+", " ", (title or "").lower().strip())
    raw = f"{event_date}|{norm[:60]}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


# ────────────────────── отсечение прошедшего и обрезка пачки ──────────────────────

# Сколько дней назад ещё показываем событие (сегодняшние концерты вечером актуальны)
PAST_EVENT_GRACE_DAYS = 0


def _ev_date_obj(raw) -> date | None:
    """Дата события из любого формата строки. None — если дату не разобрать."""
    if raw is None:
        return None
    if isinstance(raw, (datetime,)):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    if not s or s.lower() in ("none", "nan", "nat", ""):
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s[:len(fmt) + 2].strip(), fmt).date()
        except ValueError:
            continue
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def is_past_event(ev: dict, ref: datetime | None = None) -> bool:
    """Событие уже прошло? Дату не разобрать — считаем актуальным (не выкидываем вслепую)."""
    ref = ref or now_msk()
    d = _ev_date_obj(ev.get("date"))
    if d is None:
        return False
    return d < ref.date() - timedelta(days=PAST_EVENT_GRACE_DAYS)


def split_fresh_and_past(events: list[dict], ref: datetime | None = None) -> tuple[list[dict], list[dict]]:
    """Делит пачку на (актуальные, прошедшие), сохраняя порядок."""
    ref = ref or now_msk()
    fresh, past = [], []
    for ev in events:
        (past if is_past_event(ev, ref) else fresh).append(ev)
    return fresh, past


def parse_ru_datetime(text: str, ref: datetime | None = None) -> tuple[str | None, str]:
    """Вытаскивает дату ГГГГ-ММ-ДД и время ЧЧ:ММ из русского текста анонса."""
    ref = ref or now_msk()
    low = (text or "").lower().replace("ё", "е")

    # Время начала ЧЧ:ММ (игнорируем длительность и годы)
    time_str = ""
    m_time = re.search(r"(?:в\s+|начало[:\s]+|\|\s*|[•·]\s*|\b)([01]?\d|2[0-3])[:.]([0-5]\d)\b", low)
    if m_time:
        hh = int(m_time.group(1))
        mm = int(m_time.group(2))
        if 7 <= hh <= 23:
            time_str = f"{hh:02d}:{mm:02d}"

    # 1) Числовой формат ДД.ММ.ГГГГ или ДД.ММ
    m_num = re.search(r"\b(0?[1-9]|[12]\d|3[01])\.(0?[1-9]|1[0-2])(?:\.(202\d))?\b", low)
    if m_num:
        dd = int(m_num.group(1))
        mo = int(m_num.group(2))
        yr = int(m_num.group(3)) if m_num.group(3) else ref.year
        try:
            cand = date(yr, mo, dd)
            if not m_num.group(3) and cand < ref.date() - timedelta(days=2):
                cand = date(yr + 1, mo, dd)
            return cand.strftime("%Y-%m-%d"), time_str or "19:00"
        except ValueError:
            pass

    # 2) Словесный месяц: «5 декабря», «04 января 2027», «1 | 8 декабря»
    m_word = re.search(
        r"\b([0-3]?\d)(?:\s*[|,и-]\s*[0-3]?\d)?\s+"
        r"(январ[яь]?|янв\.?|феврал[яь]?|фев\.?|март[а]?|мар\.?|апрел[яь]?|апр\.?|мая|май|"
        r"июн[яь]?|июл[яь]?|август[а]?|авг\.?|сентябр[яь]?|сент?\.?|октябр[яь]?|окт\.?|"
        r"ноябр[яь]?|нояб?\.?|декабр[яь]?|дек\.?)(?:\s+(202\d))?",
        low,
    )
    if m_word:
        dd = int(m_word.group(1))
        m_raw = m_word.group(2).rstrip(".")
        mo = None
        for prefix, num in RU_MONTHS.items():
            if m_raw.startswith(prefix):
                mo = num
                break
        if mo:
            yr = int(m_word.group(3)) if m_word.group(3) else ref.year
            try:
                cand = date(yr, mo, dd)
                if not m_word.group(3) and cand < ref.date() - timedelta(days=2):
                    cand = date(yr + 1, mo, dd)
                return cand.strftime("%Y-%m-%d"), time_str or "19:00"
            except ValueError:
                pass

    # 3) Относительные слова «завтра» / «сегодня» (для ручной пересылки)
    if "послезавтра" in low:
        return (ref.date() + timedelta(days=2)).strftime("%Y-%m-%d"), time_str or "19:00"
    if "завтра" in low:
        return (ref.date() + timedelta(days=1)).strftime("%Y-%m-%d"), time_str or "19:00"

    return None, time_str or "19:00"


def extract_price(text: str) -> str:
    m = re.search(r"(?:от\s+)?(\d[\d\s]{1,5})(?:\s*[–-]\s*\d[\d\s]{1,5})?\s*(?:₽|руб\.?|р\b)", text, flags=re.I)
    if m:
        return re.sub(r"\s+", " ", m.group(0)).strip()
    if "бесплатн" in (text or "").lower() or "вход свободный" in (text or "").lower():
        return "Вход свободный"
    return ""


def guess_category(title: str, desc: str = "") -> str:
    blob = f"{title} {desc}".lower()
    if any(w in blob for w in ("спектакл", "театр", "комедия", "драма", "мюзикл", "балет", "опера", "сказка")):
        return "Театр и сцена"
    if any(w in blob for w in ("концерт", "джаз", "оркестр", "симфон", "скрипк", "рок", "квартирник", "музык")):
        return "Концерты"
    if any(w in blob for w in ("дегустац", "вин", "ужин", "гастро", "шеф")):
        return "Гастро и вино"
    if any(w in blob for w in ("мастер-класс", "лекци", "воркшоп", "встреч", "клуб")):
        return "Мастер-классы и лекции"
    if any(w in blob for w in ("экскурс", "поход", "прогулк", "херсонес")):
        return "Экскурсии"
    if any(w in blob for w in ("детям", "детск", "утренник", "ёлка", "елка")):
        return "Детям"
    return "События"


def default_publish_at(event_date_str: str, event_time_str: str, ref: datetime | None = None) -> str:
    """Умный слот автопоста в канал: за 1–2 дня до события в вечерний прайм-тайм (19:00 МСК) или утром в день события."""
    ref = ref or now_msk()
    try:
        ev_d = datetime.strptime(event_date_str, "%Y-%m-%d").date()
    except ValueError:
        return (ref + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")

    days_ahead = (ev_d - ref.date()).days
    if days_ahead >= 3:
        pub_day = ev_d - timedelta(days=2)
        slot = datetime.combine(pub_day, datetime.strptime("19:00", "%H:%M").time())
    elif days_ahead >= 1:
        pub_day = ev_d - timedelta(days=1)
        slot = datetime.combine(pub_day, datetime.strptime("19:30", "%H:%M").time())
    else:
        slot = ref + timedelta(minutes=25)

    if slot <= ref + timedelta(minutes=10):
        slot = ref + timedelta(minutes=25)
    return slot.strftime("%Y-%m-%d %H:%M")


def parse_Event_from_forwarded(
    text: str,
    entities_urls: list[str] | None = None,
    photo_file_id: str = "",
) -> dict:
    """Разбирает любой пересланный пост или текст от админа в готовую карточку события."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    title = lines[0] if lines else "Событие в Севастополе"
    # Снимаем кричащие эмодзи-обёртки в заголовке
    title = re.sub(r"^[\W_]+", "", title).strip() or (lines[0] if lines else "Событие")
    if len(title) > 95:
        title = title[:92].rstrip() + "…"

    ev_date, ev_time = parse_ru_datetime(text)
    if not ev_date:
        ev_date = (now_msk().date() + timedelta(days=1)).strftime("%Y-%m-%d")

    place = "Севастополь"
    m_place = re.search(r"(?:📍|📌|где\s*[:—-])\s*([^\n]{3,80})", text or "", flags=re.I)
    if m_place:
        place = m_place.group(1).strip()

    urls = list(entities_urls or [])
    urls += re.findall(r"https?://[^\s<>()]+", text or "")
    buy_url = ""
    for u in urls:
        u_clean = u.rstrip(".,;!)")
        if any(dom in u_clean.lower() for dom in TICKET_DOMAINS):
            buy_url = u_clean
            break
    if not buy_url and urls:
        for u in urls:
            u_clean = u.rstrip(".,;!)")
            if "vk.com/afisha" not in u_clean and "max.ru/" not in u_clean:
                buy_url = u_clean
                break

    price = extract_price(text or "")
    body_lines = [ln for ln in lines[1:] if not ln.startswith("http")]
    desc = "\n".join(body_lines)[:420].strip()
    ev_id = make_event_id(title, ev_date)

    return {
        "id": ev_id,
        "title": title,
        "date": ev_date,
        "time": ev_time,
        "place": place,
        "price": price,
        "category": guess_category(title, desc),
        "description": desc,
        "photo": photo_file_id,
        "buy_url": buy_url,
        "source": "Ручное добавление",
        "status": "pending",  # pending | bot_only | scheduled | posted | rejected
        "publish_at": default_publish_at(ev_date, ev_time),
        "posted_at": None,
        "created_at": now_msk().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ────────────────────── ПАРСЕРЫ ИСТОЧНИКОВ ──────────────────────

def _http_get(url: str, timeout: int = 20) -> str:
    r = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"})
    r.raise_for_status()
    return r.text


def scrape_tg_channel_web(url: str, source_title: str = "") -> list[dict]:
    """Парсит публичную веб-ленту Telegram-канала https://t.me/s/<channel> без API-ключей юзербота."""
    html_doc = _http_get(url)
    soup = BeautifulSoup(html_doc, "html.parser")
    out: list[dict] = []
    ref = now_msk()

    for wrap in soup.select(".tgme_widget_message_wrap"):
        text_el = wrap.select_one(".tgme_widget_message_text")
        if not text_el:
            continue
        raw_text = text_el.get_text("\n", strip=True)
        low = raw_text.lower()
        if len(raw_text) < 40:
            continue
        if any(sw in low for sw in STOP_WORDS_GIVEAWAY):
            continue
        # Если канал общекрымский — фильтруем чужие города, когда Севастополь не упомянут
        if any(c in low for c in ("симферополь", "евпатори", "керч", "феодоси")) and "севастопол" not in low and "балаклав" not in low:
            continue

        ev_date, ev_time = parse_ru_datetime(raw_text, ref=ref)
        if not ev_date:
            continue
        try:
            if datetime.strptime(ev_date, "%Y-%m-%d").date() < ref.date():
                continue
        except ValueError:
            continue

        # Вытаскиваем фото из background-image превью поста
        photo_url = ""
        photo_el = wrap.select_one(".tgme_widget_message_photo_wrap")
        if photo_el and photo_el.get("style"):
            m_bg = re.search(r"url\(['\"]?(https?://[^'\")]+)['\"]?\)", photo_el["style"])
            if m_bg:
                photo_url = m_bg.group(1)

        links = [a.get("href", "") for a in text_el.select("a[href]")]
        post_link_el = wrap.select_one("a.tgme_widget_message_date")
        post_url = post_link_el["href"] if post_link_el and post_link_el.get("href") else url

        parsed = parse_Event_from_forwarded(raw_text, entities_urls=links, photo_file_id=photo_url)
        if not parsed["buy_url"]:
            parsed["buy_url"] = post_url
        parsed["source"] = source_title or url
        out.append(parsed)

    return out


def scrape_afishagoroda(url: str, source_title: str = "") -> list[dict]:
    """Парсит афишу Севастополя sev.afishagoroda.ru."""
    html_doc = _http_get(url)
    soup = BeautifulSoup(html_doc, "html.parser")
    out: list[dict] = []
    ref = now_msk()
    seen_hrefs: set[str] = set()

    for a in soup.select("a[href*='/events/']"):
        href = a.get("href", "")
        if not href or href.endswith("/events") or href.endswith("/events/"):
            continue
        full_url = urllib.parse.urljoin("https://sev.afishagoroda.ru", href)
        if full_url in seen_hrefs:
            continue
        title = a.get_text(" ", strip=True)
        if not title or len(title) < 3 or title.lower() in ("купить билеты", "подробнее", "вся афиша"):
            continue

        card = a.find_parent(["li", "article", "div"])
        blob = card.get_text(" ", strip=True) if card else title
        ev_date, ev_time = parse_ru_datetime(blob, ref=ref)
        if not ev_date:
            # Ищем заголовок секции дня выше
            prev_h = a.find_previous(["h2", "h3", "h4"])
            if prev_h:
                ev_date, _ = parse_ru_datetime(prev_h.get_text(" ", strip=True), ref=ref)
        if not ev_date:
            continue

        place = "Севастополь"
        if card:
            pl_a = card.select_one("a[href*='/places/']")
            if pl_a:
                place = pl_a.get_text(" ", strip=True) or place

        photo_url = ""
        if card:
            img = card.select_one("img")
            if img:
                src = img.get("data-src") or img.get("src") or ""
                if src and not src.endswith(".svg"):
                    photo_url = urllib.parse.urljoin(url, src)

        price = extract_price(blob)
        seen_hrefs.add(full_url)
        ev_id = make_event_id(title, ev_date)
        out.append(
            {
                "id": ev_id,
                "title": title,
                "date": ev_date,
                "time": ev_time,
                "place": place,
                "price": price,
                "category": guess_category(title, blob),
                "description": "",
                "photo": photo_url,
                "buy_url": full_url,
                "source": source_title or "Афиша Города",
                "status": "pending",
                "publish_at": default_publish_at(ev_date, ev_time, ref=ref),
                "posted_at": None,
                "created_at": ref.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return out


def scrape_quicktickets(url: str, source_title: str = "") -> list[dict]:
    """Парсит репертуар площадок Севастополя на QuickTickets (Театр Луначарского, СЦКиИ и др.)."""
    html_doc = _http_get(url)
    soup = BeautifulSoup(html_doc, "html.parser")
    out: list[dict] = []
    ref = now_msk()

    venue_h1 = soup.select_one("h1")
    venue_name = venue_h1.get_text(" ", strip=True) if venue_h1 else (source_title or "Севастополь")

    for h3 in soup.select("h3"):
        a_title = h3.select_one("a[href]")
        if not a_title:
            continue
        raw_title = a_title.get_text(" ", strip=True)
        title = re.sub(r"\s*\d{1,2}\+\s*$", "", raw_title).strip()
        if not title:
            continue

        block = h3.find_parent(["div", "li", "article"]) or h3.parent
        photo_url = ""
        if block:
            img = block.select_one("img[src]")
            if img and img.get("src"):
                photo_url = urllib.parse.urljoin(url, img["src"])

        # Сеансы лежат ссылками вида /s3913 с датой и временем
        session_links = block.select("a[href*='/s']") if block else []
        for s_a in session_links[:2]:
            s_txt = s_a.get_text(" ", strip=True)
            ev_date, ev_time = parse_ru_datetime(s_txt, ref=ref)
            if not ev_date:
                continue
            buy_url = urllib.parse.urljoin(url, s_a.get("href", ""))
            ev_id = make_event_id(title, ev_date)
            out.append(
                {
                    "id": ev_id,
                    "title": title,
                    "date": ev_date,
                    "time": ev_time,
                    "place": venue_name,
                    "price": "",
                    "category": guess_category(title, venue_name),
                    "description": "",
                    "photo": photo_url,
                    "buy_url": buy_url,
                    "source": source_title or "QuickTickets",
                    "status": "pending",
                    "publish_at": default_publish_at(ev_date, ev_time, ref=ref),
                    "posted_at": None,
                    "created_at": ref.strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
    return out


def scrape_kassa24(url: str, source_title: str = "") -> list[dict]:
    """Парсит концерты и спектакли Севастополя на sevastopol.kassa24.ru (пропуская рядовые киносеансы)."""
    html_doc = _http_get(url)
    soup = BeautifulSoup(html_doc, "html.parser")
    out: list[dict] = []
    ref = now_msk()
    seen: set[str] = set()

    for a in soup.select("a[href*='/event/']"):
        href = a.get("href", "")
        full_url = urllib.parse.urljoin("https://sevastopol.kassa24.ru", href)
        if full_url in seen:
            continue
        blob = a.get_text("\n", strip=True)
        if not blob or len(blob) < 10:
            continue
        low = blob.lower()
        if low.startswith(("кино ", "мультфильм ")):
            continue
        lines = [ln.strip() for ln in blob.splitlines() if ln.strip() and ln.strip().lower() not in ("купить", "без сервисного сбора")]
        if not lines:
            continue
        title = lines[0]
        ev_date, ev_time = parse_ru_datetime(blob, ref=ref)
        if not ev_date:
            continue

        place = "Севастополь"
        for ln in lines[1:]:
            if "севастополь" in ln.lower() and "/" not in ln:
                place = ln
                break

        photo_url = ""
        for img in a.select("img"):
            src = img.get("data-src") or img.get("src") or ""
            if src and "svg-load" not in src and "loader.gif" not in src and "sticker" not in src:
                photo_url = urllib.parse.urljoin("https://sevastopol.kassa24.ru", src)
                break

        price = extract_price(blob)
        seen.add(full_url)
        ev_id = make_event_id(title, ev_date)
        out.append(
            {
                "id": ev_id,
                "title": title,
                "date": ev_date,
                "time": ev_time,
                "place": place,
                "price": price,
                "category": guess_category(title, blob),
                "description": "",
                "photo": photo_url,
                "buy_url": full_url,
                "source": source_title or "Kassa24",
                "status": "pending",
                "publish_at": default_publish_at(ev_date, ev_time, ref=ref),
                "posted_at": None,
                "created_at": ref.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return out


def scrape_generic_web(url: str, source_title: str = "") -> list[dict]:
    """Универсальный парсер для любых добавленных сайтов (JSON-LD Event + OpenGraph)."""
    html_doc = _http_get(url)
    soup = BeautifulSoup(html_doc, "html.parser")
    out: list[dict] = []
    ref = now_msk()

    # OpenGraph карточка одиночного события
    og_title = soup.find("meta", property="og:title")
    og_desc = soup.find("meta", property="og:description")
    og_img = soup.find("meta", property="og:image")
    page_text = soup.get_text("\n", strip=True)[:4000]
    ev_date, ev_time = parse_ru_datetime(page_text, ref=ref)
    if og_title and og_title.get("content") and ev_date:
        title = og_title["content"].strip()
        desc = (og_desc.get("content") or "").strip() if og_desc else ""
        photo = (og_img.get("content") or "").strip() if og_img else ""
        out.append(
            {
                "id": make_event_id(title, ev_date),
                "title": title[:95],
                "date": ev_date,
                "time": ev_time,
                "place": "Севастополь",
                "price": extract_price(page_text),
                "category": guess_category(title, desc),
                "description": desc[:380],
                "photo": photo,
                "buy_url": url,
                "source": source_title or url,
                "status": "pending",
                "publish_at": default_publish_at(ev_date, ev_time, ref=ref),
                "posted_at": None,
                "created_at": ref.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return out


def scan_all_sources(hub: dict, max_new: int = 15) -> tuple[list[dict], list[str]]:
    """Проходит по всем включённым источникам, отсеивает дубли и возвращает новые кандидаты."""
    sources = hub.get("sources") or []
    items: dict = hub.setdefault("items", {})
    seen: list = hub.setdefault("seen_hashes", [])
    seen_set = set(seen) | set(items.keys())

    added: list[dict] = []
    errors: list[str] = []

    for src in sources:
        if not src.get("enabled", True):
            continue
        url = src.get("url", "")
        kind = src.get("kind", "web_generic")
        title = src.get("title", url)
        try:
            if kind == "tg_channel":
                found = scrape_tg_channel_web(url, title)
            elif kind == "afishagoroda":
                found = scrape_afishagoroda(url, title)
            elif kind == "quicktickets":
                found = scrape_quicktickets(url, title)
            elif kind == "kassa24":
                found = scrape_kassa24(url, title)
            else:
                found = scrape_generic_web(url, title)
        except Exception as e:
            errors.append(f"{title}: {type(e).__name__}")
            continue

        for ev in found:
            # Прошедшие даты не тащим в базу — это главный источник мусора в очереди
            if is_past_event(ev):
                continue
            ev_id = ev["id"]
            if ev_id in seen_set:
                continue
            seen_set.add(ev_id)
            seen.append(ev_id)
            items[ev_id] = ev
            added.append(ev)
            if len(added) >= max_new:
                break
        if len(added) >= max_new:
            break

    if len(seen) > 1500:
        del seen[:-1200]
    hub["last_scan_at"] = now_msk().strftime("%d.%m.%Y %H:%M")
    return added, errors


# ────────────────────── ФОРМАТИРОВАНИЕ ПОСТОВ И КАРУСЕЛИ ──────────────────────

def format_human_date(date_str: str, time_str: str = "") -> str:
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
        today = now_msk().date()
        if d == today:
            prefix = "Сегодня"
        elif d == today + timedelta(days=1):
            prefix = "Завтра"
        else:
            prefix = RU_WEEKDAYS[d.weekday()]
        base = f"{prefix}, {d.day} {RU_MONTH_GEN[d.month]}"
        return f"{base} · {time_str}" if time_str else base
    except ValueError:
        return f"{date_str} {time_str}".strip()


def build_channel_post(ev: dict, bot_username: str = "SevastopolAiBot") -> str:
    """Чистый журнальный пост для канала @Sevastopol_AI с реферальной меткой src_afisha."""
    esc = html.escape
    when = format_human_date(ev.get("date", ""), ev.get("time", ""))
    cat = ev.get("category") or "Событие"
    title = ev.get("title") or "Событие в Севастополе"
    place = ev.get("place") or "Севастополь"
    price = ev.get("price") or ""
    desc = (ev.get("description") or "").strip()

    lines = [
        f"🎭 <b>{esc(title)}</b>",
        "",
        f"📅 <b>Когда:</b> {esc(when)}",
        f"📍 <b>Где:</b> {esc(place)}",
    ]
    if price:
        lines.append(f"💳 <b>Вход:</b> {esc(price)}")
    lines.append(f"🏷 <b>Формат:</b> {esc(cat)}")

    if desc:
        short_desc = desc if len(desc) <= 450 else desc[:447].rstrip() + "…"
        lines += ["", esc(short_desc)]

    lines += [
        "",
        f"🧭 Все места рядом, еда до/после и городской паспорт — в гиде <a href=\"https://t.me/{bot_username}?start=src_afisha\">Sevastopol AI</a>",
    ]
    return "\n".join(lines)


def build_moderation_preview(ev: dict) -> str:
    """Карточка предпросмотра в личке владельца бота."""
    esc = html.escape
    when = format_human_date(ev.get("date", ""), ev.get("time", ""))
    status_map = {
        "pending": "⏳ Ждёт решения",
        "scheduled": f"⏰ В очереди канала на {ev.get('publish_at', '—')} МСК",
        "bot_only": "🤖 Опубликовано внутри бота",
        "posted": f"✅ Вышло в канале ({ev.get('posted_at', '')})",
        "rejected": "🗑 Скрыто",
    }
    st_label = status_map.get(ev.get("status", "pending"), ev.get("status", ""))
    lines = [
        f"📥 <b>Событие [{esc(ev.get('id', ''))}]</b> · {st_label}",
        f"<i>Источник: {esc(ev.get('source', '—'))}</i>",
        "",
        f"🎭 <b>{esc(ev.get('title', ''))}</b>",
        f"📅 {esc(when)}",
        f"📍 {esc(ev.get('place', 'Севастополь'))}",
    ]
    if ev.get("price"):
        lines.append(f"💳 {esc(ev['price'])}")
    if ev.get("buy_url"):
        lines.append(f"🎟 Билеты: {esc(ev['buy_url'])}")
    if ev.get("description"):
        d = ev["description"]
        lines += ["", esc(d[:280] + ("…" if len(d) > 280 else ""))]
    return "\n".join(lines)


def get_approved_upcoming_events(hub: dict, sheet_rows: list[dict] | None = None) -> list[dict]:
    """Объединяет одобренные события из парсера/бота и строки из Google-таблицы «События», отсекая прошедшие."""
    today_str = now_msk().strftime("%Y-%m-%d")
    merged: dict[str, dict] = {}

    for ev_id, ev in (hub.get("items") or {}).items():
        if ev.get("status") not in ("bot_only", "scheduled", "posted"):
            continue
        if str(ev.get("date", "")) < today_str:
            continue
        merged[ev_id] = dict(ev)

    for r in sheet_rows or []:
        name = str(r.get("Название") or "").strip()
        raw_d = str(r.get("Дата") or "").strip()
        if not name or not raw_d or name.lower() == "nan":
            continue
        ev_date, ev_time = parse_ru_datetime(raw_d)
        if not ev_date and len(raw_d) >= 10:
            ev_date = raw_d[:10]
        if not ev_date or ev_date < today_str:
            continue
        ev_id = make_event_id(name, ev_date)
        if ev_id in merged:
            continue
        merged[ev_id] = {
            "id": ev_id,
            "title": name,
            "date": ev_date,
            "time": ev_time,
            "place": str(r.get("Место") or "Севастополь").strip(),
            "price": "",
            "category": str(r.get("Категория") or guess_category(name)).strip(),
            "description": str(r.get("Описание") or "").strip(),
            "photo": str(r.get("Ссылка на афишу") or "").strip(),
            "buy_url": str(r.get("Купить") or "").strip(),
            "source": "Таблица",
            "status": "bot_only",
        }

    return sorted(merged.values(), key=lambda x: (x.get("date", "9999-99-99"), x.get("time", "99:99")))


def build_weekend_digest(events: list[dict], bot_username: str = "SevastopolAiBot") -> tuple[str, str]:
    """Готовит сразу 2 текста: пост-подборку для ТГ-канала @Sevastopol_AI и чистый текст без HTML для Instagram."""
    esc = html.escape
    top = events[:7]
    if not top:
        return "", ""

    tg_lines = [
        "🌊 <b>Куда сходить в Севастополе: главные события ближайших дней</b>",
        "",
    ]
    ig_lines = [
        "КУДА СХОДИТЬ В СЕВАСТОПОЛЕ — ГИД НА БЛИЖАЙШИЕ ДНИ 🌊",
        "Сохраняй подборку и пересылай тем, с кем пойдёшь:",
        "",
    ]
    nums = ["01", "02", "03", "04", "05", "06", "07"]
    for idx, ev in enumerate(top):
        when = format_human_date(ev.get("date", ""), ev.get("time", ""))
        title = ev.get("title", "")
        place = ev.get("place", "Севастополь")
        price = f" · {ev['price']}" if ev.get("price") else ""
        buy = ev.get("buy_url", "")

        line_tg = f"<b>{nums[idx]} / {esc(title)}</b>\n📅 {esc(when)} · 📍 {esc(place)}{esc(price)}"
        if buy and buy.startswith("http"):
            line_tg += f"\n🎟 <a href=\"{esc(buy)}\">Билеты и подробности</a>"
        tg_lines.append(line_tg)
        tg_lines.append("")

        ig_lines.append(f"{nums[idx]}. {title}")
        ig_lines.append(f"📍 {when} | {place}{price}")
        ig_lines.append("")

    tg_lines.append(
        f"🧭 Полная афиша с билетами + где поужинать рядом: <a href=\"https://t.me/{bot_username}?start=src_digest\">открыть @SevastopolAiBot</a>"
    )
    ig_lines.append("Билеты, карта лучших кофеен и секретных локаций рядом — в нашем Telegram-гиде @SevastopolAiBot (активная ссылка в шапке профиля).")
    ig_lines.append("#севастополь #афишасевастополь #кудасходитьсевастополь #крым #sevastopolai #citycode")

    return "\n".join(tg_lines), "\n".join(ig_lines)


def due_scheduled_events(hub: dict, ref: datetime | None = None) -> list[dict]:
    """Возвращает события со статусом scheduled, у которых наступило время публикации по МСК."""
    ref = ref or now_msk()
    now_str = ref.strftime("%Y-%m-%d %H:%M")
    today_str = ref.strftime("%Y-%m-%d")
    due = []
    for ev in (hub.get("items") or {}).values():
        if ev.get("status") != "scheduled":
            continue
        # Не постим случайно уже прошедшее событие
        if str(ev.get("date", "")) < today_str:
            ev["status"] = "expired"
            continue
        pub_at = str(ev.get("publish_at") or "")
        if pub_at and pub_at <= now_str:
            due.append(ev)
    return sorted(due, key=lambda x: x.get("publish_at", ""))


# ────────────────────── АВТОПЕРЕСЫЛКА ПОСТОВ В СВОЙ КАНАЛ ──────────────────────
# Это и есть «ExitParser»: бот раз в N минут обходит публичные веб-ленты
# каналов (t.me/s/…), забирает свежие посты и пересылает их в твой канал —
# целиком, с фото и кнопками, от имени бота. Юзербот не нужен: работаем
# только с тем, что канал сам показывает в вебе.

def fetch_channel_posts(url: str, limit: int = 5) -> list[dict]:
    """Свежие посты канала: текст, фото, ссылка на оригинал, id поста."""
    html_doc = _http_get(url)
    soup = BeautifulSoup(html_doc, "html.parser")
    posts: list[dict] = []
    for wrap in soup.select(".tgme_widget_message_wrap"):
        text_el = wrap.select_one(".tgme_widget_message_text")
        if not text_el:
            continue
        raw_text = text_el.get_text("\n", strip=True)
        if len(raw_text) < 20:
            continue
        post_link_el = wrap.select_one("a.tgme_widget_message_date")
        post_url = post_link_el["href"] if post_link_el and post_link_el.get("href") else ""
        post_id = post_url.rstrip("/").split("/")[-1] if post_url else ""
        if not post_id:
            continue
        photo_url = ""
        photo_el = wrap.select_one(".tgme_widget_message_photo_wrap")
        if photo_el and photo_el.get("style"):
            m_bg = re.search(r"url\(['\"]?(https?://[^'\")]+)['\"]?\)", photo_el["style"])
            if m_bg:
                photo_url = m_bg.group(1)
        if not photo_url:
            video_el = wrap.select_one(".tgme_widget_message_video_thumb")
            if video_el and video_el.get("style"):
                m_bg = re.search(r"url\(['\"]?(https?://[^'\")]+)['\"]?\)", video_el["style"])
                if m_bg:
                    photo_url = m_bg.group(1)
        when_el = wrap.select_one("time")
        published = ""
        if when_el and when_el.get("datetime"):
            published = when_el["datetime"][:16].replace("T", " ")
        posts.append({
            "id": post_id,
            "url": post_url,
            "text": raw_text,
            "photo": photo_url,
            "published": published,
            "links": [a.get("href", "") for a in text_el.select("a[href]")],
        })
    posts.sort(key=lambda p: p.get("published", ""))
    return posts[-limit:] if limit else posts


def collect_new_posts(hub: dict, per_channel: int = 3, max_total: int = 20) -> list[dict]:
    """Обходит каналы автопересылки и возвращает посты, которых ещё не было."""
    cfg = hub.setdefault("mirror", {}) or {}
    feed = cfg.setdefault("seen", [])
    seen = set(str(x) for x in feed)
    out: list[dict] = []
    for src in cfg.get("sources") or []:
        if not src.get("enabled", True):
            continue
        url = str(src.get("url", ""))
        if not url:
            continue
        try:
            posts = fetch_channel_posts(url, limit=per_channel)
        except Exception as e:
            cfg.setdefault("errors", []).append(f"{url}: {type(e).__name__}")
            del cfg["errors"][:-20]
            continue
        for p in posts:
            key = f"{src.get('title') or url}|{p['id']}"
            if key in seen:
                continue
            seen.add(key)
            p["channel"] = src.get("title") or url
            p["key"] = key
            out.append(p)
            if len(out) >= max_total:
                break
        if len(out) >= max_total:
            break
    return out


def mark_posts_seen(hub: dict, posts: list[dict]) -> None:
    cfg = hub.setdefault("mirror", {}) or {}
    feed = cfg.setdefault("seen", [])
    feed.extend(str(p.get("key")) for p in posts)
    if len(feed) > 3000:
        del feed[:-3000]
