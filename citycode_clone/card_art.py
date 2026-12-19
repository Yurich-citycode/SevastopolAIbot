# -*- coding: utf-8 -*-
"""Художественные карточки Севастополь AI.

Рисует «издательские» карточки мест, локаций, событий и обложки постов:
фото объекта сверху, бумажная панель с типографикой, акварельный пейзаж
Севастополя снизу. Текст берётся из таблицы, фото — из колонки «Ссылка на фото».

Публичный API:
    render_place_card(item, index, total, category) -> bytes | None
    render_event_card(event, index, total)           -> bytes | None
    render_cover(title, subtitle, kicker, facts)     -> bytes | None
    pick_plate(seed_text)                            -> путь к подложке

Все ошибки рендера гасятся и возвращают None, чтобы бот отправил
обычную текстовую карточку вместо падения.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import urllib.parse

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

# --------------------------------------------------------------------------
# Шрифты и подложки: ищем рядом с ботом, потом в /usr/share/fonts
# --------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

FONT_DIRS = [
    os.path.join(BASE_DIR, "assets", "fonts"),
    os.path.join(BASE_DIR, "fonts"),
    "/usr/share/fonts/truetype/manrope",
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype",
]

FONT_CANDIDATES = {
    "xl": ["manrope-extrabold.ttf", "Manrope-ExtraBold.ttf", "DejaVuSans-Bold.ttf"],
    "bold": ["manrope-bold.ttf", "Manrope-Bold.ttf", "DejaVuSans-Bold.ttf"],
    "med": ["manrope-medium.ttf", "Manrope-Medium.ttf", "DejaVuSans.ttf"],
    "light": ["manrope-light.ttf", "Manrope-Light.ttf", "DejaVuSans.ttf"],
    "mono": ["JetBrainsMono-Medium.ttf", "DejaVuSansMono.ttf"],
    "mono_b": ["JetBrainsMono-Bold.ttf", "DejaVuSansMono-Bold.ttf"],
}

PLATE_DIRS = [
    os.path.join(BASE_DIR, "assets", "plates"),
    os.path.join(BASE_DIR, "plates"),
    os.path.join(BASE_DIR, "docs"),
]

# --------------------------------------------------------------------------
# Палитра
# --------------------------------------------------------------------------
CREAM = (249, 243, 231)
INK = (38, 32, 27)
TERRA = (178, 82, 52)
SEA = (42, 100, 108)
DIM = (154, 134, 116)
BODY = (86, 74, 62)
HOURS = (126, 110, 94)

W, H = 1080, 1350

_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def _font_path(kind: str) -> str | None:
    for d in FONT_DIRS:
        for name in FONT_CANDIDATES.get(kind, []):
            p = os.path.join(d, name)
            if os.path.exists(p):
                return p
    return None


def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    """Шрифт из кэша; если ничего не нашли — встроенный bitmap."""
    key = (kind, size)
    if key in _font_cache:
        return _font_cache[key]
    path = _font_path(kind)
    try:
        f = ImageFont.truetype(path, size) if path else ImageFont.load_default(size)
    except Exception:
        f = ImageFont.load_default(size)
    _font_cache[key] = f
    return f


def fonts_ok() -> bool:
    """True, если нашлись нормальные TTF (карточки будут красивыми)."""
    return _font_path("xl") is not None


# --------------------------------------------------------------------------
# Геометрия и текст
# --------------------------------------------------------------------------
def _tw(d, text: str, f) -> int:
    try:
        return int(d.textbbox((0, 0), text, font=f)[2])
    except Exception:
        return len(text) * 10


def _wrap(d, text: str, f, maxw: int, limit: int = 99) -> list[str]:
    out, cur = [], ""
    for word in str(text).split():
        probe = (cur + " " + word).strip()
        if _tw(d, probe, f) <= maxw or not cur:
            cur = probe
        else:
            out.append(cur)
            cur = word
            if len(out) >= limit:
                break
    if cur and len(out) < limit:
        out.append(cur)
    return out


def _cover(img: Image.Image, w: int, h: int) -> Image.Image:
    sw, sh = img.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (w, h), CREAM)
    sc = max(w / sw, h / sh)
    img = img.resize((int(sw * sc + 0.5), int(sh * sc + 0.5)), Image.LANCZOS)
    x, y = (img.size[0] - w) // 2, (img.size[1] - h) // 2
    return img.crop((x, y, x + w, y + h))


def _vgrad(w: int, h: int, top: tuple, bottom: tuple) -> Image.Image:
    g = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dd = ImageDraw.Draw(g)
    for y in range(h):
        t = y / max(h - 1, 1)
        c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(4))
        dd.line([(0, y), (w, y)], fill=c)
    return g


def _paper(w: int, h: int) -> Image.Image:
    """Бумага с очень мягким зерном (зерно рисуется блоками 3px для скорости)."""
    card = Image.new("RGB", (w, h), CREAM)
    noise = Image.new("L", (w // 3 + 1, h // 3 + 1))
    px = noise.load()
    seed = 20261201
    for y in range(noise.size[1]):
        for x in range(noise.size[0]):
            seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
            px[x, y] = 238 + (seed >> 20) % 18
    noise = noise.resize((w, h), Image.BILINEAR).filter(ImageFilter.GaussianBlur(0.6))
    return Image.composite(Image.merge("RGB", (noise, noise, noise)), card, Image.new("L", (w, h), 20))


# --------------------------------------------------------------------------
# Подложки
# --------------------------------------------------------------------------
def _plate_files() -> list[str]:
    out: list[str] = []
    for d in PLATE_DIRS:
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if re.match(r"(art_plate|plate|city)[_-]?\w*\.(jpg|jpeg|png)$", name, re.I):
                p = os.path.join(d, name)
                if 40_000 < os.path.getsize(p) < 8_000_000:
                    out.append(p)
        if out:
            break
    return out


def pick_plate(seed_text: str = "") -> str | None:
    """Стабильно выбирает подложку по тексту (одно место — одна и та же)."""
    plates = _plate_files()
    if not plates:
        return None
    if not seed_text:
        return plates[0]
    idx = int(hashlib.md5(seed_text.encode("utf-8")).hexdigest()[:8], 16) % len(plates)
    return plates[idx]


def _load_plate(seed_text: str = "", w: int = W, h: int = 340,
                exclude: str | None = None) -> Image.Image | None:
    plates = _plate_files()
    if not plates:
        return None
    seed = str(seed_text or "").casefold()
    names = {os.path.basename(p).casefold(): p for p in plates}
    preferred = None
    if any(word in seed for word in ("где поесть", "еда", "кофе", "ресторан", "кафе", "пекар", "доставк")):
        preferred = names.get("city_dining_wide.jpg")
    elif any(word in seed for word in ("маршрут", "route", "прогул", "путь", "пеш")):
        preferred = names.get("city_routes_wide.jpg")
    elif any(word in seed for word in ("локац", "событ", "афиша", "места города")):
        preferred = names.get("city_landmark_wide.jpg")
    elif seed.strip() in ("севастополь", "главное меню", "городской гид"):
        preferred = names.get("plate_a.jpg")

    if preferred:
        path = preferred
    elif not seed_text:
        path = plates[0]
    else:
        idx = int(hashlib.md5(seed_text.encode("utf-8")).hexdigest()[:8], 16) % len(plates)
        if exclude and os.path.basename(plates[idx]) == os.path.basename(exclude) and len(plates) > 1:
            idx = (idx + 1) % len(plates)
        path = plates[idx]
    try:
        return _cover(Image.open(path).convert("RGB"), w, h)
    except Exception:
        return None


# --------------------------------------------------------------------------
# Утилиты данных
# --------------------------------------------------------------------------
_JUNK = re.compile(
    "["
    "\U0001F000-\U0001FAFF"      # эмодзи
    "\u2190-\u21FF"             # стрелки
    "\u2300-\u23FF"             # часы, тех. значки
    "\u2460-\u24FF"
    "\u25A0-\u25FF"             # геометрия
    "\u2600-\u27BF"             # символы, диингбаты
    "\uFE0F\u200D\u20E3"       # вариативные селекторы
    "]"
)


def _strip_junk(text: str) -> str:
    return _JUNK.sub("", str(text))


def _clean(value) -> str:
    if value is None:
        return ""
    s = _strip_junk(str(value)).replace("\r", " ").replace("\n", " ").strip()
    s = re.sub(r"\s+", " ", s)
    return s


def _short(value, limit: int) -> str:
    s = _clean(value)
    if len(s) <= limit:
        return s
    chunk = s[:limit]
    # стараемся закончить на предложении
    end = max(chunk.rfind(". "), chunk.rfind("! "), chunk.rfind("? "))
    if end >= limit * 0.55:
        return chunk[:end + 1]
    cut = chunk.rsplit(" ", 1)[0]
    return (cut or chunk).rstrip(" ,.;:—-") + "…"


def _first_line(value, limit: int = 46) -> str:
    if value is None:
        return ""
    for line in str(value).replace("\r", "\n").split("\n"):
        line = line.strip()
        if line:
            return _short(line, limit)
    return ""


def _norm_time(text: str) -> str:
    """«с 7:30 до 20:00» -> «7:30–20:00»."""
    t = _strip_junk(text)
    t = re.sub(r"\bс\s+", "", t, flags=re.I)
    t = re.sub(r"\s+до\s+", "–", t, flags=re.I)
    t = re.sub(r"\s*[–—-]\s*", "–", t)
    t = re.sub(r"(\d{1,2})\.(\d{2})", r"\1:\2", t)
    return re.sub(r"[^0-9А-Яа-яA-Za-z:–,\s]", "", t).strip()


def _extract_hours(raw) -> tuple[str, str]:
    """Из «Пн-Пт: с 7:30 до 20:00 / Сб-Вс: с 8:30 до 20:00» делает две строки."""
    src = str(raw or "").replace("\r", "\n")
    rows = [_norm_time(x) for x in re.split(r"\n+|\s{2,}|\s*[•|]\s*", src)]
    rows = [r for r in rows if r and re.search(r"\d", r)]
    if not rows:
        return "", ""
    shown = " · ".join(rows[:2])
    m = re.search(r"–\s*(\d{1,2}:\d{2})", shown)
    till = f"до {m.group(1)}" if m else ""
    return _short(shown, 46), till


def _is_open_now(raw) -> bool | None:
    """Грубая проверка «открыто сейчас» по первой строке графика."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone(timedelta(hours=3)))
    text = _clean(raw).lower()
    if not text:
        return None
    m = re.search(r"(\d{1,2})[:.](\d{2}).{0,12}?(\d{1,2})[:.](\d{2})", text)
    if not m:
        return None
    o_h, o_m, c_h, c_m = (int(x) for x in m.groups())
    minutes = now.hour * 60 + now.minute
    start, end = o_h * 60 + o_m, c_h * 60 + c_m
    if end <= start:
        return minutes >= start or minutes <= end
    return start <= minutes <= end


# --------------------------------------------------------------------------
# Главный рендер
# --------------------------------------------------------------------------
def _render(
    *,
    plate_seed: str,
    photo: Image.Image | None,
    brand_right: str,
    name: str,
    kicker: str,
    desc: str,
    line1: str,
    line2: str,
    facts: list[tuple[str, str]],
    badge: str,
    badge2: str,
    badge_color: tuple[int, int, int] = TERRA,
    highlight: int = 1,
) -> bytes:
    card = _paper(W, H)
    d = ImageDraw.Draw(card, "RGBA")

    f_title = font("xl", 90)
    f_kick = font("mono_b", 18)
    f_desc = font("light", 29)
    f_fact = font("xl", 42)
    f_line1 = font("bold", 44)
    f_line2 = font("light", 22)
    f_brand = font("bold", 26)
    f_brand_sub = font("light", 18)
    f_tag = font("mono", 16)

    ML, MR = 56, 56
    CW = W - ML - MR
    art_visible = 340

    title_lines = _wrap(d, name, f_title, CW, limit=2)
    desc_lines = _wrap(d, desc, f_desc, CW, limit=3)
    if not desc_lines:                       # без описания даём карточке дышать
        desc_lines = []

    # факты: если значение длинное (телефон) — мельче шрифт
    def _fact_font(v: str):
        v = str(v)
        if len(v) <= 8:
            return font("xl", 42)
        if len(v) <= 14:
            return font("xl", 30)
        return font("bold", 25)

    f_sizes = [_fact_font(v) for _, v in facts[:3]]
    facts_h = 104
    title_h = len(title_lines) * 96
    desc_h = len(desc_lines) * 40
    addr_h = 46 + 30 + 62

    y_addr = H - art_visible + 26 - addr_h
    y_facts = y_addr - facts_h - 18
    y_desc = y_facts - 20 - desc_h
    y_kick = y_desc - 92
    y_title = y_kick - title_h - 14

    # без фото верх карточки — арт-пейзаж, чтобы не было пустоты
    top_art_h = max(0, y_title - 26) if photo is None else 0

    bottom_path = pick_plate(plate_seed)

    # ---- верх: фото или арт-пейзаж ----
    if photo is None and top_art_h > 80:
        top_plate = _load_plate(plate_seed + "-top", W, top_art_h, exclude=bottom_path)
        if top_plate is not None:
            top_mask = Image.new("L", (W, top_art_h), 255)
            tmd = ImageDraw.Draw(top_mask)
            for y in range(top_art_h - 190, top_art_h):
                t = (y - (top_art_h - 190)) / 190.0
                tmd.line([(0, y), (W, y)], fill=int(255 * (1 - t ** 1.5)))
            card.paste(top_plate, (0, 0), top_mask)
            card.paste(Image.new("RGB", (W, 210), (40, 32, 24)),
                       (0, 0), _vgrad(W, 210, (34, 26, 20, 150), (34, 26, 20, 0)))

    if photo is not None:
        photo_h = max(320, y_title - 26)
        try:
            ph = _cover(photo.convert("RGB"), W, photo_h)
            ph = ImageEnhance.Color(ph).enhance(1.05)
            ph = ImageEnhance.Brightness(ph).enhance(1.02)
            mask = Image.new("L", (W, photo_h), 255)
            md = ImageDraw.Draw(mask)
            fade = min(150, photo_h // 3)
            for y in range(photo_h - fade, photo_h):
                t = (y - (photo_h - fade)) / fade
                md.line([(0, y), (W, y)], fill=int(255 * (1 - t ** 1.6)))
            card.paste(ph, (0, 0), mask)
        except Exception:
            photo_h = 0
    else:
        photo_h = 0

    # ---- арт-пейзаж снизу ----
    plate = _load_plate(plate_seed, W, art_visible)
    if plate is not None:
        band_y = H - art_visible
        band_mask = Image.new("L", (W, art_visible), 255)
        bmd = ImageDraw.Draw(band_mask)
        for y in range(art_visible):
            bmd.line([(0, y), (W, y)], fill=int(255 * min(1.0, (y / 190.0) ** 0.8)))
        card.paste(plate, (0, band_y), band_mask)
        veil = Image.new("RGBA", (W, art_visible), (0, 0, 0, 0))
        vd = ImageDraw.Draw(veil)
        for y in range(art_visible):
            a = int(255 * max(0.0, 1 - (y / 165.0) ** 0.6))
            vd.line([(0, y), (W, y)], fill=(CREAM[0], CREAM[1], CREAM[2], a))
        card.paste(Image.new("RGB", veil.size, CREAM), (0, band_y), veil.split()[3])

    d = ImageDraw.Draw(card, "RGBA")

    # ---- бренд ----
    on_photo = photo is not None or top_art_h > 80
    if photo is not None:
        card.paste(Image.new("RGB", (W, 200), (38, 30, 22)),
                   (0, 0), _vgrad(W, 200, (30, 24, 18, 140), (30, 24, 18, 0)))
        d = ImageDraw.Draw(card, "RGBA")
    brand_col = (255, 251, 244) if on_photo else INK
    brand_sub = (240, 228, 214) if on_photo else (150, 132, 116)
    d.ellipse([ML, 52, ML + 15, 67], fill=(250, 226, 204) if on_photo else TERRA)
    d.text((ML + 28, 42), "Севастополь AI", font=f_brand, fill=brand_col)
    d.text((ML + 30, 76), "путеводитель по Севастополю", font=f_brand_sub, fill=brand_sub)
    if brand_right:
        tag_w = _tw(d, brand_right, f_tag) + 34
        tag_x = W - MR - tag_w
        d.rounded_rectangle([tag_x, 46, tag_x + tag_w, 82], 18, fill=(249, 243, 231, 228))
        d.text((tag_x + 17, 56), brand_right, font=f_tag, fill=(120, 96, 78))

    # ---- заголовок ----
    yy = y_title
    for ln in title_lines:
        d.text((ML, yy), ln, font=f_title, fill=INK)
        yy += 96
    if kicker:
        d.text((ML + 2, y_kick), kicker, font=f_kick, fill=TERRA)
        d.line([(ML + 2, y_kick + 38), (ML + 2 + _tw(d, kicker, f_kick) + 20, y_kick + 38)],
               fill=(216, 190, 166), width=2)

    # ---- описание ----
    yy = y_desc
    for ln in desc_lines:
        d.text((ML, yy), ln, font=f_desc, fill=BODY)
        yy += 40

    # ---- факты ----
    if facts:
        d.line([(ML, y_facts - 16), (W - MR, y_facts - 16)], fill=(216, 192, 168), width=2)
        for i, (k, v) in enumerate(facts[:3]):
            x = ML + 2 + i * 336
            d.text((x, y_facts + 4), k, font=font("mono", 14), fill=DIM)
            d.text((x, y_facts + 26), v, font=f_sizes[i], fill=SEA if i == highlight else INK)

    # ---- адрес / время ----
    if line1:
        l1_font = f_line1 if _tw(d, line1, f_line1) <= W - 2 * MR - 210 else font("bold", 33)
        d.text((ML, y_addr), line1, font=l1_font, fill=INK)
    if line2:
        d.text((ML + 2, y_addr + 54), line2, font=f_line2, fill=HOURS)

    # ---- штамп ----
    if badge:
        bw = max(204, _tw(d, badge2, font("bold", 24)) + 46) if badge2 else 204
        bx = W - MR
        d.rounded_rectangle([bx - bw, y_addr - 8, bx, y_addr + 74], 26, fill=badge_color)
        d.text((bx - bw + 22, y_addr + 8), badge, font=font("mono_b", 14), fill=(255, 228, 216))
        if badge2:
            d.text((bx - bw + 22, y_addr + 28), badge2, font=font("bold", 24), fill=(255, 250, 244))

    # ---- подпись ----
    sig_w = _tw(d, "@SevastopolAiBot", font("mono", 16)) + 30
    d.rounded_rectangle([ML - 8, H - 58, ML - 8 + sig_w, H - 22], 14, fill=(30, 24, 18, 170))
    d.text((ML + 7, H - 46), "@SevastopolAiBot", font=font("mono", 16), fill=(255, 250, 242))

    buf = io.BytesIO()
    card.save(buf, format="JPEG", quality=90, optimize=True, progressive=True)
    return buf.getvalue()


# --------------------------------------------------------------------------
# Публичные рендеры
# --------------------------------------------------------------------------
def _photo_bytes(url: str, timeout: int = 8) -> Image.Image | None:
    """Качает фото из таблицы. Только http(s), без локальных путей."""
    url = _clean(url)
    if not url.lower().startswith(("http://", "https://")):
        return None
    if any(h in url for h in ("t.me/", "telegram.me/")):
        return None
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Referer": "https://yandex.ru/maps/",
    }
    raw = None
    try:
        import requests
        r = requests.get(url, timeout=timeout, headers=headers)
        if r.status_code == 200 and len(r.content) >= 2000:
            raw = r.content
    except Exception:
        raw = None
    if raw is None:
        # запасной путь: requests иногда не проходит строгий TLS, urllib умеет чаще
        try:
            import urllib.request
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                if resp.status == 200:
                    raw = resp.read()
        except Exception:
            raw = None
    if raw is None:
        return None
    try:
        img = Image.open(io.BytesIO(raw))
        if img.size[0] < 160 or img.size[1] < 160:
            return None
        return img.convert("RGB")
    except Exception:
        return None


def render_place_card(item: dict, category: str = "",
                      index: int = 0, total: int = 0,
                      distance_m: float | None = None) -> bytes | None:
    """Карточка заведения или локации из строки таблицы."""
    try:
        def pick(*keys, default=""):
            for k in keys:
                if k in item and _clean(item[k]):
                    return item[k]
            return default

        name = _short(pick("Название", default="Без названия"), 42)
        cat = _clean(category) or _clean(pick("Категория"))
        if cat.lower() in ("локации", "события", "маршруты"):
            cat = _clean(pick("Категория"))
        district = _clean(pick("Район"))
        addr = _short(pick("Адрес", "Ориентир"), 44)
        desc = _short(pick("Описание"), 150)
        hours_raw = pick("Время работы", "Часы работы", "График работы")
        hours, till = _extract_hours(hours_raw)

        kicker_parts = [p for p in (cat.upper(), district.upper()) if p]
        kicker = " · ".join(kicker_parts)
        if total:
            kicker = f"{kicker} · {index + 1}/{total}" if kicker else f"{index + 1}/{total}"

        # стопка фактов: что реально есть в строке
        facts: list[tuple[str, str]] = []
        orient = _short(pick("Ориентир"), 16)
        if cat and cat.lower() != "локации":
            facts.append(("КАТЕГОРИЯ", _short(cat, 14)))
        if district:
            facts.append(("РАЙОН", _short(district, 14)))
        if orient and orient.lower() not in (addr or "").lower():
            facts.append(("ГДЕ", orient))
        if distance_m:
            facts.append(("ОТ ВАС", f"{distance_m / 1000:.1f} км".replace(".", ",") if distance_m >= 1000
                          else f"{int(distance_m)} м"))
        if phone := _clean(pick("Телефон"))[:18]:
            facts.append(("ТЕЛЕФОН", phone))
        if not facts:
            facts = [("ГОРОД", "Севастополь"), ("КАТЕГОРИЯ", _short(cat or "место", 14))]
        facts = facts[:3]

        # штамп открыто/закрыто
        state = _is_open_now(hours_raw)
        if state is True:
            badge, badge2, bcol = "СЕЙЧАС", f"открыто {till}".strip(), TERRA
        elif state is False:
            badge, badge2, bcol = "СЕЙЧАС", "закрыто", (96, 88, 78)
        else:
            badge, badge2, bcol = "", "", TERRA

        # вторая строка под адресом: график, иначе подпись-район (без дублей)
        line2 = hours or ("" if district and district.lower() in (addr or "").lower() else district)

        photo = _photo_bytes(pick("Ссылка на фото", "Фото"))
        return _render(
            plate_seed=name,
            photo=photo,
            brand_right=f"МЕСТО {index + 1:03d}" if total else "МЕСТО",
            name=name,
            kicker=kicker,
            desc=desc,
            line1=addr or "Севастополь",
            line2=line2,
            facts=facts,
            badge=badge,
            badge2=badge2,
            badge_color=bcol,
        )
    except Exception:
        return None


def render_event_card(event: dict, index: int = 0, total: int = 0) -> bytes | None:
    """Карточка события из афиши."""
    try:
        def pick(*keys, default=""):
            for k in keys:
                if k in event and _clean(event[k]):
                    return event[k]
            return default

        name = _short(pick("Название", "title", default="Событие"), 40)
        place = _short(pick("Место", "place", default="Севастополь"), 42)
        date = _short(pick("Дата", "date"), 26)
        price = _short(pick("Цена", "price"), 14)
        desc = _short(pick("Описание", "description"), 150)

        kicker = " · ".join(p for p in ("АФИША", date.upper()) if p)
        if total:
            kicker += f" · {index + 1}/{total}"

        facts: list[tuple[str, str]] = []
        if date:
            facts.append(("КОГДА", date.split(" ")[0]))
        facts.append(("ЦЕНА", price or "уточняется"))
        if total:
            facts.append(("В АФИШЕ", f"{index + 1} из {total}"))

        photo = _photo_bytes(pick("Ссылка на афишу", "Фото", "image"))
        return _render(
            plate_seed=name,
            photo=photo,
            brand_right="АФИША",
            name=name,
            kicker=kicker,
            desc=desc,
            line1=place,
            line2=f"{date} · {price}" if price else date,
            facts=facts[:3],
            badge="СОБЫТИЕ",
            badge2=price or "сегодня",
            badge_color=SEA,
        )
    except Exception:
        return None


def render_banner(title: str, kicker: str = "ГОРОДСКОЙ ГИД",
                  plate_seed: str = "") -> bytes | None:
    """Небольшой горизонтальный баннер для Telegram-экранов и меню.

    Контент и действия остаются в исходном сообщении; баннер только задаёт
    визуальную иерархию и не дублирует/не заменяет текст сообщения.
    """
    try:
        w, h, art_h = 1080, 620, 430
        card = _paper(w, h)
        try:
            plate = _load_plate(plate_seed or title, w, art_h)
        except Exception:
            plate = None
        if plate is not None:
            card.paste(plate, (0, 0))
            # мягкий светлый переход к редакционной подписи
            grad = Image.new("RGBA", (w, 120), (0, 0, 0, 0))
            gd = ImageDraw.Draw(grad)
            for y in range(120):
                a = int(248 * (y / 119) ** 1.4)
                gd.line([(0, y), (w, y)], fill=(CREAM[0], CREAM[1], CREAM[2], a))
            card.paste(Image.new("RGB", (w, 120), CREAM), (0, art_h - 60), grad.split()[3])
        d = ImageDraw.Draw(card)
        # компактная марка поверх фото
        d.rounded_rectangle([54, 44, 470, 98], radius=27, fill=(17, 19, 21))
        d.ellipse([75, 63, 91, 79], fill=(244, 123, 53))
        d.text((108, 56), "CITY CODE  /  SEVASTOPOL", font=font("mono_b", 19), fill=(245, 243, 237))
        # типографская нижняя плашка
        d.line([(58, 466), (w - 58, 466)], fill=(196, 184, 166), width=2)
        d.text((58, 486), _short(kicker.upper(), 54), font=font("mono_b", 18), fill=TERRA)
        title_font = font("xl", 62 if len(title) < 18 else 50)
        lines = _wrap(d, title, title_font, w - 120, limit=1)
        d.text((58, 520), lines[0] if lines else title, font=title_font, fill=INK)
        buf = io.BytesIO()
        card.save(buf, format="JPEG", quality=88, optimize=True, progressive=True)
        return buf.getvalue()
    except Exception:
        return None


def render_widget_card(title: str, kicker: str, rows: list[tuple[str, str]],
                       plate_seed: str = "") -> bytes | None:
    """Информационная Telegram-карточка: hero + компактные пары данных.

    Статичная графика оформляет только данные, переданные вызывающим кодом;
    интерактивность остаётся у inline-кнопок Telegram под сообщением.
    """
    try:
        w, h, art_h = 1080, 1120, 470
        card = _paper(w, h)
        try:
            plate = _load_plate(plate_seed or title, w, art_h)
        except Exception:
            plate = None
        if plate is not None:
            card.paste(plate, (0, 0))
            # Тёмная плашка бренда поверх фото
            d0 = ImageDraw.Draw(card)
            d0.rounded_rectangle([52, 42, 500, 104], radius=31, fill=(17, 19, 21))
            d0.ellipse([76, 65, 94, 83], fill=(244, 123, 53))
            d0.text((112, 57), "CITY CODE  /  SEVASTOPOL", font=font("mono_b", 21), fill=(245, 243, 237))
        d = ImageDraw.Draw(card)
        d.line([(58, 500), (w - 58, 500)], fill=(196, 184, 166), width=2)
        d.text((58, 524), _short(kicker.upper(), 58), font=font("mono_b", 19), fill=TERRA)
        title_font = font("xl", 62 if len(title) < 20 else 50)
        title_lines = _wrap(d, title, title_font, w - 116, limit=1)
        d.text((58, 565), title_lines[0] if title_lines else title, font=title_font, fill=INK)
        y = 690
        for label, value in rows[:3]:
            d.line([(58, y), (w - 58, y)], fill=(221, 212, 199), width=2)
            d.text((66, y + 24), _short(str(label).upper(), 22), font=font("mono_b", 18), fill=DIM)
            value_font = font("bold", 28 if len(str(value)) < 34 else 23)
            wrapped = _wrap(d, str(value), value_font, w - 470, limit=2)
            for line_no, line in enumerate(wrapped):
                d.text((390, y + 20 + line_no * 37), line, font=value_font, fill=INK)
            y += 116
        d.line([(58, y), (w - 58, y)], fill=(221, 212, 199), width=2)
        d.text((58, h - 55), "@SevastopolAiBot  ·  Севастополь", font=font("mono", 16), fill=DIM)
        buf = io.BytesIO()
        card.save(buf, format="JPEG", quality=88, optimize=True, progressive=True)
        return buf.getvalue()
    except Exception:
        return None


def render_cover(title: str, subtitle: str = "", kicker: str = "",
                 facts: list[tuple[str, str]] | None = None,
                 plate_seed: str = "") -> bytes | None:
    """Обложка поста для канала: арт-пейзаж + крупный заголовок."""
    try:
        art_h = 820
        card = _paper(W, H)
        plate = _load_plate(plate_seed or title, W, art_h)
        if plate is not None:
            card.paste(plate, (0, 0))
            grad = Image.new("RGBA", (W, 240), (0, 0, 0, 0))
            gd = ImageDraw.Draw(grad)
            for i in range(240):
                a = int(255 * (i / 240.0) ** 1.3)
                gd.line([(0, i), (W, i)], fill=(CREAM[0], CREAM[1], CREAM[2], a))
            card.paste(Image.new("RGB", (W, 240), CREAM), (0, art_h - 240), grad.split()[3])
            card.paste(Image.new("RGB", (W, 250), (40, 32, 24)),
                       (0, 0), _vgrad(W, 250, (34, 26, 20, 105), (34, 26, 20, 0)))

        d = ImageDraw.Draw(card, "RGBA")
        d.ellipse([56, 52, 71, 67], fill=(250, 226, 204))
        d.text((84, 42), "Севастополь AI", font=font("bold", 26), fill=(255, 251, 244))
        d.text((86, 76), "гид по городу", font=font("light", 18), fill=(240, 228, 214))

        if kicker:
            fk = font("mono_b", 19)
            kw = _tw(d, kicker, fk) + 52
            kx = max(56, (W - kw) // 2)
            d.rounded_rectangle([kx, 236, kx + kw, 284], 24, fill=(249, 243, 231, 240))
            d.text((kx + 26, 248), kicker, font=fk, fill=TERRA)

        y = art_h - 118
        f_t = font("xl", 84)
        for ln in _wrap(d, title, f_t, W - 112, limit=3):
            d.text((56, y), ln, font=f_t, fill=INK)
            y += 90
        y += 6
        for ln in _wrap(d, subtitle, font("light", 30), W - 130, limit=3):
            d.text((58, y), ln, font=font("light", 30), fill=BODY)
            y += 41

        if facts:
            d.line([(56, H - 168), (W - 56, H - 168)], fill=(216, 190, 166), width=2)
            for i, (k, v) in enumerate(facts[:3]):
                x = 58 + i * 336
                d.text((x, H - 144), k, font=font("mono", 14), fill=DIM)
                d.text((x, H - 122), v, font=font("xl", 36), fill=SEA if i == 1 else INK)

        d.text((56, H - 46), "@SevastopolAiBot · Севастополь", font=font("mono", 15), fill=(158, 136, 116))
        buf = io.BytesIO()
        card.save(buf, format="JPEG", quality=90, optimize=True, progressive=True)
        return buf.getvalue()
    except Exception:
        return None


if __name__ == "__main__":  # быстрая локальная проверка
    plates = _plate_files()
    print("шрифты найдены:", fonts_ok())
    print("подложки:", plates)
    demo = {
        "Название": "Кофе в Окнах",
        "Категория": "Кофе",
        "Район": "Центр",
        "Адрес": "ул. Пушкина, 4",
        "Описание": "Кофе с качеством, которое чувствуется в каждой чашке. Уникальные лоты со всего мира.",
        "Время работы": "⌚️Пн-Пт: с 7:30 до 20:00\nСб-Вс: с 8:30 до 20:00",
        "Телефон": "+7 (979) 054-14-95",
    }
    data = render_place_card(demo, "Кофе", 0, 146, 1200)
    if data:
        open("card_demo.jpg", "wb").write(data)
        print("демо-карточка:", len(data), "байт -> card_demo.jpg")
    else:
        print("рендер не удался")
