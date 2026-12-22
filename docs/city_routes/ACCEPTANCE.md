# City Routes 2.0 — локальный результат и статус приёмки

## Реализовано в основном боте

| Требование | Результат | Проверка / ограничение |
|---|---|---|
| Постоянные Route_ID / Point_ID | редакционные ID используются для связей; Point_ID обязателен, дубли и некорректные точки отбрасываются; workbook preparer сохраняет существующие ID | core parser tests; заполнить ID в редакционной таблице |
| Статусы маршрута | опубликованные строки видны при наличии статуса; draft/archived скрыты | legacy sheet без колонки статуса остаётся видимым до миграции, чтобы не прятать старые карточки |
| Google Sheets cache | существующий фоновой refresh и TABLE_CACHE используются, RoutePoints подключён | Google Sheets не проверялась в этой среде; refresh уже существовал |
| Карточка маршрута/точки | тип перемещения, сезон, старт/финиш, предупреждения отображаются только когда заполнены; навигация и point view доступны | нужен manual visual QA с заполненным тестовым листом |
| GPS check-in и прогресс | индивидуальный радиус; Haversine; принятые/отклонённые попытки и уникальные посещения в SQLite | 5 тестов store + 66 проверок core; Telegram геопозицию вживую не отправляли |
| XP | config: start 5, point 20, completion 50, approved photo 15, approved note 10; дневной cap 300 сохранён | `ROUTE_XP_*`; XP начисляется только после durable check-in insert |
| Фото/заметки | записываются pending, публично не выводятся до решения; file_id хранится в SQLite | application logic добавлена; ручной Telegram поток не исполнялся |
| Модерация | `/routes_pending`, approve/reject, уведомление автора; одобренные материалы видны у точки | необходимо проверить с TEST-ботом и тестовой админ-учёткой |
| QR | случайный deep-link token, в БД только хэш, отзыв; `/start qr_...` ставит ожидающий GPS-check-in с методом qr | ссылка без GPS не выдаёт награду; физический QR не напечатан и не проверен камерой |
| Логирование | таблица analytics для открытий/попыток/успехов/отказов/QR/contributions/moderation; XP_Log append-only с уникальным source_id | не экспортируется автоматически в Google Sheets |
| Миграция | non-destructive XLSX preparer создаёт подготовленную копию и schema tabs | рабочая Google Sheet не менялась; нужно явное действие владельца |
| Сохранение основного бота | изменения внутри root-bot и его helpers, TEST-клон не затронут | требуется общий smoke-check сервера после отдельного согласования |

## Что было выполнено локально

- `python -m py_compile sevastopolaibot.py route_core.py route_store.py`
- `python tests/test_routes_core.py`: 66 проверок прошли.
- `python -m unittest discover -s tests -p 'test_route_store.py' -v`: 6 проверок SQLite (check-in idempotency, rejected attempt, private moderation, hashed/revocable QR, backup/erasure, integrity).
- `.venv/bin/python tests/test_carousels.py`: 224 проверок primary bot/callback/legacy compatibility.
- `.venv/bin/python -m unittest tests.test_routes_workbook -v`: 3 проверки XLSX preparer (source unchanged, stable IDs, required tabs).

Эти результаты — unit/local проверка, не Google Sheets интеграция, не Telegram E2E и не production verification.

## До production

1. Принять и протестировать на копии таблицы, назначить Route_ID, заполнить RoutePoints и published statuses.
2. Проверить SQLite-путь и backup/restore на TEST или staging. Не удалять существующий JSON state.
3. Проверить user and admin flows в отдельном Telegram TEST-боте, затем вручную проверить главный бот после отдельного разрешения на деплой.
4. Убедиться, что server updater указывает на опубликованный commit с root `sevastopolaibot.py` и `install.sh`; не использовать `main`, пока там нет нужного deployment contract.

Rollback: использовать backup, создаваемый `deploy/update_from_github.sh`; новая SQLite база и JSON state в `/var/lib` сохраняются отдельно от кода. Rollback не следует использовать как замену резервному копированию состояния.
