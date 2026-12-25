# Isolated TEST instance (same bot code, separate runtime)

The repository root is the single source of bot code. The TEST bot is not a second edited copy: install the exact same GitHub commit into `/opt/sevastopol-ai-bot-test`, but run it with `/etc/sevastopol-ai-bot-test.env`, a separate systemd unit, token, database, and data directory. Production remains in `/opt/sevastopol-ai-bot` with `/etc/sevastopol-ai-bot.env` and its own state.

## Safety defaults

- `TEST_MODE=1` refuses the production Google Sheets IDs. With an empty `SPREADSHEET_ID`, configure a separate test-only file with `LOCAL_XLSX_PATH` under `/var/lib/sevastopol-ai-bot-test`; the repository no longer bundles a workbook. Without a test sheet or external test file, data loading fails explicitly rather than using production data.
- Passport JSON, route SQLite, ecosystem SQLite, and backups must remain under `/var/lib/sevastopol-ai-bot-test`; the app refuses TEST paths outside that tree or a tree overlapping production storage.
- TEST Mini App uses port `8788` (production uses `8787`) and has no button until its own HTTPS URL is configured.
- Use a separate Telegram test-bot token and test administrators. Do not copy the production `.env` or production data into this instance.
- The test unit is `sevastopol-ai-bot-test.service`; it must never replace or restart `sevastopol-ai-bot.service`.

## Configuration template

Copy `bot.env.example` to `/etc/sevastopol-ai-bot-test.env`, fill only the test token and test admin ID, then set mode `600`. Keep `SPREADSHEET_ID` empty unless there is a separate test workbook. When using an external test snapshot, set `LOCAL_XLSX_PATH=/var/lib/sevastopol-ai-bot-test/test-data.xlsx` and place that file there with read access for the service user. The sample systemd unit is `sevastopol-ai-bot-test.service`; its code directory is `/opt/sevastopol-ai-bot-test` and data directory is `/var/lib/sevastopol-ai-bot-test`.

## Update TEST from GitHub

A separate updater downloads the exact same root source commit into the TEST app directory; it never writes to production paths or restarts the production unit. It defaults to a dry run. The TEST config and systemd service must be set up first:

```bash
REF='<full 40-character commit SHA>'
set -o pipefail
curl -fsSL "https://raw.githubusercontent.com/Yurich-citycode/SevastopolAIbot/$REF/deploy/test/update_from_github.sh" | sudo bash -s -- --ref "$REF"
```

If the dry-run plan is correct, apply that same pinned revision:

```bash
REF='<same full SHA>'
set -o pipefail
curl -fsSL "https://raw.githubusercontent.com/Yurich-citycode/SevastopolAIbot/$REF/deploy/test/update_from_github.sh" | sudo bash -s -- --apply --ref "$REF"
```

The script checks that the TEST token differs from the production token (if present), rejects production sheet IDs, installs only to `/opt/sevastopol-ai-bot-test`, and manages only `sevastopol-ai-bot-test.service`. A backup of the prior TEST code is kept for rollback. It does not create the test bot token or test Google Sheet; those must be supplied by the owner/operator. Do not treat a local dry run as proof that this TEST service has been installed on Vadik's server.

## Release sequence

1. Deploy a pinned commit to the TEST directory/service only.
2. Run the automated suite and verify the test bot (and, when configured, its Mini App through a TEST HTTPS URL).
3. Only after acceptance, deploy the same pinned commit to production with the production updater in `../update_from_github.sh`.
