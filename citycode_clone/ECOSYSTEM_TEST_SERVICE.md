# Master Ecosystem TEST backend and Mini App — engineering status

**Scope:** opt-in, isolated TEST implementation under `citycode_clone/`. The HTTP server is TEST-gated and uses a dedicated SQLite file; the Mini App calls this API using signed Telegram `initData`. This is not the production bot, is not enabled by default, and is not a Master Spec acceptance claim.

## Implemented TEST path

```text
TEST Telegram Web App (live.js)
  → same-origin `/api/*` (ecosystem_http.py)
  → Telegram HMAC initData validation
  → EcosystemStore service checks
  → dedicated SQLite database (002_ecosystem.sql)
  → read-back displayed in Mini App
```

Mini App includes Passport and existing TEST-clone rank thresholds, XP progress/activity, profile and consent controls, events/registration/GPS and QR check-in, public partners and benefits, user contributions, creator application, scoped workspaces and basic moderation/admin surfaces. Server APIs include event creation/publishing/geofence/short-lived QR issuance, role-gated queue/review actions, and owner-scoped reads. `?demo=1` continues to open the older design prototype; default is the authenticated backend UI.

The TEST clone's `MINIAPP_URL` setting can expose the button in its CITY CODE menu when pointed at an HTTPS reverse proxy. It remains blank/off by default. No production bot config was changed.

## Local verification

From the repository root:

```bash
.venv/bin/python -m pytest -q citycode_clone/tests/test_ecosystem_store.py citycode_clone/tests/test_ecosystem_http.py citycode_clone/tests/test_ecosystem_http.py
.venv/bin/python -m unittest citycode_clone.tests.test_storage_migration citycode_clone.tests.test_test_isolation
```

Unit and local HTTP integration tests cover signed/expired/forged initData, signed identity binding, TEST-only startup gate, dedicated DB guard, static app serving, UI API write/read-back, privacy filtering, XP parity thresholds, scoped permissions, event registration/capacity, GPS/QR event attendance, contribution consent/moderation, creator applications, venue/benefit conditions, referrals and concurrent idempotency.

`storage_migrations/002_ecosystem.sql` is the schema for a **dedicated ecosystem TEST database**. It is not a migration for `storage_migration.py`'s JSON-import rehearsal database (`001_foundation.sql`): that earlier file has incompatible `users`/`passports` columns. The service rejects non-empty unrelated DBs and incompatible legacy tables. Schema creation is idempotent, but no versioned upgrade framework, legacy JSON import/parity comparison, rollback rehearsal, retention job, or backup/restore workflow is complete.

## Runbook

See [`ECOSYSTEM_TEST_DEPLOY.md`](ECOSYSTEM_TEST_DEPLOY.md). It describes a separate TEST-only Compose service, separate TEST bot token and HTTPS proxy. Do not use the production root compose/updater for this service.

## Known incomplete work — do not imply otherwise

1. The server and Mini App are code-wired, but no live isolated Telegram TEST token, TEST bot run, HTTPS domain/proxy, or actual Telegram WebView E2E was supplied or verified. The Mini App route is not enabled in any deployed bot.
2. The new database is not yet reconciled with the current clone's `bot_state.json`, City Passport, membership, referrals, legacy XP log, or current JSON source of truth. The TEST Mini App therefore must not be enabled for existing test users until a validated snapshot import and field/count/balance parity test are done. Existing root bot and City Routes 2.0 remain unchanged.
3. New XP ledger writes are transactional within this service but do not update the existing TEST bot's JSON XP functions. No cutover or dual-write has been enabled.
4. Not all Master Spec surfaces are complete: data export/deletion/retention, partner transaction workflow, complete branch workspaces, organizer requests/notifications, analytics dashboards, audit console, and exact accepted rules/economics are incomplete or not exposed. Existing/excluded payment, payout, MLM, UDMPAY, RWA and live channel integrations are intentionally absent.
5. Privilege redemption is limited to authenticated employee confirmation in the service; there is no user self-service redemption token flow wired to UI. Event QR uses short expiry and revocation, but this does not replace a live staff/attendee acceptance run.
6. No real Google Sheets TEST copy/write access, test server backup/restore rehearsal, concurrency/performance load test, independent security review, or production proof exists.

## Safety contract

- Keep the service behind HTTPS and bind its container port to loopback; allow external access only through a trusted reverse proxy.
- `TEST_MODE=1`, an explicit `TEST_BOT_TOKEN`, and a dedicated `ECOSYSTEM_DB_PATH` are mandatory. The service never falls back to `BOT_TOKEN` or the bot's state file.
- Bootstrap an owner once from a private 32+ character secret; remove that bootstrap secret from the environment file before normal service operation.
- Do not point the new service at `bot_state.json`, production DB, the 001 rehearsal DB, or live Google Sheets. Do not switch existing user traffic until parity and written TEST acceptance.
- Production deployment remains blocked until the Master Spec's TEST acceptance and written owner authorization.
