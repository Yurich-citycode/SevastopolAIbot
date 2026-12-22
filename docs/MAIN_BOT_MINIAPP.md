# Main bot City Passport Mini App integration

The Mini App is part of the **root server bot** (`sevastopolaibot.py`), not a separately deployed TEST bot. The main bot starts its loopback HTTP listener only when `MINIAPP_URL` is configured as HTTPS.

## Data ownership

- Canonical Passport_ID, Telegram identity, XP/rank, membership, profile fields and privacy consents remain in the existing `STATE_FILE` / `bot_state.json` handled by the main bot.
- Mini App passport reads are built from the live bot process. Profile/privacy writes and registrations to existing bot events are dispatched onto the bot's asyncio loop and saved through the existing state writer.
- `ecosystem.sqlite3` is stored beside the configured state file. It supports app-specific workflow records and a refreshed projection of main passport fields for scoped workflows; it does not replace `bot_state.json` as source of truth. The bot's daily backup job includes a SQLite online backup of this file and retains it using the existing backup retention setting.
- The web API never accepts XP values from the Mini App. New event creation/publishing and contribution moderation through this API set XP awards to zero; existing main-bot XP awards and membership logic are unchanged. Published auxiliary events may accept GPS/QR attendance, but that flow cannot self-award XP in the main Passport. Existing bot events keep their organizer-confirmed check-in rule.

## Enable behind HTTPS

In the existing protected server environment (`.env` for Docker or `/etc/sevastopol-ai-bot.env` for systemd), set:

```dotenv
MINIAPP_URL=https://passport.your-domain.example
MINIAPP_HTTP_HOST=127.0.0.1
MINIAPP_HTTP_PORT=8787
```

Configure Caddy/nginx to proxy that dedicated hostname to `127.0.0.1:8787`; do not open 8787 to the Internet. Restart/rebuild through the normal deployment process. The bot menu adds a Telegram Web App button only when `MINIAPP_URL` is a valid HTTPS URL.

Telegram `initData` is HMAC-validated using the configured main bot token, rejects duplicate fields and stale signatures, and binds API identity to the signed Telegram user. The HTTP listener is only started by the main bot process; standalone mode is refused. Writes from HTTP requests are scheduled onto the bot loop to avoid concurrent JSON-state mutation. The state writer reports failure to the API rather than claiming a failed save succeeded.

## Local checks

```bash
python -m pytest -q tests/test_ecosystem_main_bridge.py
python -m pytest -q citycode_clone/tests/test_ecosystem_store.py citycode_clone/tests/test_ecosystem_http.py
```

Tests include a local HTTP signed-initData read/write/read-back round trip against the main passport object, main-bot rank/XP source checks, existing bot-event registration persistence, and HTTPS-only button wiring.

## Boundaries

This integration does not claim an actual Telegram WebView test: the production domain, reverse proxy configuration and server environment are controlled by the operator. It also does not by itself complete every Master Specification item. In particular, legacy referral qualification/economics, full data-subject export/deletion/retention, complete organizer/partner operations, Google Sheets source parity, QR staff redemption and live server backup/restore acceptance need separate verification. Do not change existing XP economics or activate payments/payouts/MLM/UDMPAY/RWA through this feature.
