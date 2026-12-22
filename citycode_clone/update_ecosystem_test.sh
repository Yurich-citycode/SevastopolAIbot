#!/usr/bin/env bash
# Update ONLY the isolated ecosystem TEST web service at a pinned commit.
# This script intentionally refuses the existing production bot install path.
set -Eeuo pipefail

REF=""
APP_DIR="/opt/sevastopol-ecosystem-test"
BRANCH="arena/34896a7b-sevastopolaibot"
REMOTE="https://github.com/Yurich-citycode/SevastopolAIbot.git"
usage(){ echo "Usage: $0 --ref <full-40-char-commit-sha> [--app-dir /opt/sevastopol-ecosystem-test]"; }
while (($#)); do
  case "$1" in
    --ref) (($#>=2)) || { usage; exit 2; }; REF="$2"; shift 2;;
    --app-dir) (($#>=2)) || { usage; exit 2; }; APP_DIR="$2"; shift 2;;
    -h|--help) usage; exit 0;;
    *) usage; exit 2;;
  esac
done
[[ "$REF" =~ ^[0-9a-fA-F]{40}$ ]] || { echo "ERROR: pass a full pinned commit SHA" >&2; exit 2; }
command -v realpath >/dev/null || { echo "ERROR: missing realpath" >&2; exit 1; }
APP_DIR="$(realpath -m "$APP_DIR")"
[[ "$APP_DIR" != "/opt/sevastopol-ai-bot" && "$APP_DIR" != "/opt/sevastopol-ai-bot/"* ]] || { echo "ERROR: refusing the production bot path" >&2; exit 2; }
[[ "$APP_DIR" == /opt/sevastopol-ecosystem-test || "$APP_DIR" == /opt/sevastopol-ecosystem-test/* ]] || { echo "ERROR: TEST app must stay below /opt/sevastopol-ecosystem-test" >&2; exit 2; }
for tool in git docker curl; do command -v "$tool" >/dev/null || { echo "ERROR: missing $tool" >&2; exit 1; }; done
docker compose version >/dev/null

if [[ ! -d "$APP_DIR/.git" && ! -f "$APP_DIR/.git" ]]; then
  mkdir -p "$(dirname "$APP_DIR")"
  git clone --no-checkout "$REMOTE" "$APP_DIR"
fi
[[ "$(git -C "$APP_DIR" remote get-url origin 2>/dev/null || true)" == *"Yurich-citycode/SevastopolAIbot"* ]] || { echo "ERROR: unexpected repository origin" >&2; exit 1; }
git -C "$APP_DIR" fetch --quiet origin "$BRANCH"
git -C "$APP_DIR" cat-file -e "$REF^{commit}" || { echo "ERROR: requested commit is not available in this clone" >&2; exit 1; }
[[ -f "$APP_DIR/citycode_clone/docker-compose.ecosystem-test.yml" ]] || { echo "ERROR: pinned commit has no ecosystem TEST compose file" >&2; exit 1; }
[[ -f "$APP_DIR/citycode_clone/.env.ecosystem-test" ]] || { echo "ERROR: missing private citycode_clone/.env.ecosystem-test" >&2; exit 1; }
[[ -z "$(git -C "$APP_DIR" status --porcelain --untracked-files=all)" ]] || { echo "ERROR: TEST checkout has local changes; back them up first" >&2; exit 1; }

COMPOSE=(docker compose -f "$APP_DIR/citycode_clone/docker-compose.ecosystem-test.yml")
if ! "${COMPOSE[@]}" ps --status running 2>/dev/null | grep -q ecosystem-test; then
  echo "ERROR: ecosystem TEST service is not already running; use the initial setup runbook first" >&2
  exit 1
fi
OLD="$(git -C "$APP_DIR" rev-parse HEAD)"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
# Snapshot SQLite through SQLite's online backup API so WAL data is included.
"${COMPOSE[@]}" exec -T ecosystem-test python -c 'import os,sqlite3; os.makedirs("/data/backups",exist_ok=True); src=sqlite3.connect("/data/ecosystem-test.sqlite3"); dst=sqlite3.connect("/data/backups/ecosystem-'"$STAMP"'.sqlite3"); src.backup(dst); dst.close(); src.close()'

echo "Backed up dedicated ecosystem TEST database inside its named volume (timestamp $STAMP)."
git -C "$APP_DIR" checkout --detach "$REF"
rollback(){
  echo "ERROR: TEST update failed; restoring code to $OLD" >&2
  git -C "$APP_DIR" checkout --detach "$OLD" || true
  (cd "$APP_DIR" && docker compose -f citycode_clone/docker-compose.ecosystem-test.yml up -d --build ecosystem-test) || true
}
if ! (cd "$APP_DIR" && docker compose -f citycode_clone/docker-compose.ecosystem-test.yml build ecosystem-test); then rollback; exit 1; fi
if ! (cd "$APP_DIR" && docker compose -f citycode_clone/docker-compose.ecosystem-test.yml up -d --no-deps ecosystem-test); then rollback; exit 1; fi
healthy=0
for attempt in $(seq 1 30); do
  if curl --fail --silent http://127.0.0.1:8787/api/health; then healthy=1; break; fi
  sleep 2
done
if [[ "$healthy" != 1 ]]; then rollback; exit 1; fi
printf '\nTEST service updated to %s. No production bot was stopped or changed.\n' "$REF"
