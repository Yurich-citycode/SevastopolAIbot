#!/usr/bin/env bash
# Разводит проект на два чистых репозитория без старой истории коммитов:
#   1) полный рабочий код (бот + карта + база + деплой) → в твой новый ПРИВАТНЫЙ GitHub
#   2) публичная витрина (README + suggest.html + alive-maps.html) → в ПУБЛИЧНЫЙ GitHub
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"

BOLD=$'\033[1m'; LIME=$'\033[38;5;154m'; RED=$'\033[31m'; OFF=$'\033[0m'
step() { printf "\n%s▸ %s%s\n" "$BOLD" "$*" "$OFF"; }
ok()   { printf "  %s✓%s %s\n" "$LIME" "$OFF" "$*"; }
die()  { printf "\n%s✗ %s%s\n" "$RED" "$*" "$OFF"; exit 1; }

command -v git >/dev/null 2>&1 || die "Нужен git"

printf "%sSevastopol AI — разделение на приватный и публичный GitHub%s\n\n" "$BOLD" "$OFF"

read -r -p "1. Ссылка на твой НОВЫЙ ПРИВАТНЫЙ репозиторий (Enter — пропустить и обновить только публичную витрину): " PRIVATE_URL

read -r -p "2. Ссылка на ПУБЛИЧНЫЙ репозиторий (Enter = https://github.com/Yurich-citycode/SevastopolAIbot.git, '-' = пропустить): " PUBLIC_URL
PUBLIC_URL="${PUBLIC_URL:-https://github.com/Yurich-citycode/SevastopolAIbot.git}"

if [ -z "$PRIVATE_URL" ] && [ "$PUBLIC_URL" = "-" ]; then
  die "Оба шага пропущены — нечего заливать"
fi
if [ -n "$PRIVATE_URL" ] && [ "$PRIVATE_URL" = "$PUBLIC_URL" ]; then
  die "Ссылки на приватный и публичный репозиторий должны быть разными"
fi

GIT_NAME="$(git config user.name || true)"
GIT_EMAIL="$(git config user.email || true)"
[ -n "$GIT_NAME" ] || GIT_NAME="Yurich-citycode"
if [ -z "$GIT_EMAIL" ]; then
  read -r -p "3. Твой email от GitHub (для подписи коммита): " GIT_EMAIL
  [ -n "$GIT_EMAIL" ] || GIT_EMAIL="Yurich-citycode@users.noreply.github.com"
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# ── 1. Приватный (полный рабочий проект без папки витрины и старого .git) ──
if [ -n "$PRIVATE_URL" ]; then
  step "Собираю приватную рабочую версию"
  PRIV_DIR="$WORK/private"
  mkdir -p "$PRIV_DIR"
  tar -C "$ROOT" \
    --exclude=.git \
    --exclude=.venv \
    --exclude=venv \
    --exclude=__pycache__ \
    --exclude=.env \
    --exclude=bot_state.json \
    --exclude=backups \
    --exclude=public-version \
    --exclude=SPLIT_REPOS.bat \
    --exclude=MAKE_SERVER_ZIP.bat \
    --exclude=tools/publish_repos.sh \
    --exclude=tools/publish_repos.ps1 \
    -cf - . | tar -C "$PRIV_DIR" -xf -

  (
    cd "$PRIV_DIR"
    git init -q -b main
    git config user.name "$GIT_NAME"
    git config user.email "$GIT_EMAIL"
    git add .
    git commit -q -m "Sevastopol AI Bot & Alive Maps"
    git remote add origin "$PRIVATE_URL"
    git push -u --force origin main
  )
  ok "Приватный репозиторий залит: $PRIVATE_URL"
fi

# ── 2. Публичный (только витрина из public-version/) ──
if [ "$PUBLIC_URL" != "-" ]; then
  step "Собираю публичную витрину"
  PUB_DIR="$WORK/public"
  mkdir -p "$PUB_DIR"
  cp -R "$ROOT/public-version/." "$PUB_DIR/"

  (
    cd "$PUB_DIR"
    git init -q -b main
    git config user.name "$GIT_NAME"
    git config user.email "$GIT_EMAIL"
    git add .
    git commit -q -m "Sevastopol AI — веб-витрина и прототип Alive Maps"
    git remote add origin "$PUBLIC_URL"
    git push -u --force origin main
  )
  ok "Публичный репозиторий обновлён: $PUBLIC_URL"
fi

printf "\n%s%sГотово!%s\n" "$BOLD" "$LIME" "$OFF"
printf "  • В приватном репо — весь рабочий бот, база и карта (1 чистый коммит от твоего имени).\n"
printf "  • В публичном репо — только витрина (README, suggest.html, alive-maps.html).\n"
printf "  • На GitHub публичного репо зайди во вкладку Branches и удали старые ветки, кроме main.\n"
