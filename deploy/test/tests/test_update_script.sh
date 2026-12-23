#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
SCRIPT="$ROOT/deploy/test/update_from_github.sh"
bash -n "$SCRIPT"
help="$(bash "$SCRIPT" --help)"
grep -q -- '--ref <full-40-char-commit>' <<<"$help"
grep -q -- 'shows a plan only' <<<"$help"
if bash "$SCRIPT" --ref '../main' >/dev/null 2>&1; then
  echo "unsafe TEST ref unexpectedly accepted" >&2
  exit 1
fi
printf 'TEST updater syntax/argument checks passed. No network or system changes made.\n'
