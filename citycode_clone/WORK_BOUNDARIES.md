# Границы кода и окружений Sevastopol AI / CITY CODE

## Канонический код

- Единственный источник deployable-кода основного бота — файлы репозитория в корне: `sevastopolaibot.py`, общие backend-модули, `route_store.py`, `ecosystem_*.py`, `miniapp/`, `alive-maps-service/`.
- Основной entrypoint остаётся `python sevastopolaibot.py`, чтобы не менять существующие пути запуска и совместимость с серверной установкой.
- Тестовая и production-инстанции должны запускать один и тот же commit из корневого кода. Различаются только bot token, ENV, state/database paths, Google Sheets/test workbook, API port, domain и сервисный unit.
- Один Telegram token никогда не запускается в двух процессах одновременно.
- Все XP, начисления и legacy Passport thresholds основного бота остаются в его каноническом Passport state, пока отдельная миграция не прошла parity/restore acceptance.

## TEST и PROD

| Что | TEST | PROD |
|---|---|---|
| Код | тот же GitHub commit, корневой код | тот же GitHub commit, корневой код |
| Telegram token | отдельный тестовый bot token | существующий production token |
| ENV | отдельный файл TEST | текущий production env |
| Passport/XP state | отдельный тестовый файл | текущий production state |
| SQLite / route / ecosystem DB | отдельные тестовые пути | production paths |
| Google data | отдельная копия или bundled read-only snapshot | согласованный production source |
| API / HTTPS | test hostname, отдельный port | production hostname, loopback API |
| Backups | отдельный набор | отдельный production backup |

TEST не должен читать или изменять production workbook/state. Проверки изоляции — fail-closed. Платежи, публичные публикации и реальные выплаты в TEST выключены.

## Старый клон

`citycode_clone/` — историческая независимая копия кода, оставленная только для регрессионных сценариев и миграционного сравнения. Она не является вторым deployable source, не должна обновляться отдельно и не должна использоваться updater'ом для production. Перенос уникальных сценариев из неё в корневые сервисы выполняется только с тестами; до этого её тесты могут оставаться в CI как legacy regression suite.

## Mini App и Telegram

- Mini App — дополнительный интерфейс к тому же корневому backend, а не отдельная бизнес-база паспортов.
- Telegram passport/XP и его исторические правила остаются каноническими.
- API доступен только на loopback за HTTPS reverse proxy; Telegram initData валидируется сервером.
- GPS, QR, registration и redemption обязаны проверять роль/scope, срок действия, повторное использование и idempotency на сервере.

## Выпуск

1. Изменения проходят CI на конкретном commit.
2. Один pinned commit разворачивается в TEST из корневого кода; проводится Telegram WebView / bot acceptance, проверяется backup и restore.
3. Только после этого тот же commit может быть продвинут в production.
4. Production update — отдельное подтверждаемое действие оператора; updater делает backup и имеет rollback.
5. Нельзя менять production secrets, bot state, workbook или process в рамках работы над исходниками GitHub без отдельного доступа и явного релизного допуска.

## Неприемлемые действия

- Не удалять legacy-код, workbook, Pages source или ветки до фиксации baseline и проверки, что это не единственный источник нужных данных/сайта/тестов.
- Не использовать UI-кнопку как доказательство готовности backend-сценария.
- Не считать зелёный unit/CI прогоном доказательством реального Telegram E2E или production deploy.
