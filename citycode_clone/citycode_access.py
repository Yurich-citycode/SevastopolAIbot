# -*- coding: utf-8 -*-
"""CITY CODE 2.0 — Access Matrix.

Три независимых параметра доступа. Их НЕЛЬЗЯ сливать в один уровень:
у ранга источник — XP, у членства — оплата и срок, у роли — назначение.

    rank        гость / житель / исследователь / проводник / амбассадор / легенда
    membership  none / basic / founders  (+ срок действия)
    role        resident / ambassador / partner / admin

Правила живут в одной таблице RULES. Чтобы поменять условия — правится
только эта таблица, экраны и обработчики остаются как есть.

Требование ТЗ: закрытый раздел не прячем. Человек видит, что он существует,
и получает объяснение, чего не хватает.
"""

from __future__ import annotations

from datetime import datetime, timezone

# ────────────────────── шкалы ──────────────────────

RANKS = ("гость", "житель", "исследователь", "проводник", "амбассадор", "легенда")
RANK_INDEX = {name: i for i, name in enumerate(RANKS)}

MEMBERSHIPS = ("none", "basic", "founders")
MEMBERSHIP_INDEX = {name: i for i, name in enumerate(MEMBERSHIPS)}

ROLES = ("resident", "ambassador", "partner", "admin")

ROLE_LABELS = {
    "resident": "Житель",
    "ambassador": "Амбассадор",
    "partner": "Партнёр",
    "admin": "Администратор",
}
MEMBERSHIP_LABELS = {"none": "без членства", "basic": "Basic", "founders": "Founders"}


# ────────────────────── правила ──────────────────────
# Каждая запись: список требований, объединённых по И.
#   min_rank      минимальный ранг
#   membership    требуемое членство (одно или список допустимых)
#   role          требуемая роль (или список)
#   require_active_membership  членство должно быть не истёкшим
#
# Пустое правило = доступно всем.

RULES: dict[str, dict] = {
    # паспорт видят все — это точка идентичности
    "passport": {},

    # каталог партнёров открыт: это витрина клуба
    "partners": {},
    "partner_card": {},

    # привилегии: базовые — всем, премиальные — Founders
    "perks": {},
    "perks.founders": {"membership": "founders", "require_active_membership": True},

    # wallet: свой баланс видит каждый (там XP), коммерческие части — от ранга
    "wallet": {},
    "wallet.rewards": {"min_rank": "житель"},
    "wallet.earnings": {"role": "ambassador"},

    # growth hub — только амбассадор
    "growth": {"role": "ambassador"},

    # подтверждение визитов и покупок
    "checkin": {"min_rank": "житель"},
    "purchases.confirm": {"role": "partner"},

    # кабинеты
    "partner_space": {"role": "partner"},
    "admin": {"role": "admin"},

    # аналитика и чувствительные данные
    "analytics.partner": {"role": "partner"},
    "analytics.system": {"role": "admin"},
    "export.reports": {"role": "admin"},
}


# ────────────────────── контекст пользователя ──────────────────────

def membership_active(user: dict, now: datetime | None = None) -> bool:
    """Членство действует, если срок не вышел. Без даты — бессрочно."""
    plan = (user.get("membership") or "none").lower()
    if plan == "none":
        return False
    until = user.get("membership_until")
    if not until:
        return True
    now = now or datetime.now(timezone.utc)
    try:
        end = datetime.fromisoformat(str(until))
    except ValueError:
        return True
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return end > now


def normalize_user(user: dict, now: datetime | None = None) -> dict:
    """Приводит профиль к трём независимым осям.

    Важно: если членство истекло — статус становится none, но роль и ранг
    не трогаются. Это разные вещи, и терять ранг из-за оплаты нельзя.
    """
    user = user or {}
    rank = str(user.get("rank") or "гость").strip().lower()
    if rank not in RANK_INDEX:
        rank = "гость"

    membership = str(user.get("membership") or "none").strip().lower()
    if membership not in MEMBERSHIP_INDEX:
        membership = "none"
    expired = False
    if membership != "none" and not membership_active(user, now):
        expired = True
        membership = "none"

    role = str(user.get("role") or "resident").strip().lower()
    if role not in ROLES:
        role = "resident"

    return {
        "rank": rank,
        "membership": membership,
        "membership_expired": expired,
        "role": role,
        "xp": int(user.get("xp") or 0),
        "passport_id": user.get("passport_id") or "",
    }


# ────────────────────── проверка ──────────────────────

def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, (list, tuple, set)) else [value]


def check(profile: dict, action: str, now: datetime | None = None) -> dict:
    """Проверяет доступ. Возвращает {ok, reason, need, hint}.

    reason: allowed | low_rank | need_membership | membership_expired
            | need_role | unknown_action
    """
    if action not in RULES:
        return {"ok": False, "reason": "unknown_action", "need": "", "hint": ""}

    u = normalize_user(profile, now)
    rule = RULES[action]

    # роль: admin проходит всё
    if u["role"] == "admin":
        return {"ok": True, "reason": "allowed", "need": "", "hint": ""}

    if "role" in rule:
        allowed_roles = _as_list(rule["role"])
        if u["role"] not in allowed_roles:
            need = " или ".join(ROLE_LABELS.get(r, r) for r in allowed_roles)
            hint = _role_hint(u["role"], allowed_roles)
            return {"ok": False, "reason": "need_role", "need": need, "hint": hint}

    if "min_rank" in rule:
        need_rank = rule["min_rank"]
        if RANK_INDEX.get(u["rank"], 0) < RANK_INDEX.get(need_rank, 0):
            return {
                "ok": False, "reason": "low_rank",
                "need": f"ранг «{need_rank}»",
                "hint": f"Набери XP в городских активностях — это бесплатно.",
            }

    if "membership" in rule:
        allowed_plans = _as_list(rule["membership"])
        if u["membership"] not in allowed_plans:
            need = " или ".join(MEMBERSHIP_LABELS.get(m, m) for m in allowed_plans)
            if u["membership_expired"]:
                return {
                    "ok": False, "reason": "membership_expired",
                    "need": need,
                    "hint": "Членство истекло — продли, и доступ вернётся вместе со старым прогрессом.",
                }
            return {
                "ok": False, "reason": "need_membership", "need": need,
                "hint": "Оформить можно в разделе клуба.",
            }

    if rule.get("require_active_membership") and not membership_active(profile, now):
        return {
            "ok": False, "reason": "membership_expired" if u["membership_expired"] else "need_membership",
            "need": "активное членство",
            "hint": "Нужно действующее членство.",
        }

    return {"ok": True, "reason": "allowed", "need": "", "hint": ""}


def _role_hint(current: str, allowed) -> str:
    if "ambassador" in allowed:
        return "Стать амбассадором можно по заявке — админ выдаст ссылку и условия."
    if "partner" in allowed:
        return "Раздел для заведений. Подключение — через администратора клуба."
    if "admin" in allowed:
        return "Служебный раздел."
    return ""


def explain(profile: dict, action: str, now: datetime | None = None) -> str:
    """Готовая фраза для экрана вместо закрытого контента."""
    res = check(profile, action, now)
    if res["ok"]:
        return ""
    if res["reason"] == "need_role":
        return f"Доступно: {res['need']}. {res['hint']}"
    if res["reason"] == "low_rank":
        return f"Нужен {res['need']}. {res['hint']}"
    if res["reason"] == "need_membership":
        return f"Нужно членство {res['need']}. {res['hint']}"
    if res["reason"] == "membership_expired":
        return f"Членство истекло. {res['hint']}"
    return "Раздел недоступен."


# ────────────────────── карта доступов для UI ──────────────────────

def visible_sections(profile: dict, now: datetime | None = None) -> dict[str, dict]:
    """Все разделы с статусом. Закрытые НЕ исчезают — это требование ТЗ."""
    menu = ["passport", "partners", "perks", "wallet", "growth", "partner_space", "admin"]
    out = {}
    for key in menu:
        res = check(profile, key, now)
        out[key] = {
            "ok": res["ok"],
            "locked_reason": "" if res["ok"] else explain(profile, key, now),
            "need": res["need"],
        }
    return out


def audit_profile(profile: dict, now: datetime | None = None) -> dict:
    """Что именно видит пользователь — для отладки и тестов."""
    u = normalize_user(profile, now)
    return {
        "input": {"rank": profile.get("rank"), "membership": profile.get("membership"),
                  "role": profile.get("role")},
        "normalized": u,
        "sections": visible_sections(profile, now),
    }
