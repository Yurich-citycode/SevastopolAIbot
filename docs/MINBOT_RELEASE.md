# MinBot — релиз и обслуживание

## Каноническая версия

- Основная рабочая ветка проекта: `MinBot`.
- Production entrypoint остаётся в корне: `sevastopolaibot.py`; это сохраняет совместимость с действующей systemd-установкой `install.sh`.
- Основные сервисы: `ecosystem_http.py`, `ecosystem_store.py`, `route_store.py`; интерфейс — `miniapp/app/`.
- Состояние основного паспорта и XP остаётся в `bot_state.json`. Маршрутные данные и workflow-записи экосистемы хранятся в отдельных SQLite рядом с основным состоянием.
- `citycode_clone/` — изолированный legacy/TEST harness для старых сценариев. Это не production entrypoint; новые функции основного продукта добавляются в корневую реализацию.

## Ветки и публичный сайт

- `MinBot` — каноническая ветка разработки и релизов.
- `main` синхронизируется fast-forward с проверенной вершиной `MinBot` как совместимое зеркало. Настройку GitHub Default branch можно переключить вручную в Settings → Branches → Default branch → `MinBot`.
- `backup/*-20261223` — сохранённые исходные вершины прежних веток; не использовать для разработки.
- `pages-preview` пока остаётся источником GitHub Pages (`/docs`). Не удалять её, пока Settings → Pages не переведены на GitHub Actions и публикация сайта не проверена.
- Старые `Sergeich`, `arena/34896a7b-sevastopolaibot` и `testroutes09.12` сохранены до завершения приёмки. После переноса Pages и проверки всех уникальных изменений их можно архивировать/удалить отдельно.

## Обязательные проверки перед выпуском

1. GitHub Actions для точного commit SHA в `MinBot` должен завершиться успешно.
2. Запустить тот же commit на отдельном TEST-инстансе с отдельным Telegram-токеном и каталогом данных.
3. В Telegram проверить `/start`, профиль, паспорт, XP, события, GPS, QR, referral deep link, creator/venue/organizer кабинеты, модерацию, экспорт и удаление данных.
4. Проверить `MINIAPP_URL`, `MINIAPP_API_URL`, GitHub Actions variable `MINIAPP_API_URL` и HTTPS reverse proxy. API listener должен оставаться на loopback `127.0.0.1:8787`.
5. Проверить backup/restore TEST-состояния до production.

## Production updater

Скрипт `deploy/update_from_github.sh` по умолчанию использует ветку `MinBot`, но production-релиз нужно запускать по полному 40-символьному SHA успешного CI.

Скрипт:
- сначала выполняет dry-run, если не указан `--apply`;
- определяет поддерживаемый systemd install или Docker Git checkout;
- отказывается работать при неизвестной установке, грязном Docker checkout или нестандартных systemd data paths;
- сохраняет код, окружение, зависимости и состояние в защищённый каталог backup;
- останавливает сервис перед снимком данных, обновляет код и проверяет запуск;
- при ошибке восстановления возвращает предыдущую версию и данные.

Для стандартной systemd-установки ожидаются `/opt/sevastopol-ai-bot`, `/etc/sevastopol-ai-bot.env` и `/var/lib/sevastopol-ai-bot`. Docker Git checkout должен быть чистым и содержать `deploy/docker-compose.server.yml`; при нестандартном пути указывается `--app-dir`.

Пример команды dry-run и команды применения приведён в `deploy/DEPLOY.md`. Не использовать плавающий `main` ref для production; фиксировать точный SHA успешного CI.

## Ограничения приёмки

Зелёный GitHub CI проверяет код и автоматические сценарии, но не заменяет живую проверку Telegram WebView, настоящего GPS/камеры, reverse proxy, Google Sheets source parity и реального server restore. Эти пункты должны быть подтверждены на отдельном TEST-инстансе до production.

Изменения не должны менять утверждённую экономику CITY CODE v1.0, текущие XP-пороги, платёжные условия или существующие паспорта без отдельной миграции и сравнения до/после.
