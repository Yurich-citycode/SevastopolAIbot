# Bot code and isolated TEST deployment

## One canonical codebase, two runtime instances

The repository root is the only source of the current bot code. It includes the Telegram bot, Passport/XP logic, Mini App frontend and API, routes/check-ins, QR issue/revoke, data helpers, and `requirements.txt`.

The same pinned commit is installed into two separate server directories:

| Instance | Code directory | Config | Persistent data | Service |
|---|---|---|---|---|
| Production | `/opt/sevastopol-ai-bot` | `/etc/sevastopol-ai-bot.env` | `/var/lib/sevastopol-ai-bot` | `sevastopol-ai-bot` |
| TEST | `/opt/sevastopol-ai-bot-test` | `/etc/sevastopol-ai-bot-test.env` | `/var/lib/sevastopol-ai-bot-test` | `sevastopol-ai-bot-test` |

Both directories are unpacked from the same GitHub commit, not maintained as two edited code copies. The test instance is configured with a separate Telegram test token and its own state, route database, ecosystem database, backups, and API port (`8788`; production uses `8787`). TEST mode refuses the known production Google Sheets IDs. If a separate test sheet is not configured, a test-only XLSX may be supplied outside GitHub through `LOCAL_XLSX_PATH` under the TEST data directory; no production workbook is bundled in the repository. Its `TEST_DATA_DIR` cannot overlap production storage.

## How updates are promoted

1. Update the TEST instance from a full pinned GitHub commit with `deploy/test/update_from_github.sh` and verify it.
2. Only after TEST acceptance, update production to that same commit with `deploy/update_from_github.sh`.
3. Each updater has a dry-run by default; `--apply` is required to change the server. The production updater does not touch TEST; the TEST updater does not touch production.

The production updater can be downloaded directly from GitHub, so Vadik does not need to be in a local repository directory to run it. Deployment mode must still match the server (systemd or Docker); auto-detection refuses ambiguous layouts.

## Legacy TEST code

`citycode_clone/` is an older isolated implementation with its own tests and ecosystem features. It is not the source for the new full-feature TEST instance and must not be described as being byte-for-byte or feature-for-feature equivalent to the root bot. Keep it for historical test coverage until its scenarios have been audited and migrated; do not use its updater as the release path for the new shared-source TEST instance.

## Acceptance limits

A pinned download, passing CI, and a running systemd process do not prove live Telegram acceptance. The server operator still needs a separate TEST bot token/admin, a separate test sheet or an external test-only workbook configured through `LOCAL_XLSX_PATH`, and a TEST HTTPS URL to exercise the Mini App in Telegram. Current source data has no usable `RoutePoints` sheet, so real route-point cards require route-point data even though the GPS/QR code paths are tested.
