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

До завершения аудита не удалять:

- `Sergeich`: содержит отличающуюся Excel-базу и старые изменения кода; необходимо сравнить таблицу с корневым `Sevastopol AI База.xlsx`.
- `testroutes09.12`: содержит прототип City Routes 2.0, тестовую копию бота и архивы исходных версий.
- `pages-preview`: содержит старую разметку и preview Mini App; сохранить до окончательной проверки нужных отличий.

Резервные пары `backup/Sergeich-20261223`, `backup/pages-preview-20261223` и `backup/testroutes09-20261223` указывают на те же commit SHA, что и соответствующие старые ветки. `backup/arena-20261223` и `backup/main-20261223` не имеют уникальных коммитов впереди `MinBot`. Удаление выполнять только после финальной проверки, что эти ссылки больше не нужны.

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

## Контрольная точка 24 декабря 2026 года

Production был обновлён до `5c96b34bd7ada53e7273180a350d7838403e0976`. После обновления проверены активность systemd-сервиса, ответ Mini App API, SQLite integrity, миграции `[2, 3]` и индекс `roles_one_active_global_user`. Проверка завершилась успешно. Эта запись фиксирует состояние на указанную дату; перед следующими действиями нужно сверять фактический SHA и статус сервера.
