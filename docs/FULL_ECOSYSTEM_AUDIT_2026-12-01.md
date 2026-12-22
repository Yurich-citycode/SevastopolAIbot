# Sevastopol AI / CITY CODE — аудит по Master Specification

**Срез кода:** локальный TEST-контур и GitHub-ветка `arena/34896a7b-sevastopolaibot` (удалённая вершина на момент аудита — `500e703`).

**Дата аудита:** 2026-12-01. В приложенном PDF указана версия от **2026-12-22**, дата позже даты аудита; содержание принято как заданный scope, но перед production-приёмкой дату/версию ТЗ нужно подтвердить.
**Цель:** зафиксировать доказанное состояние, не считать кнопку/мокап работающей функцией и не менять production.

## 1. Границы и доступные доказательства

Получены: исходники корня и `citycode_clone/`, Python-модули и тесты, Docker/deploy scripts, Mini App-прототип, обе локальные XLSX-копии и приложенный PDF. Google Drive-копия книги прочитана **только для аудита**. Не получены: доступ к процессу/файлам/логам production-сервера, секреты, история deploy, runtime-версия на сервере, Apps Script/права Google Sheets, активный `bot_state.json`, резервные копии сервера.

Следовательно, этот документ подтверждает состояние кода и доступной книги, но не утверждает, что конкретный production-процесс сейчас запущен именно на этой версии. Сервер не опрашивался и не изменялся.

Статусы:
- **Работает (тест)** — путь есть и проверен существующим сценарием; это не равняется подтверждённому production E2E.
- **Частично** — работающий поднабор, но требования ТЗ не покрыты целиком.
- **Сломано / конфликт с ТЗ** — экран/ветка прямо не выполняет ожидаемый сценарий либо правило противоречит ТЗ.
- **Нет** — реализации не найдено.
- **Неизвестно** — для заключения нужен runtime/внешний доступ.

## 2. Краткая карта архитектуры

```text
Telegram → aiogram 3.x → sevastopolaibot.py (монолитный router + бизнес-правила)
                         ├─ Google/XLSX read → in-memory TABLE_CACHE
                         ├─ JSON bot_state.json → паспорта, XP, referrals, аналитика,
                         │                         события, маршруты, CITY CODE
                         ├─ alive_map.py → отдельный Alive Maps HTTP/Docker сервис
                         └─ static Mini App / design prototypes (отдельный пакет)
```

- Корневая версия: `sevastopolaibot.py` + корневые `route_core.py`, `events_hub.py`, `city_intel.py`, `db_health.py`, `alive_map.py`, `card_art.py`.
- Тестовая копия: `citycode_clone/sevastopolaibot.py` и копии части модулей, плюс `citycode_core.py`, `citycode_access.py`, `citycode_api.py`, `citycode_ui.py`, `miniapp/`.
- **Дублирование исходника подтверждено:** test clone имеет отдельную копию бота; в ней присутствует City Code 2.0, отсутствующий в корневой версии. Это две расходящиеся реализации, а не единый backend с конфигурацией TEST/PROD.
- Основная транзакционная модель — JSON на диске, а не SQLite/PostgreSQL. Google Sheets/XLSX используется как редакционная выгрузка/кэш, но бот не пишет в неё транзакции.
- Mini App API-модуль есть как Python-класс, но HTTP-сервер/роуты, запускаемые ботом, не обнаружены; frontend не подключён к реальному API.

## 3. Матрица функций ТЗ

| Feature_ID / функция | Статус | Доказательство в коде / тесте | Дефект, риск или граница |
|---|---|---|---|
| F01 Главный бот, `/start`, базовое меню | **Частично** | `citycode_clone/sevastopolaibot.py:4714+`; `get_main_inline_kb`; тест `test_carousels.py` | Меню/кнопки — основной поддерживаемый Telegram UI. HTML `sendWidget` оставлен необязательным; при отсутствии widget методов startup не блокируется и `/start` уходит в fallback. Изменение проверено локально сценариями, не живым Telegram. Реальный процесс production не проверен. |
| F02 Каталог «Где поесть» | **Частично** | `get_places_from_sheet`, `show_food_menu`, `show_food_filter_menu`, `create_carousel_card`, `tests/test_carousels.py` (224 проверки) | Поиск, категории, карусель, случайный выбор, ссылки/координаты покрыты тестами. Нет стабильного `Venue_ID/Branch_ID`; карточки привязаны к строкам/индексам/названиям. Ветки одного бренда не являются отдельными сущностями в модели. |
| F03 Локации | **Частично** | `show_locations_menu`, `show_location_category/page`, `route_core.py`; тест каруселей | Категории и карточки работают. Нет `Location_ID`, сезонности, доступности, `last_verified_at`, пользовательских заметок/фото и настроек приватности. Callback страниц зависит от категории/индекса. |
| F04 Маршруты и RoutePoints | **Частично** | `route_core.py`, `route_checkin`, `handle_user_location`; `tests/test_routes_core.py` (66) и `test_carousels.py` | Каталог и GPS-чек-ин точек работают в unit/scenario-тестах при наличии `RoutePoints`. В фактической книге листа `RoutePoints` нет. Точка маршрута/QR не интегрирована в живой поток. Не все требуемые поля/предупреждения/сезонность есть. |
| F05 QR check-in | **Сломано / не подключено** | `route_core.py` содержит генерацию/парсинг токена и unit-тесты; callback `rt_qr|...` в `_route_callback` | Пользователю прямо отвечает «QR-коды заработают чуть позже». Сгенерированный токен не является полным workflow: выдача/срок/отзыв/хэш и callback-обработка не связаны. QR replay/TTL не доказаны. |
| F06 Живая карта / маршрутизация | **Частично; production неизвестен** | `alive_map.py`, `alive-maps-service/`, `deploy/DEPLOY.md`, Compose | Бот умеет найти сервис и запросить сравнение маршрутов; отдельный backend описан Docker-конфигом. Фактическая доступность сервиса, тайлов, графа и публичного HTTPS на сервере не проверена. Маршруты приложения не являются check-in-системой ТЗ. |
| F07 События/афиша | **Частично** | `events_hub.py`, `show_events_menu`, `handle_report_event/decision`, `tests/test_carousels.py` | Есть фильтр предстоящих событий, импорт/разбор пересланных постов и ручная модерация. Нет регистрации/лимита мест/no-show/check-in/назначенного организатора/реферальной квалификации и полноценного статуса Event lifecycle. `Event_ID` не является полем исходной таблицы. |
| F08 City Passport | **Частично** | `build_passport_view`, `migrate_passport`, `create_passport_if_not_exists`, `citycode_ui.py` | Реальны Telegram ID, номер, имя, XP/ранг/статус/срок, базовый XP-log/referral. Нет вкладок «Активность/Достижения/Мои отметки/вклады/события/доступы», полноценной истории и privacy-настроек; avatar по согласию не реализован. Mini App-карточка не подключена к API. |
| F09 XP, уровни, ранги, награды | **Частично** | `XP_LEVELS`, `XP_RANKS`, `award_activity_xp`, `award_verified_xp`, `_log_xp`; tests `citycode_scenarios.py`, `test_carousels.py` | Текущие пороги/ограничения покрыты сценариями; правила существующей системы сохранены. Баланс и короткий журнал (`xp_log`, ограничен 50) хранятся в JSON, нет отдельного полного immutable `XP_Ledger`, транзакции, компенсирующих записей и единого idempotency key. Награды/лимиты в коде, не конфигурируются через продуктовую панель. |
| F10 Рефералы | **Сломано относительно нового ТЗ / частично работают старые правила** | `parse_start_payload`, `process_referral`, `check_referral_bonuses`; тесты `test_carousels.py` | First-touch на источнике и антифарм есть. Но `process_referral` начисляет +25 рефереру непосредственно при `/start` нового пользователя; ТЗ запрещает награду за один старт и требует подтверждённой квалифицирующей регистрации/посещения/покупки. Нет scope/срока/лимитов кампаний, event/creator/promo атрибуции и полного funnel. Нужна миграция правил без молчаливой смены экономики. |
| F11 Роли и RBAC | **Частично** | `citycode_access.py`, проверки callback/команд; `access_scenarios.py` (75) | Матрица rank/membership/role и серверные проверки в модуле есть. Но модуль Access не подключён к HTTP runtime. В боте роли — в основном owner/admin, blogger/partner/member; отсутствуют granular permissions, object/time scopes, organizer/venue/moderator roles и аудит назначения/отзыва. |
| F12 Creator/Influencer | **Частично** | `citycode_core.create_blogger/attach_source`, `cc_cmd_blogger`, callback `blogger` | Есть ручное создание блогера, код/рефссылка, закрепление источника, базовая статистика. Нет публичной заявки/проверки полного цикла, campaign entities/QR, аналитики qualified check-in, ролей/сроков и кабинета с privacy-ограничениями по ТЗ. |
| F13 Venue / филиалы / Partner Network | **Частично** | `citycode_core.create_partner/register_purchase/confirm_purchase`, `citycode_ui`, callbacks/команды CITY CODE; `citycode_scenarios.py` (94) | Сценарий тестовой покупки, Decimal-расчёты, разделённые ledgers и ограничения подтверждения реализованы в clone. Нет Brand/Venue/Branch модели, кабинета заведения, верификации карточки, предложения с QR/лимитами и агрегированной аналитики филиала. Реальных платежей нет и выключены. |
| F14 CITY CODE v1.0 / membership | **Частично; требуется сверка условий** | Старые функции `set_member`, `is_member_active`, `/paid`, grants; clone `citycode_core` | Срок/статус membership и отделение от XP присутствуют. Интеграция платежей отсутствует/выключена. Нельзя считать список участников или сроки из runtime проверенными без state-файла. Цены/квоты/привилегии не менять без owner-approved diff; проверить фактические значения против версионированного v1.0. |
| F15 Community, user contributions, moderation | **Частично** | внешняя форма `SUGGEST_FORM_URL`, обработчик пересланных предложений, `DB_REPORTS`, `/reports` | Форма/жалобы и отдельное решение admin есть. Нет единой ленты UGC, photo/note contributions с авторством/consent/moderation_status, репутации, жалоб/блокировок по объектам и модераторских scopes. |
| F16 Админ-панель | **Частично** | `admin_menu_kb`, `/admin`, `/backup`, `/reports`, `/people`/`show_admin_section`, команды CITY CODE | Есть Telegram-команды и отдельные отчёты/операции. Нет единого веб-console, поиска/фильтров всех типов сущностей, импорта с отчётом ошибок, конфигурации правил без кода и полного audit log `before/after/reason/request_id`. |
| F17 Аналитика | **Частично** | `log_action`, `city_intel.py`, `sources_report`, `ANALYTICS_ROWS` | Дневные агрегаты, admin snapshot/export есть. Нет воронок карточка→регистрация→посещение, event/campaign/entity/source/result/method унифицированной схемы; raw rows ограничены по размеру в JSON. Книга `Analytics` пуста в доступной копии. |
| F18 БД, миграции, надёжность | **Сломано относительно целевой архитектуры** | `save_state/load_state`, `backup_state`, `citycode_clone/WORK_BOUNDARIES.md` | Текущее хранилище JSON, общей DB/ORM/миграций нет. Атомарная замена файла и backup реализованы, но параллельные записи могут конкурировать; исключение сохранения логируется и не останавливает операцию. Нет транзакций между балансом/леджером/рефералом. SQLite→PostgreSQL путь не создан. |
| F19 Google Sheets / data contracts | **Сломанность вероятна; внешний runtime неизвестен** | `_open_excel`, `_download_xlsx`, `refresh_cache_once`, две repo XLSX-копии | Бот использует URL Google Sheets `/export?format=xlsx` и при ошибке читает соседний локальный XLSX. В Drive найден файл с MIME **XLSX**, а не native Google Sheets. Репозиторные XLSX-копии имеют одинаковый SHA и отличаются от актуального файла Drive. Поэтому свежесть данных не доказана; при неудаче Google export fallback заведомо stale. Нужны runtime-логи и явное source-of-truth решение. |
| F20 Структура и качество доступной книги | **Частично** | фактический XLSX в Google Drive (read-only); локальный XLSX | Листы: «Где поесть», «Локации», «События», «Меню Справочник», «Лист9», «Маршруты», «Analytics», «People», «Passport». Данные книги: 147 строк мест, 55 локаций (53 с названием/координатами), 26 строк событий (20 с названием), 7 маршрутов; Analytics/People/Passport пусты; RoutePoints отсутствует. Нет стабильных entity IDs в основных листах. Несколько филиалов одинакового названия не должны схлопываться. |
| F21 Mini App UI/backend | **UI prototype; backend отсутствует в runtime** | `citycode_clone/miniapp/`, `citycode_api.py`; API tests (50) | Есть дизайн-система/три концепта и статические файлы. `citycode_api.Api` валидирует Telegram initData и фильтрует ответы в unit tests, но grep по runtime не находит подключения/HTTP router. `miniapp/app/serve.py` — static file server, не API. Frontend отмечает `core.js` как прототип, но real fetch/backend wiring отсутствует. Нельзя заявлять реальный кабинет. |
| F22 API auth / privacy / data subject requests | **Частично / runtime неизвестен** | `citycode_api.verify_init_data`, `/forget`, `/forget_user`, privacy notice | HMAC/auth_date тестируются; есть уведомление, команда удаления и retention logic. API недоступен по сети, поэтому e2e signature→backend→state нет. `TESTMODE:` обход подписи в `verify_init_data` не ограничен отдельным build/runtime flag; при будущем подключении API должен быть строго закрыт в prod. Нет пользовательского экспорта/настроек публичности/consent flows для UGC. |
| F23 Deploy, backup, rollback, monitoring | **Частично; production неизвестен** | `Dockerfile`, `install.sh`, `deploy/docker-compose.server.yml`, `deploy/server.sh`, `deploy/update_from_github.sh`, `deploy/DEPLOY.md` | Для systemd и чистого Docker checkout подготовлен updater с pinned ref, dry-run по умолчанию, закрытым backup state/config/code, rollback при failure и запуском только bot service. Он подготовлен в draft PR #36, на сервере не запускался. CI проходит. Нет live server details, external health/E2E verification и подтверждённого restore rehearsal на серверной копии. `server.sh` поднимает и карту, и бота, поэтому updater использует более узкий путь. |
| F24 TEST/PROD isolation | **Частично; локальное улучшение внесено** | `citycode_clone/`, `.env.example`, notebook, `citycode_isolation_ok()` | В этом проходе TEST clone fail-closed по известному live spreadsheet ID; если отдельный тестовый ID не задан, берёт только локальный bundled XLSX. Проверка изоляции теперь также требует выключенных платежей/публикации и отдельных путей state/backup. Startup больше не требует widget methods, токен в диагностике не печатается. Остались непроверенными отдельные TEST token/admin IDs, Telegram runtime и отдельная mutable test DB/Sheets-копия; clone всё ещё отдельная расходящаяся копия исходника. |
| F25 CITY CODE future RWA/payments | **Отсутствует намеренно** | ТЗ §14/§22, `PAYMENTS_ENABLED=0` | Не является дефектом текущего релиза: UDMPAY, RWA, франшиза и реальные выплаты запрещены без отдельного решения/API/договоров/правовой проверки. Не внедрять. |

### Подробно по важным пунктам паспорта, ролей и гео

| Требование | Статус | Комментарий |
|---|---|---|
| Passport_ID и Telegram User_ID, имя, дата создания | Частично | ID создаётся/чинится в JSON; нет серверной DB unique constraint на обе сущности в runtime. |
| XP, level, rank, progress | Работает (тест) | Расчёты и пороги покрыты тестами; обязательно сохранить прежние пороги. |
| История, достижения, серии, посещения | Частично/нет | Короткий XP-log/checkins есть, но не все вкладки/источники и нет общего event model. |
| Реферальная ссылка и статусы invite | Частично | Ссылка/базовый статус есть; новые квалификационные статусы/creator campaign отсутствуют. |
| Вклады и приватность | Нет/частично | Внешняя форма и ручная модерация не равны UGC inbox с согласием/автором/статусом и скрытием. |
| Роли applicant/creator/organizer/venue/partner/moderator/admin/owner | Частично | Есть owner/admin, blogger, partner; role scopes и часть типов отсутствуют. |
| GeoCheckin: филиал/location/route/event | Сломано/частично | Реальный тестируемый путь только GPS для RoutePoints; RoutePoints нет в доступной книге, QR callback заглушён, остальные типы check-in отсутствуют. |
| GPS accuracy/radius/audit/privacy | Частично | Серверный haversine/radius на route core есть; accuracy policy, unified audit event и retention exact coordinates не установлены как единый сервис. |
| QR TTL/hash/revoke/replay | Нет | Утилиты токена существуют, но производственный workflow не связан. |

## 4. Реальный data snapshot: сравнение

Google Drive-копия `Sevastopol AI База.xlsx` доступна read-only и скачана для аудита. Она имеет MIME `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`; это не native Google Sheets MIME. SHA-256 локального корневого XLSX и XLSX в `citycode_clone/` совпадает (`00db06c1…`), SHA Drive-копии отличается (`ab7e9382…`).

| Лист | Доступная Drive-копия | Существенные поля/пробелы |
|---|---:|---|
| Где поесть | 147 строк | Категория/подкатегория/название/описание/адрес/район/координаты/фото/ссылки/часы; колонки `Bконтакте`, `Bремя работы` из-за латинской B; 11 повторяющихся групп названий, координаты различают филиалы. |
| Локации | 55 строк | Название заполнено у 53; нет Location_ID/статуса/сезонности/last_verified. |
| События | 26 строк | Название заполнено у 20; нет Event_ID/registration/check-in/organizer/capacity. |
| Маршруты | 7 строк | Нет Route_ID/RoutePoints sheet. |
| Analytics / People / Passport | 0 данных | Текущий XLSX не является хранилищем фактических пользователей/аналитики. |
| Лист9 / Меню Справочник | Есть строки | Роль «Лист9» в runtime не подтверждена; меню справочник не доказан как связанный workflow для всех мест. |

**Риск P0:** пока не подтверждено логами, что bot export endpoint читает именно Drive XLSX, считать свежесть кэша недоказанной. Текущий код при ошибке Google export незаметно использует локальный XLSX, который уже отстаёт по содержимому. Не переписывать таблицу и не создавать новую до выяснения владельца источника и read/write доступа.

## 5. Проверки, выполненные в аудите

Локально в изолированной `/tmp`-venv установлены зависимости из `citycode_clone/requirements.txt`. Запущены отдельно как сценарные файлы (они вызывают `sys.exit` при импорте, поэтому обычный `unittest discover` не подходит):

- `access_scenarios.py`: **75 passed**
- `api_scenarios.py`: **50 passed**
- `citycode_scenarios.py`: **94 passed**
- `test_routes_core.py`: **66 passed**
- `test_carousels.py`: **224 passed**
- `test_ui_cards.py`: **4 passed**
- Итого исходный набор clone: **513 passed, 0 failed**; в этом проходе повторно выполнен после TEST-isolation/widget fallback edits.
- Новые `test_storage_migration.py` + `test_test_isolation.py`: **10 passed**; проверки покрывают отказ от известных live spreadsheet IDs, local snapshot fallback, разрешение отдельного TEST ID и fail-closed для платежей/публикаций/default state-backup paths.
- Общий результат текущего clone набора: **523 passed, 0 failed**.
- Корневые `tests/test_carousels.py` и `tests/test_routes_core.py`: **224 + 66 passed**.

Это unit/scenario покрытие, не e2e. Ни один тест не подключался к Telegram, production state, Google Sheets write API, серверу Alive Maps или боевому Mini App/API. Часть тестов использует локальный XLSX, а не актуальную Drive-копию.

## 6. GitHub/release аудит

- GitHub repo: `Yurich-citycode/SevastopolAIbot`; default `main` видим, текущая рабочая ветка существует удалённо.
- В начале инвентаризации `main` содержал только публичную витрину/статические страницы (`README.md`, `suggest.html`, `alive-maps.html`, ТЗ routes, `.nojekyll`), а bot branch был отдельной историей. Чтобы подготовить одну reviewable структуру, на текущей ветке выполнен merge `main` с сохранением website-файлов; текущая ветка теперь имеет общий ancestry с `main`. GitHub draft PR **#36** открыт из `arena/34896a7b-sevastopolaibot` в `main`; это предложение, не merge в `main`.
- При первоначальной сверке local `HEAD` был `b1795df`, удалённая TEST-ветка — `500e703`. Побайтно проверены все файлы remote tree перед fast-forward-синхронизацией; после этого updates этой сессии коммитились только в текущую ветку. Текущая вершина после сохранения website baseline — `c32e5e3`; CI PR-check успешно прошёл. `pages-preview` остался источником GitHub Pages.
- Репозиторий публичный (`isPrivate=false`). В test branch обнаружены tracked `citycode_clone/Sevastopol AI База.xlsx` и бинарный `deploy/pack/x.b64`; `.gitignore` игнорирует последний, но он уже tracked. Быстрый локальный XLSX scan обнаружил 201 строку с phone-like значением в колонке «Телефон» мест и 0 email; это похоже на публичные бизнес-контакты, но автоматическая эвристика не доказывает отсутствие персональных данных. Пакет `x.b64` имеет зашифрованную OpenSSL-совместимую сигнатуру и его содержимое не анализировалось без пароля. Публичность книги/пакета требует отдельной owner review; ничего не удалялось и история не переписывалась.
- PR history содержит последовательные merged PR (включая последние test/widget работы). Создан draft PR **#36** для объединённой структуры server bot + isolated TEST bot; он открыт для проверки и не смёржен. Releases не обнаружены.
- В удалённом `main` пока нет `.github/workflows/`; в test branch добавлен CI workflow коммитом `51bdbe6`. Успешно прошли GitHub Actions runs для коммитов `51bdbe6`, `8c33d07`, `f224fb9` и `c3f0084`; для последнего сценарии, config isolation и migration checks зелёные. В workflow заменены deprecated Node 20 actions на актуальные `checkout@v5`/`setup-python@v6`. CI подтверждён только для TEST-ветки; в `main` workflow ещё не интегрирован.
- Есть единственный открытый issue `#35` с заголовком `probe`; закрывать без подтверждения назначения не следует.
- Текущие remote branches проверены по tree/ancestry: `pages-preview` — **активный источник GitHub Pages** (`/docs`, публичный сайт), обязательно оставить; `Sergeich` — 6 уникальных коммитов от общего bot base (включая admin people/search/export и изменения event import), часть people-кабинета уже присутствует в test clone, но event removal надо сопоставлять с ТЗ; `testroutes09.12` — 8 уникальных коммитов и сохранённые ранние route sandbox/archive, кандидат на архив только после переноса нужной истории/проверки runtime-ссылок. Пока ничего не удалялось.
- Последняя часть test updates: `/start` сначала переведён на Telegram HTML widget; затем добавлено требование widget-capable aiogram для Colab; следующий commit восстановил штатную клавиатуру при ошибке widget, но startup всё ещё завершал работу без методов `send_widget/answer_widget_query`. Последний commit добавил 3 широкие photo-led карточки и тесты рендеринга. В `51bdbe6` gate снят как TEST-only improvement; добавлена изоляция данных, SQLite rehearsal и CI workflow. UI эксперименты TEST, не production proof; живой Telegram flow не подтверждён. CITY CODE 2.0 clone и Mini App prototype — отдельная расходящаяся копия.
- Репозиторий содержит root + clone, дубли XLSX, demo Mini App, `testwidgetsbot`, legacy/static map artifacts и `deploy/pack/x.b64`. Это кандидаты на каталогизацию/архив, не на безусловное удаление: часть может быть runtime/deployment input.

## 7. Блокеры для полного production аудита

1. Sanitized `systemctl/docker compose ps`, версия commit/image и последние startup/cache/error logs от Вадика.
2. Подтверждение, какой именно процесс/бот/tокен-идентичность на сервере работает; секрет сам не присылать.
3. Источник истины для XLSX: native Google Sheets vs загруженный .xlsx, export URL/права, read-only/write policy, локальный fallback и расписание обновлений.
4. Sanitized backup/state schema (без фактических ID/контактов) и результат `backup restore` на TEST.
5. Список владеющих назначений веткам `Sergeich`, `pages-preview`, `testroutes09.12` и issue `#35`.
6. Согласование версии/даты Master Spec (PDF dated 2026-12-22, позже даты аудита).

## 8. Риски и приоритеты

- **P0 — источник данных:** актуальная Drive-книга отличается от обеих repo-копий; fallback способен выдавать устаревший контент.
- **P0 — первая атрибуция/экономика:** XP за `/start` конфликтует с новым требованием о qualified action. Нужна версия правил и сохранение старых начислений, не быстрый hotfix.
- **P0 — live deployment unknown:** нет логов/версии/restore proof; production не менять.
- **P0 — owner privilege bootstrap:** в корневом боте `OWNER_INVITE` из ENV выдаёт полные owner-права первому предъявителю, если в state меньше двух владельцев; код не одноразовый криптографический challenge и событие сохраняется только в обычном JSON. Проверить production ENV/state у владельца, убрать приглашение после безопасной передачи и не публиковать/логировать секрет. Это не использовалось в аудите.
- **P0 — TEST bootstrap:** код теперь отказывает известным live sheet IDs в TEST и отключает implicit sheet default; локальная конфигурация не доказывает отдельные Telegram credentials/admin IDs. Перед живым запуском нужны отдельный TEST token и подтверждённые TEST admin IDs. Widget-only startup gate в clone снят; Telegram e2e ещё не запускался.
- **P1 — устойчивость:** JSON store без транзакционной БД/межпроцессного lock; no full immutable XP ledger.
- **P1 — Geo:** QR stub; отсутствует единый check-in сервис и данные RoutePoints в книге.
- **P1 — security/roles:** Mini App API не wired; `TESTMODE:` bypass нужно жёстко изолировать перед любым mount.
- **P1 — drift:** root bot и clone отличаются; тест clone не является proof корневого main релиза.
- **P2 — product cabinets/community:** creator/organizer/venue/moderator, contributions, event registration, scoped admin отсутствуют.
- **P2 — GitHub process:** no CI, no release/rollback automation; local active branch now synced to remote TEST tip, but main/test histories are unrelated and orphan/preview branches still need ownership review.

## 9. Миграционный план (TEST-first)

### Gate 0 — безопасно зафиксировать baseline (выполнено частично)

1. Аудит и снимок структуры/хешей Drive зафиксированы; общая книга не редактировалась.
2. Локальный HEAD/index fast-forward-синхронизирован с remote TEST `500e703` после побайтной проверки всех tracked files; затем website baseline `main` включён в текущую ветку merge-коммитом `c32e5e3`. Draft PR #36 открыт; production/main не изменены.
3. В TEST-клоне снят implicit live spreadsheet fallback, widget gate снят; unit/scenario suite проходит. Реальный TEST token/серверный run и backup/restore ещё не выполнены.
4. Создана изолированная JSON→SQLite rehearsal schema/importer, только на искусственном фиктивном снимке; 5 тестов проходят. Реальная копия state не импортировалась, runtime source of truth не переключался.
5. Следующим шагом настроить CI для сценарных тестов и получить отдельные TEST credentials/storage, прежде чем заявлять end-to-end готовность.

### Gate 1 — Foundation в TEST

- Утвердить нормализованные сущности и stable IDs: User/Passport, Venue/Branch, Location, Route/RoutePoint, Event, Campaign, Contribution, Membership.
- Создать версионированные SQLite migrations, ограничение уникальности и idempotency для XP/referral/check-in; сохранять исходный JSON snapshot/unknown fields для обратимой миграции.
- Сначала импортировать тестовый обезличенный snapshot; сравнить counts и суммы XP/referral/membership до/после, сделать rollback rehearsal. В production SQLite/Postgres не подключать.
- На этой стадии единственный active source остаётся legacy JSON. Переход источника допускается только после parity tests и письменной приёмки владельца.

### Gate 2 — Data contracts и services

- Стабильные ID и ветви в TEST; обновлять существующие таблицы только добавлением полей/миграцией, не двигать/переписывать первые колонки.
- Единые сервисы Passport/RBAC/XP Ledger/Referrals/GeoCheckin/Events/Contributions; bot/API используют одни сервисы, не два разных реализации.
- Сохранить существующие уровни/пороги и CITY CODE v1.0 economics. Новые правила referral rewards вводить флагом/миграцией после согласованного cutover-плана.

### Gate 3 — продуктовые сценарии и UI

- E2E от Telegram UI → auth → service → DB → повторный read → Passport.
- Довести route GPS/QR, потом branch/location/event check-in; добавить organizer/creator/venue/moderator scopes.
- Подключить Mini App только после реального HTTPS API, initData validation и отключения `TESTMODE:` bypass в PROD.
- Проверить offline/timeout/retry/idempotency, privacy/retention, consent и exports/deletion.

### Gate 4 — release для Вадика через GitHub

- PR из текущей ветки в `main` с CI/checklist, migration notes, backup/rollback commands и ручным approve.
- Вадик деплоит по согласованному runbook: backup → pinned commit/image → health/read-only smoke checks → наблюдение → rollback point.
- **Никакой запуск/перезапуск production здесь не выполнялся.** По Master Spec production разрешён только после тестовой приёмки и письменного подтверждения владельца.

## 10. Изменения этой итерации (только TEST-клон)

- Локальная TEST-ветка синхронизирована с GitHub test tip `500e703` после проверки совпадения всех tracked файлов. Удалённая GitHub ветка не менялась.
- Снят startup hard gate на Telegram HTML widget: standard menu остаётся базовым путём, widget — optional enhancement.
- TEST-клон больше не использует рабочую таблицу implicit default. Известные рабочие ID блокируются, blank ID направляет чтение к локальному bundled XLSX snapshot; создана только локальная конфигурация, внешняя таблица не редактировалась.
- TEST isolation guard требует отдельные state/backup paths, отключённые payments/channel publishing и не-live spreadsheet ID. Диагностика больше не печатает часть bot token.
- Добавлены отдельная схема SQLite rehearsal и идемпотентный импортёр с lossless snapshot retention. Выполнено на искусственных данных, не подключено к runtime, не переключает legacy JSON.
- Добавлен GitHub Actions workflow для сценарных тестов, синтаксической проверки и TEST/migration guards.
- Подготовлен `deploy/update_from_github.sh`: поддерживает существующую systemd установку и Docker Git checkout, dry-run по умолчанию, требует явного `--apply`, pinned commit/tag, backup и rollback к предыдущему коду/state. В workflow добавлен bash safety/parser test. Updater — только в предложении PR, на сервере не запускался.
- Проверки: 513 сценарных тестов и 10 migration/isolation tests прошли (523 всего); updater syntax/argument tests прошли. Живой Telegram e2e не запускался.

Дальше безопасно доделываются CI и тестовые сервисные контракты; запуск реального тестового бота возможен только после предоставления отдельного TEST token и подтверждённых тестовых админов. До письменной приёмки TEST никакой production deployment/перенос не выполняется.

## 11. Дополнение: сервисный слой Master Ecosystem (2026-12-01)

Созданы TEST-only SQLite сервис `citycode_clone/ecosystem_store.py`, схема `citycode_clone/storage_migrations/002_ecosystem.sql`, HMAC-authenticated HTTP API `citycode_clone/ecosystem_http.py`, live Mini App `citycode_clone/miniapp/app/live.js` (старый прототип сохранён под `?demo=1`), отдельные Docker-файлы, runbook и тестовый обновлятор `citycode_clone/update_ecosystem_test.sh`. TEST bot может открыть приложение через уже существующую конфигурацию `MINIAPP_URL`; значение не задано и production bot не изменялся. DB специально отдельная, несовместимая с migration rehearsal `001_foundation.sql`; код fail-closed для непустых чужих DB и не использует `BOT_TOKEN` fallback.

Проверены Passport/privacy, единые с clone пороги рангов, валидная/просроченная/поддельная Telegram initData, HTTP static/auth/read-after-write, event lifecycle/registration/capacity/GPS/QR issuance with TTL and attendance, duplicate/concurrent idempotency, referrals only after qualifying evidence, consent/moderation, creator application, scoped RBAC, venue/privilege availability and audit. Результат текущих новых tests: **17 passed** (`.venv/bin/python -m pytest -q citycode_clone/tests/test_ecosystem_store.py citycode_clone/tests/test_ecosystem_http.py`); migration/isolation — **10 passed** (`unittest`). Existing clone scenarios: access 75, API 50, CITY CODE 94, Routes 66, carousels 224, UI cards 4 — **513 existing scenario checks passed** (scripts run individually, not via broad pytest discovery).

Оговорки: широкие прежние сценарии не подтверждают новый UI в реальном Telegram WebView. Не подтверждены отдельный TEST token/domain, работающий TEST-сервер, Google Sheets TEST copy/write доступ и реальный Telegram E2E. Новая БД не импортирует/не сверяет `bot_state.json`; текущий TEST bot XP/JSON остаётся источником истины и новый Mini App **нельзя подключать к существующим пользователям** до import/parity/rollback rehearsal. Отдельные Master-потоки не завершены: retention/export/delete workflow, весь organizer/partner/branch backoffice, complete reporting/analytics, notification delivery и привязка активностей к текущей экономике. Поэтому это заметный TEST full-stack increment, но Master Ecosystem остаётся **частично реализованным, не принятым**. `ECOSYSTEM_TEST_DEPLOY.md` содержит только TEST install/update commands; production deployment не выполнялся и остаётся заблокирован до письменной приёмки.

---

## Addendum: main-bot Mini App integration

This addendum supersedes the earlier point-in-time statements above that the Mini App existed only in the clone and was not connected to the root bot. Root code now contains the authenticated Mini App server and UI (`ecosystem_http.py`, `miniapp/`, `ecosystem_store.py`); the main bot starts the listener on loopback when `MINIAPP_URL` is configured and places a Telegram Web App button in its menu. Passport identity, XP/rank, membership, profile, privacy, and RSVP to existing bot events are bridged to the root bot's existing state and bot event collection; HTTP state changes run on the main event loop. The auxiliary SQLite database is persisted next to `STATE_FILE` and is not the canonical Passport/XP source.

XP economics are deliberately unchanged: API inputs cannot award XP, event publishing/contribution moderation are clamped to zero XP; auxiliary-event GPS/QR attendance cannot award XP to the canonical main passport, while existing main-bot events retain organizer confirmation. The test-clone HTTP/backend still exists separately for its tests, but it is no longer the deployment path for the main-bot Mini App.

The new root integration is locally covered by focused bridge/HTTP read-write-readback tests, clone service/store tests, Python/JavaScript syntax checks, and existing legacy bot scenarios. It is not a live Telegram WebView or server deployment proof. `MINIAPP_URL`, a dedicated HTTPS reverse proxy and production settings must be supplied by the operator; port 8787 must remain loopback-only. See [`MAIN_BOT_MINIAPP.md`](MAIN_BOT_MINIAPP.md) and [`deploy/DEPLOY.md`](../deploy/DEPLOY.md).

Remaining Master Specification gaps from the audit are not silently treated as complete: live Telegram/HTTPS acceptance, sanitized data parity, export/deletion/retention, fully qualified referral workflow, comprehensive organizer/venue operations, staff redemption, Google Sheets source-of-truth verification, and server backup/restore rehearsal remain operator/product acceptance items. Payments, payouts, MLM, UDMPAY and RWA remain out of scope.

### Addendum: root Mini App check-in bridge

The root Mini App additionally exposes `/api/routes` and `/api/routes/checkins` against the main bot's current published route cache and `RoutePoints` data. GPS requires saved geo-consent and accuracy/radius checks; an optional route QR token must match the route/point, remain active and unexpired, and is not accepted as a replacement for GPS. Route QR schema migration 1→2 adds expiry, and the Mini App admin issue flow uses a 10-minute TTL with revoke support. Accepted route visits use the root bot's existing `route_checkin` rules and durable `route_data.sqlite3`, including its existing XP cap/idempotency; check-in history omits raw coordinates. `/api/checkin-targets` syncs current location/food-place rows with valid coordinates and creates event-free, zero-XP GPS targets; generic check-ins are rejected if the target no longer exists in the current published source rows. These additions are locally tested but do not create missing editorial data: the audited workbook has no usable `RoutePoints` sheet, so route point cards remain unavailable until the operator supplies it. Full Master Specification acceptance and live Telegram/API deployment remain unverified.
