# TEST Mini App / ecosystem server — Vadik runbook

This installs **only the new TEST web/API service** in its own directory and named volume. It does not stop, replace, or share state with the existing bot. It is not a production deployment procedure.

## Prerequisites

- The code commit is pushed to `arena/34896a7b-sevastopolaibot`; use its full 40-character SHA below.
- A dedicated BotFather token for the TEST bot only. Never reuse the production token.
- A TEST Telegram admin ID and a private one-time owner-bootstrap secret of at least 32 random characters.
- An HTTPS hostname routed through Caddy/nginx to `127.0.0.1:8787`. Do not expose port 8787 publicly.
- Docker Compose v2.

No token or bootstrap secret should be sent in chat or placed in shell history. Create/edit the environment file with a protected editor and keep mode `600`.

## Initial installation (separate TEST directory)

```bash
sudo mkdir -p /opt/sevastopol-ecosystem-test
sudo git clone --branch arena/34896a7b-sevastopolaibot --single-branch \
  https://github.com/Yurich-citycode/SevastopolAIbot.git \
  /opt/sevastopol-ecosystem-test
cd /opt/sevastopol-ecosystem-test
sudo cp citycode_clone/ecosystem-test.env.example citycode_clone/.env.ecosystem-test
sudo chmod 600 citycode_clone/.env.ecosystem-test
sudoedit citycode_clone/.env.ecosystem-test
```

Set `TEST_BOT_TOKEN` to the test bot token and `ECOSYSTEM_BOOTSTRAP_TOKEN` to the one-time secret. Then bootstrap the TEST owner once:

```bash
sudo docker compose -f citycode_clone/docker-compose.ecosystem-test.yml \
  run --rm --no-deps ecosystem-test python ecosystem_http.py \
  --bootstrap-owner TEST_ADMIN_TELEGRAM_ID
```

Replace `TEST_ADMIN_TELEGRAM_ID` locally with the numeric TEST admin ID. After success, remove `ECOSYSTEM_BOOTSTRAP_TOKEN` from `citycode_clone/.env.ecosystem-test` and keep the file at mode `600`. Then start the isolated service:

```bash
sudo docker compose -f citycode_clone/docker-compose.ecosystem-test.yml up -d --build ecosystem-test
curl --fail --silent http://127.0.0.1:8787/api/health
```

Expected health response contains `"service":"ecosystem-test"`. The database is stored only in the dedicated Docker volume `sevastopol_ecosystem_test_data`; the Compose service refuses startup unless `TEST_MODE=1`, the dedicated DB path, and `TEST_BOT_TOKEN` are present.

## HTTPS reverse proxy and TEST bot button

Caddy example (replace the hostname with the TEST hostname that Vadik controls):

```caddy
passport-test.example.org {
    reverse_proxy 127.0.0.1:8787
}
```

Set `MINIAPP_URL=https://passport-test.example.org` **only in the separate TEST bot environment**. The clone's CITY CODE menu already renders the Mini App button when this value is a valid HTTPS URL. Confirm the test bot's `TG_TOKEN` is the same TEST bot identity used for `TEST_BOT_TOKEN`. Do not change the root/production `.env`, production BotFather menu, production process, or root deployment Compose file.

## Updating this TEST service later

Use the full SHA for an already-pushed commit. The updater snapshots SQLite using SQLite's online backup API, checks it is operating below `/opt/sevastopol-ecosystem-test`, updates/rebuilds only the `ecosystem-test` Compose service, and rolls back the code on build/health failure.

```bash
sudo /opt/sevastopol-ecosystem-test/citycode_clone/update_ecosystem_test.sh \
  --ref FULL_40_CHARACTER_COMMIT_SHA
```

The command deliberately rejects the production install path and refuses to use an unpinned branch as the update target. It does not update the Telegram bot process. A person must verify the Mini App and logs after the health check.

## Acceptance gates still required

- The new TEST SQLite passport is **not yet parity-imported** from the clone's current `bot_state.json`. Do not invite existing TEST users to rely on it or treat its XP balance as their existing balance.
- Before connecting actual TEST users, perform a sanitized snapshot import and compare Passport_ID counts, XP totals/ranks, membership status/expiry, referrals, backups and rollback results. Do not alter the current source of truth during that rehearsal.
- Confirm the Web App opens from the separate TEST bot, invalid/expired initData is refused, and UI actions persist and read back. The local HTTP tests are not a live Telegram E2E or owner acceptance.
- The existing root production updater is for the main server bot and must **not** be used to deploy this TEST service. Production remains blocked pending TEST acceptance and written owner authorization.
