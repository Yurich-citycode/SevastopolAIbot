#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$ROOT/deploy/update_from_github.sh"

bash -n "$SCRIPT"
help="$(bash "$SCRIPT" --help)"
grep -q -- '--apply' <<<"$help"
grep -q -- '--ref' <<<"$help"
grep -q -- '--mode auto|systemd|docker' <<<"$help"
grep -q 'REF="MinBot"' "$SCRIPT"
grep -q 'systemctl stop sevastopol-ai-bot' "$SCRIPT"
grep -q 'docker compose -f deploy/docker-compose.server.yml stop bot' "$SCRIPT"
grep -q 'MINIAPP_API_URL' "$SCRIPT"
grep -q 'MINIAPP_HTTP_PORT' "$SCRIPT"
grep -q 'data_key in STATE_FILE ROUTE_DB_FILE ECOSYSTEM_DB_PATH BACKUP_DIR' "$SCRIPT"
grep -q 'is not configured; refusing to guess the live data path' "$SCRIPT"

if bash "$SCRIPT" --mode invalid >/dev/null 2>&1; then
  echo "invalid mode unexpectedly accepted" >&2
  exit 1
fi
if bash "$SCRIPT" --ref '../main' >/dev/null 2>&1; then
  echo "unsafe ref unexpectedly accepted" >&2
  exit 1
fi
printf 'Updater syntax/argument checks passed. No network or system changes made.\n'
