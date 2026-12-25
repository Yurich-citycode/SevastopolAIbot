# MinBot — релиз и обслуживание

## Каноническая версия

- Основная рабочая ветка разработки — `MinBot`.
- Основной entrypoint production-бота — корневой `sevastopolaibot.py`. Не переносить его без одновременного изменения установщика и deployment scripts.
- Серверные модули City Passport: `ecosystem_http.py`, `ecosystem_store.py`, `ecosystem_passport_rules.py`.
- Маршруты: `route_core.py` и `route_store.py`.
- Frontend Mini App: `miniapp/app/`.
- Основные данные паспорта и XP остаются в `bot_state.json`; дополнительные процессы Mini App и маршрутов хранятся в SQLite рядом с файлом состояния.
- `citycode_clone/` — изолированный legacy/TEST-клон. Он не является production entrypoint, но его сценарии пока входят в CI.

## Ветки и GitHub Pages

- `MinBot` — ветка разработки и подготовки релизов.
- `main` — default branch и зеркало проверенного commit SHA из `MinBot`. Не вести в ней самостоятельную разработку.
- После проверки изменений `main` синхронизируется fast-forward до той же вершины `MinBot`.
- Workflow `.github/workflows/publish-miniapp-pages.yml` собирает сайт из `miniapp/app/`, создаёт `api-config.js` из repository variable `MINIAPP_API_URL` и публикует GitHub Pages.
- Workflow запускается при push в `main` и вручную через `workflow_dispatch`. Изменения в `MinBot` сами по себе не публикуются, пока проверенный commit не синхронизирован в `main`.
- Текущий адрес Mini App: `https://yurich-citycode.github.io/SevastopolAIbot/`.
- `pages-preview` — историческая ветка прежнего preview сайта. Она больше не является исходной веткой текущей сборки и не нужна для регулярной публикации.

## Старые ветки и архивы

Старые ветки пока сохранены, но больше не используются для разработки:

- `Sergeich` — содержит семь уникальных исторических коммитов и старые изменения основного бота; рабочая XLSX-база из текущего снимка удалена. Точный branch audit приведён в [REPOSITORY_MAP.md](REPOSITORY_MAP.md).
- `testroutes09.12` — исторический прототип City Routes 2.0, Colab-копия и архивные версии бота; рабочая XLSX-база из текущего снимка удалена.
- `pages-preview` — старая разметка Mini App; текущая публикация берётся из `miniapp/app/`.
- Резервные ветки `backup/*-20261223` синхронизированы с очищенными снимками там, где они дублировали исторические ветки. `backup/arena-20261223` также очищена от рабочей XLSX-базы.

Проверка всех 10 текущих веток не нашла `Sevastopol AI База.xlsx`. `Sevastopol AI Архив событий.xlsx` оставлен. В прежних Git-коммитах старые blobs рабочей базы остаются, так как перепись истории не выполнялась.

Полная карта папок и текущее состояние аудита: [REPOSITORY_MAP.md](REPOSITORY_MAP.md).

## Порядок разработки и релиза

1. Создать короткоживущую ветку от актуального `MinBot`.
2. Вносить одну логическую группу изменений.
3. Открыть PR в `MinBot`; дождаться успешного GitHub Actions.
4. Проверить diff и только затем слить PR в `MinBot`.
5. Синхронизировать `main` fast-forward до точно того же SHA. Проверить тестовый workflow и публикацию Pages.
6. Обновлять production по полному 40-символьному SHA, а не по плавающей ссылке на ветку.

Для изменений с риском для пользовательских данных или схемы SQLite сначала нужна отдельная приёмка на изолированном TEST-инстансе. Нельзя считать зелёный CI заменой живой проверки Telegram, GPS, камеры, reverse proxy и процедуры восстановления из backup.

## Production updater

Для стандартной systemd-установки используются:

- код: `/opt/sevastopol-ai-bot`;
- окружение: `/etc/sevastopol-ai-bot.env`;
- постоянные данные: `/var/lib/sevastopol-ai-bot`;
- сервис: `sevastopol-ai-bot`;
- Mini App API на loopback: `127.0.0.1:8787`.

Скрипт `deploy/update_from_github.sh`:

- по умолчанию делает dry-run; применение требует `--apply`;
- работает по закреплённому commit SHA;
- создаёт backup кода, окружения, зависимостей и постоянных данных;
- проверяет запуск и health endpoint;
- при неуспешном обновлении предусматривает откат.

Пример команды и варианты установки описаны в [deploy/DEPLOY.md](../deploy/DEPLOY.md).

## Внешняя резервная копия Google Sheets

Рабочая таблица `Sevastopol AI База.xlsx` больше не хранится в GitHub. Google Sheets остаётся основным источником данных. Если нужна работа без доступа к Google Sheets, держите XLSX отдельно от репозитория.

Для production systemd-установки с абсолютным `STATE_FILE=/var/lib/sevastopol-ai-bot/bot_state.json` бот автоматически ищет резервную копию по пути:

`/var/lib/sevastopol-ai-bot/Sevastopol AI База.xlsx`

Можно задать другой путь через `LOCAL_XLSX_PATH` в `/etc/sevastopol-ai-bot.env`. Файл должен быть читаем пользователем службы `sevastopolbot`.

**Перед следующим production-обновлением** оператор сервера должен положить актуальный XLSX из Google Drive/локальной копии в постоянный каталог `/var/lib/sevastopol-ai-bot` (или указать `LOCAL_XLSX_PATH`). Не класть его только в `/opt/sevastopol-ai-bot`: updater заменяет кодовый каталог при обновлении. Сам сервер в рамках удаления файла из GitHub не обновляется.

Для отдельного TEST-инстанса используйте только отдельный тестовый XLSX под `/var/lib/sevastopol-ai-bot-test`, либо отдельную тестовую Google-таблицу. Не подключайте к TEST production workbook как источник данных.

## Контрольная точка 24 декабря 2026 года

Production был обновлён до `5c96b34bd7ada53e7273180a350d7838403e0976`. После обновления проверены активность systemd-сервиса, ответ Mini App API, SQLite integrity, миграции `[2, 3]` и индекс `roles_one_active_global_user`. Проверка завершилась успешно. Эта запись фиксирует состояние на указанную дату; перед следующими действиями нужно сверять фактический SHA и статус сервера.
