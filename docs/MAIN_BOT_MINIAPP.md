# Main bot City Passport Mini App integration

The Mini App frontend is served as static content from the existing GitHub Pages URL `https://yurich-citycode.github.io/SevastopolAIbot/`. Its API is part of the **root server bot** (`sevastopolaibot.py`), not a separately deployed TEST bot. GitHub Pages cannot host the API or persist passport/check-in data. When the HTTPS frontend URL is configured, the main bot starts its API privately on loopback; the Telegram button stays hidden until the HTTPS `MINIAPP_API_URL` is configured too.

## Data ownership

- Canonical Passport_ID, Telegram identity, XP/rank, membership, profile fields and privacy consents remain in the existing `STATE_FILE` / `bot_state.json` handled by the main bot.
- Mini App passport reads are built from the live bot process. Profile/privacy writes and registrations to existing bot events are dispatched onto the bot's asyncio loop and saved through the existing state writer.
- `ecosystem.sqlite3` is stored beside the configured state file. It supports app-specific workflow records and a refreshed projection of main passport fields for scoped workflows; it does not replace `bot_state.json` as source of truth. The bot's daily backup job includes a SQLite online backup of this file and retains it using the existing backup retention setting. Route progress/check-ins remain in the existing `route_data.sqlite3` and are also included in daily backups.
- The Mini App reads the main bot's published route catalogue and its `RoutePoints` sheet, and uses the existing route check-in/XP rules. GPS requires the passport's geo-consent; route QR scans still require GPS confirmation at the point. Admins can issue a route QR in the Mini App with a 10-minute TTL or use `/routeqr ROUTE_ID POINT_ID [TTL_SECONDS]`; revocation is supported and stored tokens are SHA-256 hashes. Location and food-place targets are synchronized from current published sheet rows with valid coordinates into the auxiliary store; those visits are recorded with no XP award. If the source sheet has no `RoutePoints` rows, route check-in cards correctly show that points are unavailable instead of inventing data.
- The web API never accepts XP values from the Mini App. New event creation/publishing and contribution moderation through this API set XP awards to zero; existing main-bot XP awards and membership logic are unchanged. Published auxiliary events may accept GPS/QR attendance, but that flow cannot self-award XP in the main Passport. Existing bot events keep their organizer-confirmed check-in rule.

## Enable behind HTTPS

The live API hostname is not recorded in this repository and must be supplied by the server operator; do not substitute a guessed host. In the protected server environment (`.env` for Docker or `/etc/sevastopol-ai-bot.env` for systemd), set:

```dotenv
MINIAPP_URL=https://yurich-citycode.github.io/SevastopolAIbot/
MINIAPP_API_URL=https://<operator-configured-api-host>
MINIAPP_ALLOWED_ORIGINS=https://yurich-citycode.github.io
MINIAPP_HTTP_HOST=127.0.0.1
MINIAPP_HTTP_PORT=8787
```

Replace the placeholder with a real HTTPS origin under a hostname controlled by the operator. If the bot server has no domain yet, either use a subdomain of a domain already owned or register one and point its DNS A/AAAA record to the server; the Pages hostname cannot be reused as an API hostname. `deploy/Caddyfile.miniapp.example` is a ready Caddy site-block template: replace the sample host, make ports 80/443 reachable, and Caddy will manage TLS. Configure Caddy/nginx or the existing edge proxy to route that API hostname to `127.0.0.1:8787`; do not open 8787 to the Internet. The proxy must preserve `Origin` and forward `OPTIONS`, `GET`, and `POST`. The API's CORS allowlist is exact-origin (no wildcard); `MINIAPP_ALLOWED_ORIGINS` defaults to the Pages origin above. Set the GitHub repository Actions variable `MINIAPP_API_URL` to the same HTTPS origin.

The workflow `.github/workflows/publish-miniapp-pages.yml` packages the current `miniapp/app/` and injects that variable into `api-config.js`. It runs automatically when a commit is pushed to `main`, and it can also be started manually with `workflow_dispatch`. It does not publish a change that exists only on `MinBot`: first merge and verify the change in `MinBot`, then fast-forward `main` to that exact commit. The previous `pages-preview` branch is a historical preview and is no longer the source directory for the current build. The established Pages URL remains `https://yurich-citycode.github.io/SevastopolAIbot/`. Until a real API origin is configured and published, the static app deliberately reports that its backend is unconfigured and does not claim to save data.

Telegram `initData` is HMAC-validated using the configured main bot token, rejects duplicate fields and stale signatures, and binds API identity to the signed Telegram user. The HTTP listener is only started by the main bot process; standalone mode is refused. Writes from HTTP requests are scheduled onto the bot loop to avoid concurrent JSON-state mutation. The state writer reports failure to the API rather than claiming a failed save succeeded.

## Local checks

```bash
python -m pytest -q tests/test_ecosystem_main_bridge.py tests/test_route_store.py
python tests/test_routes_core.py
python -m pytest -q citycode_clone/tests/test_ecosystem_store.py citycode_clone/tests/test_ecosystem_http.py
```

Tests include a local HTTP signed-initData read/write/read-back round trip against the main passport object, main-bot rank/XP source checks, existing bot-event registration persistence, and HTTPS-only button wiring.

## Boundaries

This integration does not claim an actual Telegram WebView test: the production domain, reverse proxy configuration and server environment are controlled by the operator. It also does not by itself complete every Master Specification item. In particular, legacy referral qualification/economics, full data-subject export/deletion/retention, complete organizer/partner operations, Google Sheets source parity, QR staff redemption and live server backup/restore acceptance need separate verification. Do not change existing XP economics or activate payments/payouts/MLM/UDMPAY/RWA through this feature.
