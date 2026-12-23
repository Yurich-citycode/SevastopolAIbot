#!/usr/bin/env bash
# Safe, one-command update from a public GitHub ref.
#
# Dry run (default):
#   sudo bash deploy/update_from_github.sh --ref <commit-or-tag>
# Apply only after an owner-approved deployment window:
#   sudo bash deploy/update_from_github.sh --apply --ref <commit-or-tag>
#
# Supports the systemd install.sh layout and a clean Docker/Git checkout.
# Never reads or prints secret values. Creates a mode-700 rollback snapshot.
set -Eeuo pipefail

OWNER="Yurich-citycode"
REPOSITORY="SevastopolAIbot"
REMOTE="https://github.com/${OWNER}/${REPOSITORY}.git"
REF="MinBot"
MODE="auto"
APP_DIR="/opt/sevastopol-ai-bot"
BACKUP_ROOT="/var/backups/sevastopol-ai-bot"
APPLY=0
SERVICE_STOPPED=0
CONTAINER_STOPPED=0

bold=$'\033[1m'; green=$'\033[32m'; yellow=$'\033[33m'; red=$'\033[31m'; reset=$'\033[0m'
info() { printf '\n%s▸%s %s\n' "$bold" "$reset" "$*"; }
ok() { printf '  %s✓%s %s\n' "$green" "$reset" "$*"; }
warn() { printf '  %s!%s %s\n' "$yellow" "$reset" "$*"; }
die() { printf '\n%s✗ %s%s\n' "$red" "$*" "$reset" >&2; exit 1; }
usage() {
  cat <<'EOF'
Usage: update_from_github.sh [--apply] [--ref REF] [--mode auto|systemd|docker] [--app-dir PATH]

Default is a non-mutating dry run. --apply is required to back up, update code,
rebuild/restart the bot, and verify that its service remains running.

For a systemd install, --app-dir defaults to /opt/sevastopol-ai-bot.
For a Docker Git checkout, pass the existing repository path with --app-dir.
EOF
}

while (($#)); do
  case "$1" in
    --apply) APPLY=1; shift ;;
    --ref) (($# >= 2)) || die "--ref requires a value"; REF="$2"; shift 2 ;;
    --mode) (($# >= 2)) || die "--mode requires a value"; MODE="$2"; shift 2 ;;
    --app-dir) (($# >= 2)) || die "--app-dir requires a value"; APP_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) usage; die "unknown argument: $1" ;;
  esac
done

[[ "$MODE" == auto || "$MODE" == systemd || "$MODE" == docker ]] || die "mode must be auto, systemd, or docker"
[[ "$REF" =~ ^[A-Za-z0-9._/-]+$ && "$REF" != *..* ]] || die "unsafe ref name"
for command_name in git curl tar; do command -v "$command_name" >/dev/null || die "missing required command: $command_name"; done

TMP_DIR="$(mktemp -d -t sevastopol-update.XXXXXX)"
chmod 700 "$TMP_DIR"
cleanup() {
  if (( SERVICE_STOPPED )); then
    systemctl start sevastopol-ai-bot >/dev/null 2>&1 || true
  fi
  if (( CONTAINER_STOPPED )); then
    (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml up -d bot) >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

resolve_ref() {
  if [[ "$REF" =~ ^[0-9a-fA-F]{40}$ ]]; then
    printf '%s' "${REF,,}"
    return
  fi
  local refs sha
  refs="$(git ls-remote "$REMOTE" "refs/heads/$REF" "refs/tags/$REF" "refs/tags/$REF^{}")" \
    || die "could not query GitHub ref; check server network access"
  sha="$(awk -v branch="refs/heads/$REF" -v tag="refs/tags/$REF^{}" -v plain="refs/tags/$REF" '$2==branch {b=$1} $2==tag {p=$1} $2==plain {t=$1} END {if (b) print b; else if (p) print p; else if (t) print t}' <<<"$refs")"
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || die "GitHub ref '$REF' was not found"
  printf '%s' "$sha"
}

info "Resolving GitHub ref '$REF'"
COMMIT="$(resolve_ref)"
printf '  Ref:       %s\n  Commit:    %s\n' "$REF" "$COMMIT"
ARCHIVE="$TMP_DIR/source.tar.gz"
SOURCE_DIR="$TMP_DIR/source"
curl --fail --location --silent --show-error \
  "https://codeload.github.com/${OWNER}/${REPOSITORY}/tar.gz/${COMMIT}" -o "$ARCHIVE" \
  || die "could not download source archive"
mkdir "$SOURCE_DIR"
tar -xzf "$ARCHIVE" --strip-components=1 -C "$SOURCE_DIR" \
  || die "downloaded source archive is invalid"
[[ -f "$SOURCE_DIR/sevastopolaibot.py" && -f "$SOURCE_DIR/install.sh" ]] \
  || die "selected ref does not contain the root server bot and installer"

if [[ "$MODE" == auto ]]; then
  if [[ -d "$APP_DIR/.git" || -f "$APP_DIR/.git" ]] && [[ -f "$APP_DIR/deploy/docker-compose.server.yml" ]]; then
    MODE=docker
  elif [[ -f "$APP_DIR/sevastopolaibot.py" ]] && command -v systemctl >/dev/null \
       && systemctl cat sevastopol-ai-bot >/dev/null 2>&1; then
    MODE=systemd
  else
    die "deployment type is ambiguous. Specify --mode and --app-dir; no files changed"
  fi
fi

case "$MODE" in
  systemd)
    [[ "$APP_DIR" == "/opt/sevastopol-ai-bot" ]] || warn "non-default systemd app path: $APP_DIR"
    [[ -f "$APP_DIR/sevastopolaibot.py" ]] || die "systemd app code not found at $APP_DIR"
    [[ -f /etc/sevastopol-ai-bot.env ]] || die "systemd env file missing; refusing to create or replace credentials"
    command -v systemctl >/dev/null || die "systemctl not available"
    systemctl cat sevastopol-ai-bot >/dev/null 2>&1 || die "systemd unit sevastopol-ai-bot not found"
    mode_label="systemd service sevastopol-ai-bot"
    SERVICE_ENV_FILE=/etc/sevastopol-ai-bot.env
    ;;
  docker)
    git -C "$APP_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "Docker mode needs an existing Git checkout"
    [[ -f "$APP_DIR/deploy/docker-compose.server.yml" ]] || die "Docker Compose file missing in $APP_DIR"
    [[ -f "$APP_DIR/.env" ]] || die "Docker .env missing; refusing to create or replace credentials"
    if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
      die "Docker Compose v2 not available"
    fi
    [[ "$(git -C "$APP_DIR" remote get-url origin 2>/dev/null || true)" == *"${OWNER}/${REPOSITORY}"* ]] \
      || die "origin remote is not the expected GitHub repository"
    [[ -z "$(git -C "$APP_DIR" status --porcelain --untracked-files=normal)" ]] \
      || die "working tree is not clean; commit or back up local code changes first"
    mode_label="Docker Compose bot container in $APP_DIR"
    SERVICE_ENV_FILE="$APP_DIR/.env"
    ;;
esac

env_value() {
  local key="$1" value
  value="$(grep -m1 -E "^[[:space:]]*\${key}=" "$SERVICE_ENV_FILE" | cut -d= -f2- || true)"
  value="\${value%if grep -Eq '^[[:space:]]*MINIAPP_URL=[[:space:]]*https://' "$SERVICE_ENV_FILE" \
   && grep -Eq '^[[:space:]]*MINIAPP_API_URL=[[:space:]]*https://' "$SERVICE_ENV_FILE"; then
  MINIAPP_EXPECTED=1
fi

printf '  Mode:      %s\n  Target:    %s\n' "$MODE" "$mode_label"
if (( MINIAPP_EXPECTED )); then
  printf '  Mini App:  HTTPS frontend and API configured; loopback health will be checked on port 8787\n'
else
  warn "Mini App API origin is not configured in the service environment; API health check will be skipped"
fi

if (( ! APPLY )); then
  warn "DRY RUN ONLY: no backup, checkout, build, or restart performed"
  printf '  To apply the pinned update: sudo bash deploy/update_from_github.sh --apply --ref %q --mode %q --app-dir %q\n' "$REF" "$MODE" "$APP_DIR"
  exit 0
fi

[[ "$(id -u)" -eq 0 ]] || die "--apply requires root (run through sudo)"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$BACKUP_ROOT/$STAMP"
umask 077
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_ROOT" "$BACKUP_DIR"
printf '%s\n' "$COMMIT" > "$BACKUP_DIR/target-commit.txt"

backup_code() {
  tar -czf "$BACKUP_DIR/code.tar.gz" -C "$APP_DIR" \
    --exclude=.venv --exclude=.env --exclude=bot_state.json --exclude='bot_state.json.*' \
    --exclude=backups --exclude=deploy/bot-state --exclude=alive-maps-service/data .
  chmod 600 "$BACKUP_DIR/code.tar.gz"
}

restore_systemd() {
  systemctl stop sevastopol-ai-bot >/dev/null 2>&1 || true
  find "$APP_DIR" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
  tar -xzf "$BACKUP_DIR/code.tar.gz" -C "$APP_DIR"
  cp -p "$BACKUP_DIR/service.env" /etc/sevastopol-ai-bot.env
  chmod 600 /etc/sevastopol-ai-bot.env
  if [[ -f "$BACKUP_DIR/data.present" ]]; then
    find /var/lib/sevastopol-ai-bot -mindepth 1 -maxdepth 1 -exec rm -rf {} +
    tar -xzf "$BACKUP_DIR/data.tar.gz" -C /var/lib/sevastopol-ai-bot
  else
    rm -rf /var/lib/sevastopol-ai-bot
  fi
  if [[ -s "$BACKUP_DIR/pip-freeze.txt" && -x "$APP_DIR/.venv/bin/pip" ]]; then
    "$APP_DIR/.venv/bin/pip" install -q -r "$BACKUP_DIR/pip-freeze.txt" || warn "package rollback was incomplete"
  fi
  systemctl restart sevastopol-ai-bot || true
  SERVICE_STOPPED=0
}

restore_docker() {
  (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml stop bot) || true
  git -C "$APP_DIR" checkout --detach "$OLD_COMMIT" || true
  if [[ -f "$BACKUP_DIR/data.present" ]]; then
    find "$APP_DIR/deploy/bot-state" -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2>/dev/null || true
    mkdir -p "$APP_DIR/deploy/bot-state"
    tar -xzf "$BACKUP_DIR/data.tar.gz" -C "$APP_DIR/deploy/bot-state" || warn "could not restore Docker bot-state snapshot"
  else
    rm -rf "$APP_DIR/deploy/bot-state"
  fi
  (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml build bot \
    && docker compose -f deploy/docker-compose.server.yml up -d bot) || true
  CONTAINER_STOPPED=0
}

if [[ "$MODE" == systemd ]]; then
  backup_code || die "could not make code backup"
  cp -p /etc/sevastopol-ai-bot.env "$BACKUP_DIR/service.env"
  chmod 600 "$BACKUP_DIR/service.env"
  if [[ -x "$APP_DIR/.venv/bin/pip" ]]; then
    "$APP_DIR/.venv/bin/pip" freeze > "$BACKUP_DIR/pip-freeze.txt" || die "could not record installed packages"
    chmod 600 "$BACKUP_DIR/pip-freeze.txt"
  fi
  systemctl stop sevastopol-ai-bot || die "could not stop bot for a consistent data backup"
  SERVICE_STOPPED=1
  if [[ -d /var/lib/sevastopol-ai-bot ]]; then
    touch "$BACKUP_DIR/data.present"
    if ! tar -czf "$BACKUP_DIR/data.tar.gz" -C /var/lib/sevastopol-ai-bot .; then
      systemctl start sevastopol-ai-bot >/dev/null 2>&1 || true
      die "could not back up bot state; service was started again"
    fi
    chmod 600 "$BACKUP_DIR/data.tar.gz"
  fi
  info "Applying the official systemd installer"
  if ! (cd "$SOURCE_DIR" && bash ./install.sh); then
    warn "installer failed; restoring previous application and data snapshot"
    restore_systemd
    die "update rolled back; protected backup: $BACKUP_DIR"
  fi
  if ! systemctl is-active --quiet sevastopol-ai-bot; then
    warn "service is not active; restoring previous application and data snapshot"
    restore_systemd
    die "update rolled back; protected backup: $BACKUP_DIR"
  fi
  SERVICE_STOPPED=0
else
  OLD_COMMIT="$(git -C "$APP_DIR" rev-parse HEAD)"
  printf '%s\n' "$OLD_COMMIT" > "$BACKUP_DIR/previous-commit.txt"
  cp -p "$APP_DIR/.env" "$BACKUP_DIR/docker.env"
  chmod 600 "$BACKUP_DIR/docker.env"
  (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml stop bot) || die "could not stop Docker bot for a consistent data backup"
  CONTAINER_STOPPED=1
  if [[ -d "$APP_DIR/deploy/bot-state" ]]; then
    touch "$BACKUP_DIR/data.present"
    if ! tar -czf "$BACKUP_DIR/data.tar.gz" -C "$APP_DIR/deploy/bot-state" .; then
      (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml up -d bot) >/dev/null 2>&1 || true
      CONTAINER_STOPPED=0
      die "could not back up Docker bot state; container was started again"
    fi
    chmod 600 "$BACKUP_DIR/data.tar.gz"
  fi
  if ! git -C "$APP_DIR" fetch --no-tags origin "$COMMIT"; then die "git fetch failed; no checkout performed"; fi
  if ! git -C "$APP_DIR" checkout --detach "$COMMIT"; then die "checkout failed; previous commit remains $OLD_COMMIT"; fi
  if ! (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml build bot \
        && docker compose -f deploy/docker-compose.server.yml up -d bot); then
    warn "Docker update failed; restoring previous code and state snapshot"
    restore_docker
    die "update rolled back; protected backup: $BACKUP_DIR"
  fi
  sleep 5
  container_status="$(docker compose -f "$APP_DIR/deploy/docker-compose.server.yml" ps --status running)"
  if ! grep -q alive-bot <<<"$container_status"; then
    warn "bot container is not running; restoring previous code and state snapshot"
    restore_docker
    die "update rolled back; protected backup: $BACKUP_DIR"
  fi
  CONTAINER_STOPPED=0
fi

if (( MINIAPP_EXPECTED )); then
  miniapp_ready=0
  for attempt in $(seq 1 20); do
    if curl --fail --silent http://127.0.0.1:8787/api/health | grep -q '"service":"sevastopol-miniapp"'; then
      miniapp_ready=1
      break
    fi
    sleep 1
  done
  if [[ "$miniapp_ready" != 1 ]]; then
    warn "Mini App API health check failed; restoring previous application"
    if [[ "$MODE" == systemd ]]; then restore_systemd; else restore_docker; fi
    die "update rolled back because configured Mini App API did not start; protected backup: $BACKUP_DIR"
  fi
fi

ok "update applied from $COMMIT"
ok "rollback snapshot: $BACKUP_DIR (mode 700)"
printf '  Logs: journalctl -u sevastopol-ai-bot -n 100 --no-pager (systemd) or docker compose -f %s/deploy/docker-compose.server.yml logs --tail=100 bot\n' "$APP_DIR"
\r'}"
  value="\${value#\"}"; value="\${value%\"}"
  value="\${value#\'}"; value="\${value%\'}"
  printf '%s' "$value"
}
if [[ "$MODE" == systemd ]]; then
  for data_key in STATE_FILE ROUTE_DB_FILE ECOSYSTEM_DB_PATH BACKUP_DIR; do
    data_value="$(env_value "$data_key")"
    if [[ -n "$data_value" && "$data_value" != /var/lib/sevastopol-ai-bot/* ]]; then
      die "$data_key points outside /var/lib/sevastopol-ai-bot; refusing an incomplete backup"
    fi
  done
fi

MINIAPP_EXPECTED=0
if grep -Eq '^[[:space:]]*MINIAPP_URL=[[:space:]]*https://' "$SERVICE_ENV_FILE" \
   && grep -Eq '^[[:space:]]*MINIAPP_API_URL=[[:space:]]*https://' "$SERVICE_ENV_FILE"; then
  MINIAPP_EXPECTED=1
fi

printf '  Mode:      %s\n  Target:    %s\n' "$MODE" "$mode_label"
if (( MINIAPP_EXPECTED )); then
  printf '  Mini App:  HTTPS frontend and API configured; loopback health will be checked on port 8787\n'
else
  warn "Mini App API origin is not configured in the service environment; API health check will be skipped"
fi

if (( ! APPLY )); then
  warn "DRY RUN ONLY: no backup, checkout, build, or restart performed"
  printf '  To apply the pinned update: sudo bash deploy/update_from_github.sh --apply --ref %q --mode %q --app-dir %q\n' "$REF" "$MODE" "$APP_DIR"
  exit 0
fi

[[ "$(id -u)" -eq 0 ]] || die "--apply requires root (run through sudo)"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$BACKUP_ROOT/$STAMP"
umask 077
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_ROOT" "$BACKUP_DIR"
printf '%s\n' "$COMMIT" > "$BACKUP_DIR/target-commit.txt"

backup_code() {
  tar -czf "$BACKUP_DIR/code.tar.gz" -C "$APP_DIR" \
    --exclude=.venv --exclude=.env --exclude=bot_state.json --exclude='bot_state.json.*' \
    --exclude=backups --exclude=deploy/bot-state --exclude=alive-maps-service/data .
  chmod 600 "$BACKUP_DIR/code.tar.gz"
}

restore_systemd() {
  systemctl stop sevastopol-ai-bot >/dev/null 2>&1 || true
  find "$APP_DIR" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
  tar -xzf "$BACKUP_DIR/code.tar.gz" -C "$APP_DIR"
  cp -p "$BACKUP_DIR/service.env" /etc/sevastopol-ai-bot.env
  chmod 600 /etc/sevastopol-ai-bot.env
  if [[ -f "$BACKUP_DIR/data.present" ]]; then
    find /var/lib/sevastopol-ai-bot -mindepth 1 -maxdepth 1 -exec rm -rf {} +
    tar -xzf "$BACKUP_DIR/data.tar.gz" -C /var/lib/sevastopol-ai-bot
  else
    rm -rf /var/lib/sevastopol-ai-bot
  fi
  if [[ -s "$BACKUP_DIR/pip-freeze.txt" && -x "$APP_DIR/.venv/bin/pip" ]]; then
    "$APP_DIR/.venv/bin/pip" install -q -r "$BACKUP_DIR/pip-freeze.txt" || warn "package rollback was incomplete"
  fi
  systemctl restart sevastopol-ai-bot || true
  SERVICE_STOPPED=0
}

restore_docker() {
  (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml stop bot) || true
  git -C "$APP_DIR" checkout --detach "$OLD_COMMIT" || true
  if [[ -f "$BACKUP_DIR/data.present" ]]; then
    find "$APP_DIR/deploy/bot-state" -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2>/dev/null || true
    mkdir -p "$APP_DIR/deploy/bot-state"
    tar -xzf "$BACKUP_DIR/data.tar.gz" -C "$APP_DIR/deploy/bot-state" || warn "could not restore Docker bot-state snapshot"
  else
    rm -rf "$APP_DIR/deploy/bot-state"
  fi
  (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml build bot \
    && docker compose -f deploy/docker-compose.server.yml up -d bot) || true
  CONTAINER_STOPPED=0
}

if [[ "$MODE" == systemd ]]; then
  backup_code || die "could not make code backup"
  cp -p /etc/sevastopol-ai-bot.env "$BACKUP_DIR/service.env"
  chmod 600 "$BACKUP_DIR/service.env"
  if [[ -x "$APP_DIR/.venv/bin/pip" ]]; then
    "$APP_DIR/.venv/bin/pip" freeze > "$BACKUP_DIR/pip-freeze.txt" || die "could not record installed packages"
    chmod 600 "$BACKUP_DIR/pip-freeze.txt"
  fi
  systemctl stop sevastopol-ai-bot || die "could not stop bot for a consistent data backup"
  SERVICE_STOPPED=1
  if [[ -d /var/lib/sevastopol-ai-bot ]]; then
    touch "$BACKUP_DIR/data.present"
    if ! tar -czf "$BACKUP_DIR/data.tar.gz" -C /var/lib/sevastopol-ai-bot .; then
      systemctl start sevastopol-ai-bot >/dev/null 2>&1 || true
      die "could not back up bot state; service was started again"
    fi
    chmod 600 "$BACKUP_DIR/data.tar.gz"
  fi
  info "Applying the official systemd installer"
  if ! (cd "$SOURCE_DIR" && bash ./install.sh); then
    warn "installer failed; restoring previous application and data snapshot"
    restore_systemd
    die "update rolled back; protected backup: $BACKUP_DIR"
  fi
  if ! systemctl is-active --quiet sevastopol-ai-bot; then
    warn "service is not active; restoring previous application and data snapshot"
    restore_systemd
    die "update rolled back; protected backup: $BACKUP_DIR"
  fi
  SERVICE_STOPPED=0
else
  OLD_COMMIT="$(git -C "$APP_DIR" rev-parse HEAD)"
  printf '%s\n' "$OLD_COMMIT" > "$BACKUP_DIR/previous-commit.txt"
  cp -p "$APP_DIR/.env" "$BACKUP_DIR/docker.env"
  chmod 600 "$BACKUP_DIR/docker.env"
  (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml stop bot) || die "could not stop Docker bot for a consistent data backup"
  CONTAINER_STOPPED=1
  if [[ -d "$APP_DIR/deploy/bot-state" ]]; then
    touch "$BACKUP_DIR/data.present"
    if ! tar -czf "$BACKUP_DIR/data.tar.gz" -C "$APP_DIR/deploy/bot-state" .; then
      (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml up -d bot) >/dev/null 2>&1 || true
      CONTAINER_STOPPED=0
      die "could not back up Docker bot state; container was started again"
    fi
    chmod 600 "$BACKUP_DIR/data.tar.gz"
  fi
  if ! git -C "$APP_DIR" fetch --no-tags origin "$COMMIT"; then die "git fetch failed; no checkout performed"; fi
  if ! git -C "$APP_DIR" checkout --detach "$COMMIT"; then die "checkout failed; previous commit remains $OLD_COMMIT"; fi
  if ! (cd "$APP_DIR" && docker compose -f deploy/docker-compose.server.yml build bot \
        && docker compose -f deploy/docker-compose.server.yml up -d bot); then
    warn "Docker update failed; restoring previous code and state snapshot"
    restore_docker
    die "update rolled back; protected backup: $BACKUP_DIR"
  fi
  sleep 5
  container_status="$(docker compose -f "$APP_DIR/deploy/docker-compose.server.yml" ps --status running)"
  if ! grep -q alive-bot <<<"$container_status"; then
    warn "bot container is not running; restoring previous code and state snapshot"
    restore_docker
    die "update rolled back; protected backup: $BACKUP_DIR"
  fi
  CONTAINER_STOPPED=0
fi

if (( MINIAPP_EXPECTED )); then
  miniapp_ready=0
  for attempt in $(seq 1 20); do
    if curl --fail --silent http://127.0.0.1:8787/api/health | grep -q '"service":"sevastopol-miniapp"'; then
      miniapp_ready=1
      break
    fi
    sleep 1
  done
  if [[ "$miniapp_ready" != 1 ]]; then
    warn "Mini App API health check failed; restoring previous application"
    if [[ "$MODE" == systemd ]]; then restore_systemd; else restore_docker; fi
    die "update rolled back because configured Mini App API did not start; protected backup: $BACKUP_DIR"
  fi
fi

ok "update applied from $COMMIT"
ok "rollback snapshot: $BACKUP_DIR (mode 700)"
printf '  Logs: journalctl -u sevastopol-ai-bot -n 100 --no-pager (systemd) or docker compose -f %s/deploy/docker-compose.server.yml logs --tail=100 bot\n' "$APP_DIR"
