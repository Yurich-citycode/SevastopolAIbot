# -*- coding: utf-8 -*-
"""CITY CODE 2.0 — коммерческий контур.

Три независимых учёта, которые не смешиваются никогда:

    1. XP           — городская активность (живёт в sevastopolaibot.py, здесь только читаем)
    2. Customer Rewards — баллы/купоны покупателю от партнёра (баллы, НЕ рубли)
    3. Creator Earnings — деньги блогеру (рубли, Decimal)

Деньги считаются только в Decimal. float в расчётах запрещён: 5000 * 0.1 в float
даёт 500.00000000000006, и за год набегает расхождение с бухгалтерией.

Модуль не знает про Telegram и не пишет в Google Sheets. Всё состояние —
обычный dict, который бот кладёт в свой JSON. Так коммерческий контур можно
тестировать без сети и без токена.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

# ────────────────────── константы ──────────────────────

CENT = Decimal("0.01")
HUNDRED = Decimal("100")

PARTNER_STATUSES = ("lead", "negotiation", "active", "paused", "inactive")
TXN_STATUSES = ("pending", "confirmed", "rejected", "reversed")
PAYOUT_STATUSES = ("accrued", "approved", "paid", "cancelled")

# Доли Growth Pool. Сумма обязана быть ровно 100.
SPLIT_KEYS = ("blogger", "citycode", "customer", "reserve")
SPLIT_LABELS = {
    "blogger": "Блогер",
    "citycode": "CITY CODE",
    "customer": "Покупатель",
    "reserve": "Резерв кампании",
}

# Механики вознаграждения клиенту. Партнёр выбирает ОДНУ, не все сразу.
REWARD_TYPES = ("discount_before", "points_after", "coupon_next", "gift", "offer")
REWARD_LABELS = {
    "discount_before": "Скидка до оплаты",
    "points_after": "Баллы после покупки",
    "coupon_next": "Купон на следующую покупку",
    "gift": "Подарок",
    "offer": "Специальное предложение",
}

# Типы записей в журнале Wallet. Префикс cc_ — чтобы не путать с XP-логами.
LEDGER_TYPES = (
    "cc_blogger_accrual",     # начислено блогеру (рубли)
    "cc_blogger_reversal",    # отмена начисления
    "cc_customer_points",     # баллы покупателю
    "cc_customer_reversal",   # отмена баллов
    "cc_citycode_accrual",    # доля CITY CODE
    "cc_reserve_accrual",     # резерв кампании
    "cc_payout",              # выплата блогеру
)

MAX_POINTS_CAP_DEFAULT = 100000


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _d(value) -> Decimal:
    """Любое число → Decimal без сюрпризов float."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        # str() обязателен: Decimal(0.1) даст 0.1000000000000000055511151231257827
        return Decimal(str(value))
    try:
        return Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, AttributeError, ValueError):
        return Decimal("0")


def money(value) -> Decimal:
    """Округление до копеек по правилам бухгалтерии (половина вверх)."""
    return _d(value).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt_money(value) -> str:
    """5 000 ₽ — для сообщений в Telegram."""
    amount = money(value)
    whole = int(amount)
    text = f"{whole:,}".replace(",", " ")
    kop = abs(amount - whole) * 100
    if kop >= 1:
        return f"{text},{int(kop):02d} ₽"
    return f"{text} ₽"


class SplitError(ValueError):
    """Доли Growth Pool не сходятся в 100%."""


# ────────────────────── конфигурация партнёра ──────────────────────

def default_split() -> dict:
    """Тестовая раскладка из ТЗ: 50 / 25 / 15 / 10."""
    return {"blogger": 50, "citycode": 25, "customer": 15, "reserve": 10}


def validate_split(split: dict) -> dict:
    """Проверяет, что доли — числа ≥ 0 и в сумме ровно 100.

    Возвращает нормализованный словарь. Бросает SplitError, если не 100.
    Именно здесь запрещаем сохранять кривую конфигурацию.
    """
    clean: dict[str, Decimal] = {}
    for key in SPLIT_KEYS:
        raw = split.get(key, 0)
        value = _d(raw)
        if value < 0:
            raise SplitError(f"Доля «{SPLIT_LABELS[key]}» не может быть отрицательной")
        if value > 100:
            raise SplitError(f"Доля «{SPLIT_LABELS[key]}» больше 100%")
        clean[key] = value
    total = sum(clean.values())
    if total != HUNDRED:
        raise SplitError(f"Сумма долей {total}%, а должна быть 100%")
    return {k: float(v) for k, v in clean.items()}


def validate_budget_percent(value) -> float:
    pct = _d(value)
    if pct < 0 or pct > 100:
        raise SplitError("Процент коммерческого бюджета должен быть от 0 до 100")
    return float(pct)


# ────────────────────── ID ──────────────────────

def make_id(prefix: str, seed: str = "") -> str:
    """Короткий читаемый ID: PT-7f3a91, BL-2c88de. seed делает его повторяемым."""
    if seed:
        digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:6]
    else:
        digest = uuid.uuid4().hex[:6]
    return f"{prefix}-{digest}"


def make_txn_id(partner_id: str, passport_id: str, amount, when: str = "") -> str:
    """Transaction ID из содержимого покупки.

    Один и тот же чек, отправленный дважды, даёт тот же ID — и второе
    начисление физически невозможно. Это и есть защита от дублей.
    """
    raw = f"{partner_id}|{passport_id}|{money(amount)}|{when}"
    return "TX-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


# ────────────────────── хранилище ──────────────────────

def empty_state() -> dict:
    """Пустой коммерческий контур. Кладётся в bot_state под ключом citycode."""
    return {
        "version": 1,
        "partners": {},      # {partner_id: {...}}
        "bloggers": {},      # {blogger_id: {...}}
        "attribution": {},   # {telegram_id(str): {...}}
        "promo": {},         # {code: blogger_id}
        "transactions": {},  # {txn_id: {...}}
        "ledger": [],        # журнал операций (единственный источник балансов)
        "payouts": {},       # {payout_id: {...}}
        "audit": [],         # журнал изменений условий
        "counter": {},       # счётчики для читаемых номеров
    }


def ensure_state(citycode: dict | None) -> dict:
    """Дополняет старый state недостающими ключами, ничего не теряя."""
    base = empty_state()
    if not isinstance(citycode, dict):
        return base
    for key, value in base.items():
        if key not in citycode:
            citycode[key] = value
    return citycode


def audit(citycode: dict, actor_id, action: str, target: str = "", details: str = "") -> dict:
    """Изменения коммерческих условий обязаны попадать в журнал."""
    entry = {
        "ts": now_iso(),
        "actor": str(actor_id),
        "action": action,
        "target": target,
        "details": details,
    }
    citycode.setdefault("audit", []).append(entry)
    if len(citycode["audit"]) > 2000:
        del citycode["audit"][:-1500]
    return entry


# ────────────────────── партнёры ──────────────────────

def create_partner(citycode: dict, *, title: str, category: str = "", contact: str = "",
                   budget_percent=10, split: dict | None = None,
                   reward_type: str = "points_after",
                   rubles_per_point=1, actor_id: str = "system") -> dict:
    """Новый партнёр. Доли проверяются сразу — кривой конфиг не сохранится."""
    title = (title or "").strip()
    if not title:
        raise ValueError("Название партнёра пустое")
    if reward_type not in REWARD_TYPES:
        raise ValueError(f"Неизвестная механика вознаграждения: {reward_type}")

    split_clean = validate_split(split or default_split())
    budget = validate_budget_percent(budget_percent)

    partner_id = make_id("PT", seed=f"{title}|{now_iso()}")
    partner = {
        "partner_id": partner_id,
        "title": title,
        "category": (category or "").strip(),
        "contact": (contact or "").strip(),
        "status": "active",           # новый партнёр сразу активен — тестовый режим
        "budget_percent": budget,     # % от чека, который идёт в Growth Pool
        "split": split_clean,
        "reward_type": reward_type,
        "rubles_per_point": float(rubles_per_point) if rubles_per_point else 1.0,
        "points_budget": 0,           # сколько баллов выдано клиентам
        "created_at": now_iso(),
        "program_start": now_iso(),
        "program_end": None,
        "points": [],                 # точки партнёра
        "notes": "",
    }
    citycode["partners"][partner_id] = partner
    audit(citycode, actor_id, "partner_created", partner_id, title)
    return partner


def set_partner_status(citycode: dict, partner_id: str, status: str, actor_id: str = "system") -> dict:
    if status not in PARTNER_STATUSES:
        raise ValueError(f"Неизвестный статус: {status}")
    partner = citycode["partners"].get(partner_id)
    if not partner:
        raise KeyError(partner_id)
    old = partner.get("status")
    partner["status"] = status
    if status == "inactive" and not partner.get("program_end"):
        partner["program_end"] = now_iso()
    audit(citycode, actor_id, "partner_status", partner_id, f"{old} → {status}")
    return partner


def update_partner_terms(citycode: dict, partner_id: str, *, budget_percent=None,
                         split: dict | None = None, reward_type: str | None = None,
                         actor_id: str = "system") -> dict:
    """Смена коммерческих условий. Любая правка — в журнал аудита."""
    partner = citycode["partners"].get(partner_id)
    if not partner:
        raise KeyError(partner_id)
    changes = []
    if budget_percent is not None:
        new_budget = validate_budget_percent(budget_percent)
        changes.append(f"бюджет {partner['budget_percent']}% → {new_budget}%")
        partner["budget_percent"] = new_budget
    if split is not None:
        new_split = validate_split(split)
        changes.append(f"доли {partner['split']} → {new_split}")
        partner["split"] = new_split
    if reward_type is not None:
        if reward_type not in REWARD_TYPES:
            raise ValueError(f"Неизвестная механика: {reward_type}")
        changes.append(f"вознаграждение {partner['reward_type']} → {reward_type}")
        partner["reward_type"] = reward_type
    if changes:
        audit(citycode, actor_id, "partner_terms", partner_id, "; ".join(changes))
    return partner


def partner_active(partner: dict) -> bool:
    """Программа действует: статус active и не истёк срок."""
    if not partner or partner.get("status") != "active":
        return False
    end = partner.get("program_end")
    if end:
        try:
            if datetime.fromisoformat(end) < datetime.now(timezone.utc):
                return False
        except ValueError:
            pass
    return True


# ────────────────────── блогеры ──────────────────────

def create_blogger(citycode: dict, *, name: str, telegram_id: str = "",
                   percent=None, actor_id: str = "system") -> dict:
    """Профиль блогера. percent=None → берём долю blogger из партнёрской схемы."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Имя блогера пустое")
    blogger_id = make_id("BL", seed=f"{name}|{now_iso()}")
    code = "cc" + hashlib.sha1(blogger_id.encode()).hexdigest()[:6]

    blogger = {
        "blogger_id": blogger_id,
        "name": name,
        "telegram_id": str(telegram_id or ""),
        "percent": None if percent is None else float(validate_budget_percent(percent)),
        "code": code,
        "status": "active",
        "created_at": now_iso(),
        "min_payout": 1000,   # ниже — не выплачиваем, копится
    }
    citycode["bloggers"][blogger_id] = blogger
    citycode["promo"][code] = blogger_id
    audit(citycode, actor_id, "blogger_created", blogger_id, f"{name} / {code}")
    return blogger


def blogger_by_code(citycode: dict, code: str) -> dict | None:
    code = (code or "").strip().lower()
    blogger_id = citycode.get("promo", {}).get(code)
    return citycode["bloggers"].get(blogger_id) if blogger_id else None


def blogger_link(blogger: dict, bot_username: str = "SevastopolAIBot") -> str:
    return f"https://t.me/{bot_username}?start={blogger['code']}"


# ────────────────────── атрибуция ──────────────────────

def attach_source(citycode: dict, telegram_id, passport_id: str, blogger: dict,
                  *, is_new_user: bool) -> dict:
    """Закрепляет источник привлечения. Один раз и навсегда.

    Правила:
      • существующий пользователь не становится рефералом;
      • повторный переход не перезаписывает источник;
      • самореферал запрещён.
    Возвращает {ok, reason, attribution}.
    """
    tid = str(telegram_id)
    existing = citycode["attribution"].get(tid)

    if existing:
        return {"ok": False, "reason": "already_attached", "attribution": existing}

    if not is_new_user:
        return {"ok": False, "reason": "not_new_user", "attribution": None}

    if blogger.get("telegram_id") and str(blogger["telegram_id"]) == tid:
        return {"ok": False, "reason": "self_referral", "attribution": None}

    record = {
        "telegram_id": tid,
        "passport_id": passport_id,
        "blogger_id": blogger["blogger_id"],
        "code": blogger["code"],
        "attached_at": now_iso(),
        "status": "attached",
    }
    citycode["attribution"][tid] = record
    audit(citycode, tid, "attribution_attached", blogger["blogger_id"], passport_id)
    return {"ok": True, "reason": "attached", "attribution": record}


def attribution_of(citycode: dict, telegram_id) -> dict | None:
    return citycode["attribution"].get(str(telegram_id))


def reassign_source(citycode: dict, telegram_id, blogger_id: str, actor_id: str) -> dict:
    """Админская правка источника. Пишется в аудит — иначе будет соблазн тихо менять."""
    record = citycode["attribution"].get(str(telegram_id))
    if not record:
        raise KeyError("У пользователя нет прикреплённого источника")
    blogger = citycode["bloggers"].get(blogger_id)
    if not blogger:
        raise KeyError("Блогер не найден")
    old = record["blogger_id"]
    record["blogger_id"] = blogger_id
    record["code"] = blogger["code"]
    record["reassigned_at"] = now_iso()
    audit(citycode, actor_id, "attribution_reassigned", str(telegram_id), f"{old} → {blogger_id}")
    return record


# ────────────────────── Growth Pool ──────────────────────

def calculate_pool(partner: dict, amount, *, blogger_percent=None) -> dict:
    """Разбивает чек на Growth Pool по схеме партнёра.

    Никаких зашитых процентов: всё берётся из partner['split'] и budget_percent.
    Нулевая доля = направление отключено, деньги остаются нераспределёнными.
    """
    amount = money(amount)
    budget_percent = _d(partner.get("budget_percent", 0))
    pool = money(amount * budget_percent / HUNDRED)

    split = partner.get("split") or default_split()
    parts: dict[str, Decimal] = {}
    for key in SPLIT_KEYS:
        share = _d(split.get(key, 0))
        parts[key] = money(pool * share / HUNDRED)

    # переопределение процента блогера на конкретную покупку
    if blogger_percent is not None:
        new_blogger = money(pool * _d(blogger_percent) / HUNDRED)
        diff = new_blogger - parts["blogger"]
        parts["blogger"] = new_blogger
        parts["reserve"] = money(parts["reserve"] - diff)

    distributed = sum(parts.values())
    undistributed = money(pool - distributed)
    return {
        "amount": amount,
        "budget_percent": float(budget_percent),
        "pool": pool,
        "parts": parts,
        "distributed": distributed,
        "undistributed": undistributed,
    }


# ────────────────────── транзакции ──────────────────────

def register_purchase(citycode: dict, *, partner_id: str, passport_id: str, amount,
                      txn_id: str = "", when: str = "", source: str = "manual",
                      actor_id: str = "system") -> dict:
    """Регистрирует покупку в статусе pending. Ничего не начисляет.

    Повторный тот же txn_id возвращает существующую запись — не создаёт новую.
    """
    partner = citycode["partners"].get(partner_id)
    if not partner:
        raise KeyError(f"Партнёр {partner_id} не найден")

    amount = money(amount)
    if amount <= 0:
        raise ValueError("Сумма покупки должна быть больше нуля")

    if not txn_id:
        txn_id = make_txn_id(partner_id, passport_id, amount, when or "")

    existing = citycode["transactions"].get(txn_id)
    if existing:
        return {"ok": False, "reason": "duplicate", "transaction": existing}

    txn = {
        "txn_id": txn_id,
        "partner_id": partner_id,
        "passport_id": str(passport_id),
        "amount": str(amount),
        "status": "pending",
        "created_at": when or now_iso(),
        "confirmed_at": None,
        "reversed_at": None,
        "source": source,
        "ledger_ids": [],
        "calc": None,
    }
    citycode["transactions"][txn_id] = txn
    audit(citycode, actor_id, "txn_created", txn_id, f"{partner_id} {fmt_money(amount)}")
    return {"ok": True, "reason": "created", "transaction": txn}


def _ledger_add(citycode: dict, *, kind: str, amount: Decimal, owner: str,
                partner_id: str, txn_id: str, comment: str = "",
                status: str = "accrued") -> dict:
    """Единственный способ создать движение. ID детерминированный — идемпотентность.

    Баллы и рубли НЕЛЬЗЯ округлять одинаково: 75 баллов, прогнанные через
    money(), превращаются в 1.00 (75 копеек). Для баллов — целые.
    """
    is_points = kind in ("cc_customer_points", "cc_customer_reversal")
    if is_points:
        amount = _d(amount).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    else:
        amount = money(amount)

    entry_id = "LG-" + hashlib.sha1(
        f"{kind}|{owner}|{txn_id}|{amount}".encode("utf-8")
    ).hexdigest()[:12]

    for existing in citycode["ledger"]:
        if existing["id"] == entry_id:
            return existing

    entry = {
        "id": entry_id,
        "kind": kind,
        "amount": str(amount),
        "owner": str(owner),
        "partner_id": partner_id,
        "txn_id": txn_id,
        "ts": now_iso(),
        "status": status,
        "comment": comment,
    }
    citycode["ledger"].append(entry)
    return entry


def confirm_purchase(citycode: dict, txn_id: str, actor_id: str = "system") -> dict:
    """Подтверждает покупку и начисляет всё по схеме партнёра. Идемпотентно."""
    txn = citycode["transactions"].get(txn_id)
    if not txn:
        raise KeyError(f"Транзакция {txn_id} не найдена")

    if txn["status"] == "confirmed":
        return {"ok": False, "reason": "already_confirmed", "transaction": txn}
    if txn["status"] in ("rejected", "reversed"):
        return {"ok": False, "reason": f"status_{txn['status']}", "transaction": txn}

    partner = citycode["partners"].get(txn["partner_id"])
    if not partner_active(partner):
        txn["status"] = "confirmed"
        txn["confirmed_at"] = now_iso()
        txn["calc"] = {"skipped": "program_not_active"}
        audit(citycode, actor_id, "txn_confirmed_no_pool", txn_id,
              f"программа партнёра не активна ({partner.get('status') if partner else 'нет'})")
        return {"ok": True, "reason": "no_pool", "transaction": txn, "calc": None}

    attribution = None
    for record in citycode["attribution"].values():
        if record.get("passport_id") == txn["passport_id"]:
            attribution = record
            break

    blogger = None
    if attribution:
        blogger = citycode["bloggers"].get(attribution["blogger_id"])

    percent = None
    if blogger and blogger.get("percent") is not None:
        percent = blogger["percent"]

    calc = calculate_pool(partner, txn["amount"], blogger_percent=percent)

    entries = []
    if blogger and calc["parts"]["blogger"] > 0:
        entries.append(_ledger_add(
            citycode, kind="cc_blogger_accrual", amount=calc["parts"]["blogger"],
            owner=blogger["blogger_id"], partner_id=partner["partner_id"],
            txn_id=txn_id, comment=f"{blogger['name']} · {partner['title']}",
        ))
    if calc["parts"]["citycode"] > 0:
        entries.append(_ledger_add(
            citycode, kind="cc_citycode_accrual", amount=calc["parts"]["citycode"],
            owner="CITYCODE", partner_id=partner["partner_id"], txn_id=txn_id,
            comment=partner["title"],
        ))
    if calc["parts"]["customer"] > 0:
        points = _customer_points(partner, calc["parts"]["customer"])
        entries.append(_ledger_add(
            citycode, kind="cc_customer_points", amount=points,
            owner=txn["passport_id"], partner_id=partner["partner_id"],
            txn_id=txn_id, comment=f"баллы · {partner['title']}",
        ))
    if calc["parts"]["reserve"] > 0:
        entries.append(_ledger_add(
            citycode, kind="cc_reserve_accrual", amount=calc["parts"]["reserve"],
            owner="RESERVE", partner_id=partner["partner_id"], txn_id=txn_id,
            comment=partner["title"],
        ))

    txn["status"] = "confirmed"
    txn["confirmed_at"] = now_iso()
    txn["calc"] = {
        "pool": str(calc["pool"]),
        "parts": {k: str(v) for k, v in calc["parts"].items()},
        "blogger_id": blogger["blogger_id"] if blogger else None,
        "attribution": bool(attribution),
    }
    txn["ledger_ids"] = [e["id"] for e in entries]
    audit(citycode, actor_id, "txn_confirmed", txn_id, fmt_money(calc["pool"]))
    return {"ok": True, "reason": "confirmed", "transaction": txn, "calc": calc, "entries": entries}


def _customer_points(partner: dict, rubles: Decimal) -> Decimal:
    """Рубли → баллы по курсу партнёра.

    `rubles_per_point` — сколько рублей стоит ОДИН балл. 1 ₽ → 1 балл на 1 ₽
    вознаграждения: покупатель получил 75 ₽ → 75 баллов. Так курс читается
    однозначно и не зависит от того, как считать «на сотню».
    """
    rate = _d(partner.get("rubles_per_point", 1) or 1)
    if rate <= 0:
        rate = Decimal("1")
    points = (rubles / rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return max(Decimal("0"), points)


def reject_purchase(citycode: dict, txn_id: str, actor_id: str = "system",
                    reason: str = "") -> dict:
    txn = citycode["transactions"].get(txn_id)
    if not txn:
        raise KeyError(txn_id)
    if txn["status"] == "confirmed":
        return {"ok": False, "reason": "already_confirmed_use_reverse"}
    txn["status"] = "rejected"
    txn["rejected_at"] = now_iso()
    audit(citycode, actor_id, "txn_rejected", txn_id, reason)
    return {"ok": True, "transaction": txn}


def reverse_purchase(citycode: dict, txn_id: str, actor_id: str = "system",
                     reason: str = "") -> dict:
    """Отмена подтверждённой покупки. Старые записи НЕ удаляем — создаём обратные."""
    txn = citycode["transactions"].get(txn_id)
    if not txn:
        raise KeyError(txn_id)
    if txn["status"] != "confirmed":
        return {"ok": False, "reason": f"status_{txn['status']}"}

    # ВАЖНО: список ledger растёт внутри цикла — новые обратные проводки попадут
    # в обход и будут отменены повторно (со знаком плюс, баланс не уменьшится).
    # Поэтому фиксируем срез ДО начала работы.
    targets = [e for e in citycode["ledger"]
               if e["txn_id"] == txn_id and e["status"] != "reversed"]

    reversal_ids = []
    for entry in targets:
        reverse_kind = entry["kind"].replace("_accrual", "_reversal").replace(
            "_points", "_reversal")
        rev = _ledger_add(
            citycode, kind=reverse_kind, amount=-_d(entry["amount"]),
            owner=entry["owner"], partner_id=entry["partner_id"], txn_id=txn_id,
            comment=f"отмена · {reason or 'без причины'}",
        )
        entry["status"] = "reversed"
        reversal_ids.append(rev["id"])

    txn["status"] = "reversed"
    txn["reversed_at"] = now_iso()
    audit(citycode, actor_id, "txn_reversed", txn_id, f"{len(reversal_ids)} проводок, {reason}")
    return {"ok": True, "transaction": txn, "reversals": reversal_ids}


# ────────────────────── балансы из журнала ──────────────────────

def blogger_balance(citycode: dict, blogger_id: str) -> dict:
    """Баланс блогера считается из журнала, а не хранится числом."""
    accrued = Decimal("0")
    paid = Decimal("0")
    for entry in citycode["ledger"]:
        if entry["owner"] != blogger_id:
            continue
        amount = _d(entry["amount"])
        if entry["kind"] in ("cc_blogger_accrual", "cc_blogger_reversal"):
            accrued += amount
        elif entry["kind"] == "cc_payout":
            paid += abs(amount)
    return {
        "accrued": money(accrued),
        "paid": money(paid),
        "available": money(accrued - paid),
    }


def customer_balance(citycode: dict, passport_id: str) -> dict:
    """Баллы клиента. Это НЕ рубли: целые числа, отдельный учёт."""
    total = Decimal("0")
    by_partner: dict[str, Decimal] = {}
    for entry in citycode["ledger"]:
        if entry["owner"] != str(passport_id):
            continue
        if entry["kind"] in ("cc_customer_points", "cc_customer_reversal"):
            amount = _d(entry["amount"])
            total += amount
            pid = entry["partner_id"]
            by_partner[pid] = by_partner.get(pid, Decimal("0")) + amount
    return {
        "points": int(total),
        "by_partner": {k: int(v) for k, v in by_partner.items()},
    }


def citycode_totals(citycode: dict) -> dict:
    """Обязательства CITY CODE перед всеми."""
    totals = {"citycode": Decimal("0"), "reserve": Decimal("0"),
              "blogger_owed": Decimal("0"), "customer_points": Decimal("0")}
    for entry in citycode["ledger"]:
        kind = entry["kind"]
        amount = _d(entry["amount"])
        if kind in ("cc_citycode_accrual", "cc_citycode_reversal"):
            totals["citycode"] += amount
        elif kind in ("cc_reserve_accrual", "cc_reserve_reversal"):
            totals["reserve"] += amount
        elif kind in ("cc_blogger_accrual", "cc_blogger_reversal"):
            totals["blogger_owed"] += amount
        elif kind in ("cc_customer_points", "cc_customer_reversal"):
            totals["customer_points"] += amount
    return {
        "citycode": money(totals["citycode"]),
        "reserve": money(totals["reserve"]),
        "blogger_owed": money(totals["blogger_owed"]),
        "customer_points": int(totals["customer_points"]),
    }


# ────────────────────── выплаты ──────────────────────

def create_payout(citycode: dict, blogger_id: str, amount=None,
                  actor_id: str = "system") -> dict:
    """Фиксирует выплату. Не больше доступного — иначе можно заплатить дважды."""
    blogger = citycode["bloggers"].get(blogger_id)
    if not blogger:
        raise KeyError("Блогер не найден")
    balance = blogger_balance(citycode, blogger_id)
    available = balance["available"]
    if available <= 0:
        raise ValueError("Нечего выплачивать")

    pay_amount = money(amount) if amount is not None else available
    if pay_amount <= 0:
        raise ValueError("Сумма выплаты должна быть больше нуля")
    if pay_amount > available:
        raise ValueError(f"Больше доступного ({fmt_money(available)}) выплатить нельзя")

    minimum = money(blogger.get("min_payout", 0))
    if minimum and pay_amount < minimum:
        raise ValueError(f"Минимум для выплаты — {fmt_money(minimum)}")

    payout_id = make_id("PY", seed=f"{blogger_id}|{now_iso()}")
    payout = {
        "payout_id": payout_id,
        "blogger_id": blogger_id,
        "amount": str(pay_amount),
        "status": "paid",     # тестовый этап: фиксируем факт, деньги не двигаем
        "created_at": now_iso(),
        "paid_at": now_iso(),
        "actor": str(actor_id),
    }
    citycode["payouts"][payout_id] = payout

    _ledger_add(citycode, kind="cc_payout", amount=-pay_amount, owner=blogger_id,
                partner_id="", txn_id=payout_id, comment="выплата")
    audit(citycode, actor_id, "payout_paid", payout_id, fmt_money(pay_amount))
    return payout


def payouts_of(citycode: dict, blogger_id: str) -> list[dict]:
    return [p for p in citycode["payouts"].values() if p["blogger_id"] == blogger_id]


# ────────────────────── аналитика ──────────────────────

def partner_stats(citycode: dict, partner_id: str) -> dict:
    txns = [t for t in citycode["transactions"].values() if t["partner_id"] == partner_id]
    confirmed = [t for t in txns if t["status"] == "confirmed"]
    turnover = sum((_d(t["amount"]) for t in confirmed), Decimal("0"))
    pool = sum((_d(t["calc"]["pool"]) for t in confirmed if t.get("calc") and t["calc"].get("pool")),
               Decimal("0"))
    clients = {t["passport_id"] for t in confirmed}
    return {
        "transactions": len(txns),
        "confirmed": len(confirmed),
        "turnover": money(turnover),
        "avg_check": money(turnover / len(confirmed)) if confirmed else Decimal("0"),
        "pool": money(pool),
        "clients": len(clients),
    }


def blogger_stats(citycode: dict, blogger_id: str) -> dict:
    invited = [a for a in citycode["attribution"].values() if a["blogger_id"] == blogger_id]
    passports = {a["passport_id"] for a in invited}
    txns = [t for t in citycode["transactions"].values()
            if t["status"] == "confirmed" and t["passport_id"] in passports]
    turnover = sum((_d(t["amount"]) for t in txns), Decimal("0"))
    balance = blogger_balance(citycode, blogger_id)
    buyers = {t["passport_id"] for t in txns}
    return {
        "invited": len(invited),
        "buyers": len(buyers),
        "purchases": len(txns),
        "turnover": money(turnover),
        "accrued": balance["accrued"],
        "paid": balance["paid"],
        "available": balance["available"],
    }


def system_stats(citycode: dict) -> dict:
    totals = citycode_totals(citycode)
    confirmed = [t for t in citycode["transactions"].values() if t["status"] == "confirmed"]
    return {
        "partners": len(citycode["partners"]),
        "partners_active": sum(1 for p in citycode["partners"].values() if partner_active(p)),
        "bloggers": len(citycode["bloggers"]),
        "attributed": len(citycode["attribution"]),
        "confirmed": len(confirmed),
        "turnover": money(sum((_d(t["amount"]) for t in confirmed), Decimal("0"))),
        **totals,
    }
