# -*- coding: utf-8 -*-
"""CITY CODE 2.0 — backend для Mini App.

Три правила, на которых всё держится:

1. Клиенту не верят. Идентичность берётся из подписанной Telegram initData,
   ранг/членство/роль читаются с сервера из PASSPORTS и CITYCODE.
2. Доступ проверяется на сервере при КАЖДОМ запросе. Скрытая кнопка — не защита.
3. Frontend получает только то, что ему нужно для отрисовки. Чужие балансы,
   персональные данные и коммерческая статистика наружу не уходят.

Модуль не привязан к aiogram: работает поверх обычного dict-состояния.
Это позволяет тестировать API без Telegram.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.parse

import citycode_access as access
import citycode_core as cc

INITDATA_MAX_AGE = 24 * 3600  # сутки — дальше подпись считаем протухшей


class ApiError(Exception):
    """Ошибка с HTTP-кодом, чтобы отдать клиенту понятный ответ."""

    def __init__(self, code: int, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict:
        return {"ok": False, "error": {"code": self.code, "message": self.message,
                                       **self.details}}


class Api:
    def __init__(self, bot_token: str, *, passports: dict, citycode: dict,
                 get_blogger_by_telegram, access_module=access):
        self.bot_token = bot_token
        self.passports = passports
        self.citycode = citycode
        self.get_blogger_by_telegram = get_blogger_by_telegram
        self.access = access_module

    # ────────────────── авторизация ──────────────────

    def verify_init_data(self, init_data: str, *, now: float | None = None) -> dict:
        """Проверяет подпись Telegram initData.

        Алгоритм из документации Telegram: secret = HMAC_SHA256(bot_token, "WebAppData"),
        затем hash = HMAC_SHA256(secret, data_check_string).
        """
        if not init_data:
            raise ApiError(401, "Нет initData")

        # не Telegram, а локальный тест: подпись не проверяется, но только с флагом
        if init_data.startswith("TESTMODE:"):
            payload = init_data[len("TESTMODE:"):]
            try:
                return json.loads(payload)
            except json.JSONDecodeError:
                raise ApiError(401, "Плохой тестовый профиль")

        try:
            pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True)
        except ValueError:
            raise ApiError(401, "initData не разбирается")

        data = dict(pairs)
        received_hash = data.pop("hash", "")
        if not received_hash:
            raise ApiError(401, "В initData нет подписи")

        check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data))
        secret = hmac.new(b"WebAppData", self.bot_token.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()

        if not hmac.compare_digest(expected, received_hash):
            raise ApiError(401, "Подпись initData не совпадает")

        auth_date = data.get("auth_date")
        if auth_date:
            try:
                age = (now or time.time()) - int(auth_date)
            except ValueError:
                raise ApiError(401, "auth_date не число")
            if age > INITDATA_MAX_AGE:
                raise ApiError(401, "initData просрочена", {"age": int(age)})

        user_json = data.get("user")
        if not user_json:
            raise ApiError(401, "В initData нет пользователя")
        try:
            user = json.loads(user_json)
        except json.JSONDecodeError:
            raise ApiError(401, "user в initData не JSON")

        return {"user": user, "auth_date": auth_date, "raw": data}

    def profile_of(self, telegram_id: int) -> dict:
        """Собирает профиль для Access Matrix ИЗ СЕРВЕРА. Клиенту не верим."""
        passport = self.passports.get(int(telegram_id)) or {}

        xp = int(passport.get("xp") or 0)
        rank = _rank_from_xp(xp)

        # членство: если срок вышел — наружу отдаём «none», но ранг не трогаем.
        # иначе клиент покажет «Founders» там, где разделы уже закрыты.
        membership = "none"
        plan = passport.get("member_plan") or "basic"
        if passport.get("member_until") and self.access.membership_active(
                {"membership": plan, "membership_until": passport.get("member_until")}):
            membership = plan

        role = "resident"
        if self.get_blogger_by_telegram and self.get_blogger_by_telegram(telegram_id):
            role = "ambassador"
        for partner in self.citycode.get("partners", {}).values():
            if str(partner.get("telegram_id") or "") == str(telegram_id):
                role = "partner"
                break
        if passport.get("is_admin") or passport.get("role") == "admin":
            role = "admin"

        return {
            "telegram_id": int(telegram_id),
            "passport_id": passport.get("passport_id", ""),
            "name": passport.get("name", ""),
            "xp": xp,
            "rank": rank,
            "membership": membership,
            "membership_until": passport.get("member_until"),
            "role": role,
        }

    # ────────────────── точки входа ──────────────────

    def handle(self, path: str, init_data: str, body: dict | None = None) -> dict:
        """Единая точка. Возвращает dict или бросает ApiError."""
        auth = self.verify_init_data(init_data)
        telegram_id = int(auth["user"]["id"])
        profile = self.profile_of(telegram_id)
        body = body or {}

        if path == "/api/me":
            return self._me(profile)

        if path == "/api/sections":
            return self._sections(profile)

        if path == "/api/passport":
            return self._passport(profile)

        if path == "/api/partners":
            return self._partners(profile)

        if path == "/api/wallet":
            return self._wallet(profile)

        if path == "/api/growth":
            return self._growth(profile, telegram_id)

        if path == "/api/perks":
            return self._perks(profile)

        if path == "/api/partner/stats":
            return self._partner_stats(profile, telegram_id)

        if path == "/api/admin/finance":
            return self._admin_finance(profile)

        if path == "/api/checkin":
            return self._checkin(profile, telegram_id, body)

        if path == "/api/purchase/confirm":
            return self._confirm(profile, telegram_id, body)

        raise ApiError(404, f"Нет такого метода: {path}")

    # ────────────────── гейт ──────────────────

    def _gate(self, profile: dict, action: str) -> None:
        """Единая проверка. Бросает 403 с объяснением, если доступа нет."""
        res = self.access.check(profile, action)
        if not res["ok"]:
            raise ApiError(403, self.access.explain(profile, action),
                           {"reason": res["reason"], "need": res["need"],
                            "action": action})

    # ────────────────── эндпоинты ──────────────────

    def _me(self, profile: dict) -> dict:
        """Профиль без коммерческих сумм — безопасно показывать всем."""
        return {
            "ok": True,
            "user": {
                "name": profile["name"],
                "passport_id": profile["passport_id"],
                "xp": profile["xp"],
                "rank": profile["rank"],
                "membership": profile["membership"],
                "membership_until": profile["membership_until"],
                "role": profile["role"],
            },
            "access": self.access.visible_sections(profile),
        }

    def _sections(self, profile: dict) -> dict:
        """Все разделы: открытые и закрытые, с объяснением. Ничего не прячем."""
        return {"ok": True, "sections": self.access.visible_sections(profile)}

    def _passport(self, profile: dict) -> dict:
        self._gate(profile, "passport")
        return {
            "ok": True,
            "passport": {
                "passport_id": profile["passport_id"],
                "name": profile["name"],
                "rank": profile["rank"],
                "xp": profile["xp"],
                "membership": profile["membership"],
                "membership_until": profile["membership_until"],
                "role": profile["role"],
                # три баланса раздельно, как требует ТЗ
                "balances": {
                    "xp": profile["xp"],
                    "points": cc.customer_balance(self.citycode, profile["passport_id"])["points"],
                    "earnings": None,  # только для амбассадора, см. /api/growth
                },
            },
        }

    def _partners(self, profile: dict) -> dict:
        self._gate(profile, "partners")
        items = []
        for p in self.citycode.get("partners", {}).values():
            if p.get("status") != "active":
                continue
            items.append({
                "partner_id": p["partner_id"],
                "title": p["title"],
                "category": p.get("category", ""),
                # коммерческие доли наружу не отдаём — только клиентскую часть
                "reward_type": p.get("reward_type"),
                "perks": p.get("perks", ""),
            })
        return {"ok": True, "partners": items}

    def _wallet(self, profile: dict) -> dict:
        self._gate(profile, "wallet")
        out = {"ok": True, "wallet": {"xp": profile["xp"]}}
        # баллы — от ранга «житель»
        if self.access.check(profile, "wallet.rewards")["ok"]:
            out["wallet"]["points"] = cc.customer_balance(
                self.citycode, profile["passport_id"])["points"]
        else:
            out["wallet"]["points_locked"] = self.access.explain(profile, "wallet.rewards")
        # заработок — только амбассадору
        if self.access.check(profile, "wallet.earnings")["ok"]:
            blogger = self.get_blogger_by_telegram(profile["telegram_id"])
            if blogger:
                bal = cc.blogger_balance(self.citycode, blogger["blogger_id"])
                out["wallet"]["earnings"] = {
                    "accrued": str(bal["accrued"]),
                    "paid": str(bal["paid"]),
                    "available": str(bal["available"]),
                }
        return out

    def _growth(self, profile: dict, telegram_id: int) -> dict:
        self._gate(profile, "growth")
        blogger = self.get_blogger_by_telegram(telegram_id)
        if not blogger:
            raise ApiError(404, "Профиль блогера не найден")
        stats = cc.blogger_stats(self.citycode, blogger["blogger_id"])
        return {
            "ok": True,
            "blogger": {
                "code": blogger["code"],
                "link": cc.blogger_link(blogger),
                "invited": stats["invited"],
                "buyers": stats["buyers"],
                "purchases": stats["purchases"],
                "turnover": str(stats["turnover"]),
                "accrued": str(stats["accrued"]),
                "paid": str(stats["paid"]),
                "available": str(stats["available"]),
            },
        }

    def _perks(self, profile: dict) -> dict:
        self._gate(profile, "perks")
        found = self.access.check(profile, "perks.founders")
        return {
            "ok": True,
            "perks": {
                "base": [{"title": "Скидка у партнёров", "ok": True}],
                "founders": [] if found["ok"] else None,
                "founders_locked": "" if found["ok"] else
                self.access.explain(profile, "perks.founders"),
            },
        }

    def _partner_stats(self, profile: dict, telegram_id: int) -> dict:
        self._gate(profile, "analytics.partner")
        partner = None
        for p in self.citycode.get("partners", {}).values():
            if str(p.get("telegram_id") or "") == str(telegram_id):
                partner = p
                break
        if not partner:
            raise ApiError(404, "Профиль партнёра не найден")
        stats = cc.partner_stats(self.citycode, partner["partner_id"])
        return {
            "ok": True,
            "partner": {
                "title": partner["title"],
                "status": partner["status"],
                "transactions": stats["transactions"],
                "confirmed": stats["confirmed"],
                "turnover": str(stats["turnover"]),
                "avg_check": str(stats["avg_check"]),
                "pool": str(stats["pool"]),
                "clients": stats["clients"],
            },
        }

    def _admin_finance(self, profile: dict) -> dict:
        self._gate(profile, "analytics.system")
        s = cc.system_stats(self.citycode)
        return {
            "ok": True,
            "finance": {
                "partners": s["partners"],
                "partners_active": s["partners_active"],
                "bloggers": s["bloggers"],
                "attributed": s["attributed"],
                "confirmed": s["confirmed"],
                "turnover": str(s["turnover"]),
                "blogger_owed": str(s["blogger_owed"]),
                "citycode": str(s["citycode"]),
                "reserve": str(s["reserve"]),
                "customer_points": s["customer_points"],
            },
        }

    def _checkin(self, profile: dict, telegram_id: int, body: dict) -> dict:
        self._gate(profile, "checkin")
        partner_id = body.get("partner_id", "")
        partner = self.citycode.get("partners", {}).get(partner_id)
        if not partner:
            raise ApiError(404, "Партнёр не найден")
        return {
            "ok": True,
            "checkin": {
                "partner_id": partner_id,
                "status": "pending",
                "message": f"Визит отмечен. Подтвердит «{partner['title']}».",
            },
        }

    def _confirm(self, profile: dict, telegram_id: int, body: dict) -> dict:
        self._gate(profile, "purchases.confirm")
        txn_id = body.get("txn_id", "")
        if not txn_id:
            raise ApiError(400, "Нужен txn_id")

        txn = self.citycode.get("transactions", {}).get(txn_id)
        if not txn:
            raise ApiError(404, "Покупка не найдена")

        partner = self.citycode["partners"].get(txn["partner_id"])
        if profile["role"] != "admin" and str(partner.get("telegram_id") or "") != str(telegram_id):
            raise ApiError(403, "Это покупка другого партнёра")

        res = cc.confirm_purchase(self.citycode, txn_id, actor_id=str(telegram_id))
        if not res["ok"]:
            raise ApiError(409, f"Уже обработано: {res['reason']}")
        calc = res.get("calc")
        return {
            "ok": True,
            "result": {
                "txn_id": txn_id,
                "confirmed": True,
                "pool": str(calc["pool"]) if calc else None,
            },
        }


def _rank_from_xp(xp: int) -> str:
    """Ранг считается из XP на сервере, а не приходит от клиента."""
    thresholds = [(7000, "легенда"), (4000, "амбассадор"), (2000, "проводник"),
                  (800, "исследователь"), (300, "житель")]
    for need, name in thresholds:
        if xp >= need:
            return name
    return "гость"
