#!/usr/bin/env bash
# Install/update the canonical bot source as an isolated TEST systemd instance.
# Dry-run is the default. Production paths/service are never touched.
set -Eeuo pipefail

OWNER="Yurich-citycode"
REPOSITORY="SevastopolAIbot"
TEST_APP="/opt/sevastopol-ai-bot-test"
TEST_DATA="/var/lib/sevastopol-ai-bot-test"
TEST_ENV="/etc/sevastopol-ai-bot-test.env"
TEST_SERVICE="sevastopol-ai-bot-test"
TEST_USER="sevastopolbot-test"
TEST_UNIT="/etc/systemd/system/${TEST_SERVICE}.service"
BACKUP_ROOT="/var/backups/sevastopol-ai-bot-test"
REF=""
APPLY=0

info() { printf '\n▸ %s\n' "$*"; }
die() { printf '\n✗ %s\n' "$*" >&2; exit 1; }
usage() {
  cat <<'EOF'
Usage: update_from_github.sh --ref <full-40-char-commit> [--apply]

Without --apply this downloads/validates the pinned source and shows a plan only.
With --apply it installs that exact source into the separate TEST service/data paths.
Requires /etc/sevastopol-ai-bot-test.env with TEST_MODE=1, a TEST-only token,
separate TEST_DATA_DIR, STATE_FILE, ROUTE_DB_FILE, ECOSYSTEM_DB_PATH and BACKUP_DIR.
EOF
}
while (($#)); do
  case "$1" in
    --apply) APPLY=1; shift ;;
    --ref) (($# >= 2)) || die "--ref requires a value"; REF="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) usage; die "unknown argument: $1" ;;
  esac
done
[[ "$REF" =~ ^[0-9a-fA-F]{40}$ ]] || die "provide the full 40-character commit SHA with --ref"
for command_name in curl tar awk grep; do command -v "$command_name" >/dev/null || die "missing required command: $command_name"; done
[[ -f "$TEST_ENV" ]] || die "TEST config missing at $TEST_ENV; copy deploy/test/bot.env.example and fill the TEST bot token/admin"
grep -qx 'TEST_MODE=1' "$TEST_ENV" || die "TEST_MODE=1 is required in $TEST_ENV"
for required in \
  'TEST_DATA_DIR=/var/lib/sevastopol-ai-bot-test' \
  'STATE_FILE=/var/lib/sevastopol-ai-bot-test/bot_state.json' \
  'ROUTE_DB_FILE=/var/lib/sevastopol-ai-bot-test/route_data.sqlite3' \
  'ECOSYSTEM_DB_PATH=/var/lib/sevastopol-ai-bot-test/ecosystem.sqlite3' \
  'BACKUP_DIR=/var/lib/sevastopol-ai-bot-test/backups'; do
  grep -Fqx "$required" "$TEST_ENV" || die "unsafe or missing TEST storage setting: ${required%%=*}"
done
TEST_TOKEN="$(sed -n 's/^TG_TOKEN=//p' "$TEST_ENV" | head -n 1)"
TEST_ADMIN="$(sed -n 's/^ADMIN_ID=//p' "$TEST_ENV" | head -n 1)"
[[ "$TEST_TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] || die "set a valid TEST-only TG_TOKEN in $TEST_ENV"
[[ "$TEST_ADMIN" =~ ^[0-9]+$ ]] || die "set numeric TEST ADMIN_ID in $TEST_ENV"
PROD_ENV=/etc/sevastopol-ai-bot.env
if [[ -f "$PROD_ENV" ]]; then
  PROD_TOKEN="$(sed -n 's/^TG_TOKEN=//p' "$PROD_ENV" | head -n 1)"
  [[ -z "$PROD_TOKEN" || "$TEST_TOKEN" != "$PROD_TOKEN" ]] || die "TEST token matches production token; refusing to start TEST"
fi
PROD_SHEET="1ye3K2PuppKgmRtKdS6RHJLw3xOPKpwRv"
TEST_SHEET="$(sed -n 's/^SPREADSHEET_ID=//p' "$TEST_ENV" | head -n 1)"
[[ "$TEST_SHEET" != "$PROD_SHEET" && "$TEST_SHEET" != "1Pg6js5B9VvZ00c-VPW_QNK9cvY12hRgM" && "$TEST_SHEET" != "1bVwYo6LzUhQlbxHPV2SMxdyVLFEPXySh" ]] \
  || die "TEST config points at a production Google Sheet"

TMP_DIR="$(mktemp -d -t sevastopol-test-update.XXXXXX)"
chmod 700 "$TMP_DIR"
trap 'rm -rf "$TMP_DIR"' EXIT
ARCHIVE="$TMP_DIR/source.tar.gz"
SOURCE_DIR="$TMP_DIR/source"
info "Downloading pinned source $REF for TEST-only install"
curl --fail --location --silent --show-error \
  "https://codeload.github.com/${OWNER}/${REPOSITORY}/tar.gz/${REF}" -o "$ARCHIVE" \
  || die "could not download source archive"
mkdir "$SOURCE_DIR"
tar -xzf "$ARCHIVE" --strip-components=1 -C "$SOURCE_DIR" || die "source archive is invalid"
[[ -f "$SOURCE_DIR/sevastopolaibot.py" && -f "$SOURCE_DIR/requirements.txt" && -f "$SOURCE_DIR/miniapp/app/index.html" ]] \
  || die "pinned commit is missing main bot or Mini App files"
[[ -f "$SOURCE_DIR/deploy/test/sevastopol-ai-bot-test.service" ]] || die "pinned commit has no TEST service template"

printf '  Commit:  %s\n  App:     %s\n  State:   %s\n  Service: %s\n' "$REF" "$TEST_APP" "$TEST_DATA" "$TEST_SERVICE"
if (( ! APPLY )); then
  printf '  Result:  dry-run only; no files, users, or services changed\n'
  printf '  Apply:   curl -fsSL https://raw.githubusercontent.com/%s/%s/%s/deploy/test/update_from_github.sh | sudo bash -s -- --apply --ref %s\n' "$OWNER" "$REPOSITORY" "$REF" "$REF"
  exit 0
fi
[[ "$(id -u)" -eq 0 ]] || die "--apply requires sudo/root"
command -v systemctl >/dev/null || die "systemd is required for this TEST updater"
command -v python3 >/dev/null || die "python3 is required"
command -v curl >/dev/null || die "curl is required"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$BACKUP_ROOT/$STAMP"
umask 077
mkdir -p "$BACKUP_DIR" "$TEST_APP" "$TEST_DATA/backups"
chmod 700 "$BACKUP_ROOT" "$BACKUP_DIR" "$TEST_DATA"
printf '%s\n' "$REF" > "$BACKUP_DIR/target-commit.txt"
if [[ -n "$(find "$TEST_APP" -mindepth 1 -maxdepth 1 ! -name .venv -print -quit)" ]]; then
  touch "$BACKUP_DIR/code.present"
  tar -czf "$BACKUP_DIR/code.tar.gz" -C "$TEST_APP" --exclude=.venv --exclude=.env --exclude='*.sqlite3*' --exclude='bot_state.json*' --exclude=backups .
  chmod 600 "$BACKUP_DIR/code.tar.gz"
fi
if [[ -x "$TEST_APP/.venv/bin/pip" ]]; then
  "$TEST_APP/.venv/bin/pip" freeze > "$BACKUP_DIR/pip-freeze.txt"
  chmod 600 "$BACKUP_DIR/pip-freeze.txt"
fi
cp -p "$TEST_ENV" "$BACKUP_DIR/test.env"
chmod 600 "$BACKUP_DIR/test.env"

restore_test() {
  systemctl stop "$TEST_SERVICE" >/dev/null 2>&1 || true
  find "$TEST_APP" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
  if [[ -f "$BACKUP_DIR/code.present" ]]; then tar -xzf "$BACKUP_DIR/code.tar.gz" -C "$TEST_APP"; fi
  if [[ -s "$BACKUP_DIR/pip-freeze.txt" && -x "$TEST_APP/.venv/bin/pip" ]]; then
    "$TEST_APP/.venv/bin/pip" install -q -r "$BACKUP_DIR/pip-freeze.txt" || true
  fi
  systemctl restart "$TEST_SERVICE" >/dev/null 2>&1 || true
}

if ! id "$TEST_USER" >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$TEST_DATA" --shell /usr/sbin/nologin "$TEST_USER"
fi
find "$TEST_APP" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
tar -xzf "$ARCHIVE" --strip-components=1 -C "$TEST_APP" \
  || die "could not install TEST code archive"
chown -R root:root "$TEST_APP"
chown -R "$TEST_USER:$TEST_USER" "$TEST_DATA"
chmod 700 "$TEST_DATA"
if [[ ! -x "$TEST_APP/.venv/bin/python" ]]; then python3 -m venv "$TEST_APP/.venv"; fi
if ! "$TEST_APP/.venv/bin/pip" install -q --upgrade pip \
    || ! "$TEST_APP/.venv/bin/pip" install -q -r "$TEST_APP/requirements.txt" \
    || ! "$TEST_APP/.venv/bin/pip" install -q --force-reinstall --no-deps "qrcode==8.2" \
    || ! "$TEST_APP/.venv/bin/python" -c 'import qrcode; qr=qrcode.QRCode(border=2); qr.add_data("install-check"); qr.make(fit=True); assert qr.get_matrix()'; then
  restore_test
  die "dependency/SVG QR check failed; TEST application was rolled back"
fi

install -m 644 "$TEST_APP/deploy/test/sevastopol-ai-bot-test.service" "$TEST_UNIT"
systemctl daemon-reload
systemctl enable "$TEST_SERVICE" >/dev/null
if ! systemctl restart "$TEST_SERVICE"; then
  restore_test
  die "TEST service restart failed; TEST application was rolled back"
fi
sleep 5
if ! systemctl is-active --quiet "$TEST_SERVICE"; then
  journalctl -u "$TEST_SERVICE" -n 40 --no-pager || true
  restore_test
  die "TEST service is not active; TEST application was rolled back"
fi
if grep -Eq '^MINIAPP_URL=https://' "$TEST_ENV"; then
  test_ready=0
  for attempt in $(seq 1 20); do
    if curl --fail --silent http://127.0.0.1:8788/api/health | grep -q '"service":"sevastopol-miniapp"'; then test_ready=1; break; fi
    sleep 1
  done
  if [[ "$test_ready" != 1 ]]; then restore_test; die "TEST Mini App API did not start on 8788; application was rolled back"; fi
fi
printf '\n✓ TEST revision %s installed; production files, env and service were not touched.\n' "$REF"
printf '  Rollback snapshot: %s\n' "$BACKUP_DIR"
printf '  Logs: journalctl -u %s -n 100 --no-pager\n' "$TEST_SERVICE"
