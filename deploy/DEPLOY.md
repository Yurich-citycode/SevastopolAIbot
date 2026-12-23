# Запуск на сервере

Короткая инструкция: купить VPS, поднять бота и карту, включить мини-апп.
Всё, что дальше — команды по порядку, ничего редактировать в коде не нужно.

## Что нужно

| Требование | Зачем |
|---|---|
| VPS на Ubuntu 22.04 / 24.04 | бот и карта живут рядом |
| 4 vCPU, 8 ГБ RAM, 60 ГБ диска | сборка тайлов и импорт графа требуют памяти |
| Docker + docker compose | ставится одной командой |
| Токен от @BotFather и свой Telegram ID | без них бот не стартует |

Дешевле 4 ГБ брать не стоит: Planetiler и GraphHopper съедают память при сборке.

## 1. Подготовка сервера

```bash
ssh root@IP_СЕРВЕРА
apt update && apt upgrade -y
curl -fsSL https://get.docker.com | sh
```

Проверка: `docker run --rm hello-world` печатает приветствие.

## 2. Код и настройки

```bash
git clone https://github.com/Yurich-citycode/SevastopolAIbot.git
cd SevastopolAIbot
python3 tools/setup_env.py      # спросит токен и Telegram ID, создаст .env с правами 600
```

Если репозиторий приватный — либо подключи SSH-ключ к GitHub, либо клонируй по
токену (`git clone https://<PAT>@github.com/...`). Мастера нет или проще руками:
`cp .env.example .env && chmod 600 .env` и вписать `TG_TOKEN` и `ADMIN_ID`.
Файл `.env` в git не попадает.

Если переносишь бота со старого места (компьютер, Colab, другой сервер), положи
старый `bot_state.json` в `deploy/bot-state/bot_state.json` до запуска — все
паспорта и XP подхватятся.

## 3. Запуск одной командой

```bash
bash deploy/server.sh
```

Что произойдёт:

1. проверит Docker и `.env`;
2. скачает данные OSM, соберёт зоны, шрифты и тайлы (**первый раз 15–25 минут**);
3. поднимет карту и дождётся, пока GraphHopper импортирует граф;
4. поднимет бота контейнером с автоперезапуском.

В конце увидите:

```
Готово
  карта:  http://localhost:8080
  бот:    пиши ему в Telegram — кнопка «🗺 Живая карта»
```

Если данные карты уже собраны — `bash deploy/server.sh --fast` (поднимает за
минуту, ничего не пересобирает).

## 4. Проверка

```bash
curl -s localhost:8080/api/health
```

Должно быть `"ok":true` и `"graphhopper":{"ok":true}`.

В Telegram у бота: кнопка **«🗺 Живая карта»** → `зон: … · моих мест: … · роутер готов`.
Команда `/route Фиолент` → картинка с двумя маршрутами.

## 5. Мини-апп (карта внутри Telegram)

Telegram открывает только https, поэтому нужен адрес. Два варианта:

**Быстро, без домена** — туннель Cloudflare:

```bash
bash alive-maps-service/tools/map_tunnel.sh
```

Скрипт выдаст `https://что-то.trycloudflare.com` и сам впишет его в `.env`.
Дальше перезапустить бота и в @BotFather сделать `/setmenubutton` с этим адресом.
Минус: адрес живёт, пока запущен туннель.

**Постоянно** — свой домен на этот же сервер: Caddy или nginx как reverse proxy
на `localhost:8080`, сертификат выпускается автоматически. В `.env`:
`ALIVE_MAP_PUBLIC=https://map.ваш-домен.ру`, перезапустить бота, тот же адрес в
`/setmenubutton`.

## 5.1 City Passport Mini App основного бота

Mini App входит в корневой код бота и обслуживается тем же процессом, который работает с существующим `bot_state.json`. Паспорт, XP, членство и приватность не читаются из отдельной тестовой копии. Дополнительные рабочие процессы экосистемы хранятся в `ecosystem.sqlite3` рядом с файлом состояния.

Для включения задай `MINIAPP_URL=https://passport.<твой-домен>` в действующем `.env` или `/etc/sevastopol-ai-bot.env`. Не публикуй порт 8787 напрямую. HTTPS reverse proxy должен направлять этот hostname на `127.0.0.1:8787`, например Caddy:

```caddy
passport.example.org {
    reverse_proxy 127.0.0.1:8787
}
```

`example.org` — пример, замени доменом Вадика. После сохранения конфигурации и выпуска HTTPS-сертификата бот покажет кнопку «🛂 City Passport · Mini App». Если `MINIAPP_URL` пуст, Mini App API не запускается и кнопка не отображается. Для Docker `ECOSYSTEM_DB_PATH` по умолчанию располагается на томе состояния; systemd берёт каталог `STATE_FILE`.

Mini App проверяет Telegram `initData` подпись токеном основного бота; не пересылай токен в чат и не помещай его в URL. Порт API остаётся доступен только на localhost за reverse proxy.

## 6. Обновление из GitHub одной командой (systemd)

Этот способ предназначен для сервера, установленного через `install.sh` в `/opt/sevastopol-ai-bot`. Изменения Mini App находятся в корневом коде основного бота и включаются в том же обновлении. Скрипт можно скачать прямо из GitHub, поэтому запуск не зависит от текущей папки на сервере. Перед production сначала проверь тот же commit в отдельном TEST-инстансе (`deploy/test/README.md`); у TEST отдельные кодовая папка, токен, state/SQLite, service и API port. Рабочий сервер обновляется вручную, не автоматически.

Перед применением проверь, что в действующем `.env` или `/etc/sevastopol-ai-bot.env` заданы `MINIAPP_URL=https://yurich-citycode.github.io/SevastopolAIbot/` и `MINIAPP_API_URL=https://<реальный-api-origin>`, а GitHub Actions variable `MINIAPP_API_URL` содержит тот же HTTPS origin. HTTPS reverse proxy должен направлять его на `127.0.0.1:8787`; порт 8787 наружу не открывать. До настройки API origin кнопка City Passport Mini App не будет активна. Используй полный SHA из последнего успешного CI, а не подвижную ветку. Сначала dry-run — он скачает updater/source и только покажет план, не меняя сервер:

```bash
REF='<полный SHA отправленного commit>'; set -o pipefail; curl -fsSL "https://raw.githubusercontent.com/Yurich-citycode/SevastopolAIbot/$REF/deploy/update_from_github.sh" | sudo bash -s -- --ref "$REF" --mode auto
```

После проверки dry-run плана Вадик запускает **одну команду** применения pinned commit (письменное поручение на подготовку этого обновления дано в текущей задаче):

```bash
REF='<тот же полный SHA>'; set -o pipefail; curl -fsSL "https://raw.githubusercontent.com/Yurich-citycode/SevastopolAIbot/$REF/deploy/update_from_github.sh" | sudo bash -s -- --apply --ref "$REF" --mode auto
```

`auto` определяет systemd install в `/opt/sevastopol-ai-bot` или чистый Docker Git checkout. Для checkout в нестандартном пути передай `--mode docker --app-dir <путь>`.

Updater требует существующие `/etc/sevastopol-ai-bot.env` и systemd unit; значения секретов не печатает и не заменяет. Перед заменой создаёт защищённый backup кода, состояния и зависимостей, вызывает штатный `install.sh`, который переустанавливает закреплённый `qrcode==8.2` и проверяет построение матрицы QR без image-плагинов, затем проверяет, что служба активна. При ошибке updater возвращает предыдущий код. Если deployment работает через Docker Git checkout, запускать из отдельной инструкции режима Docker с `--mode docker --app-dir <путь к checkout>`; updater остановится, если рабочее дерево не чистое.

Ограничение smoke-check: «service/container running» подтверждает только успешный запуск процесса, не живой Telegram/E2E. Оставь backup до проверки бота в Telegram и сверки логов.

## 7. Обслуживание

```bash
git pull                                   # обновить код
bash deploy/server.sh --fast               # перезапустить после обновления

docker compose -f deploy/docker-compose.server.yml logs -f     # логи бота
docker compose -f alive-maps-service/docker-compose.yml logs -f graphhopper

docker compose -f deploy/docker-compose.server.yml down        # остановить бота
docker compose -f alive-maps-service/docker-compose.yml down   # остановить карту
```

Паспорта и статистика бота лежат в `deploy/bot-state/` — переживают пересборку.
Данные карты — в `alive-maps-service/data/` (около 2 ГБ).

## Что защищено, а что нет

Сервис карты — публичный по задумке: на него заходят из мини-аппа. Поэтому:

| Защищено | Как |
|---|---|
| Токен бота и `.env` | не попадают в образ (`.dockerignore`) и в git; файл создаётся с правами 600 |
| API карты от флуда | лимит 120 запросов в минуту с одного адреса, 30 из них на маршруты, 60 маршрутов в минуту всего |
| API от мусора | тело запроса больше 64 КБ отклоняется, координаты проверяются по границам карты |
| Бот от чужих админ-команд | всё, что меняет настройки, требует совпадения с `ADMIN_ID`; если он не задан — команды просто выключены |
| Секреты в логах | токен нигде не печатается и не пишется в файлы |

Чего здесь нет и почему:

* **Пароля на карту нет.** Это карта города, в ней нет личных данных. Если
  нужна закрытая — поставьте Caddy с basic-auth или Cloudflare Access перед
  туннелем.
* **Лимит по адресу, а не по человеку.** За туннелем Cloudflare реальный адрес
  приходит в заголовке `X-Forwarded-For`, его и считаем. При желании можно
  ошибиться с настройкой туннеля — тогда лимит будет общий на всех.
* **Контейнеры работают от root.** Для домашнего сервера это терпимо; на
  публичном VPS лучше добавить `user: "1000:1000"` в compose и владельца
  каталога `data`.

Полезные привычки: `ufw allow 22,80,443 && ufw enable` (порт 8080 наружу не
открывать — для мини-аппа хватает туннеля или домена через Caddy), обновления
`apt upgrade` раз в месяц.

## Если что-то не так

| Симптом | Что делать |
|---|---|
| `docker: command not found` | `curl -fsSL https://get.docker.com | sh` |
| `permission denied` на docker | `usermod -aG docker $USER && newgrp docker` |
| скрипт падает на сборке тайлов | мало памяти: нужен VPS с 8 ГБ или соберите данные локально и перенесите папку `data` |
| карта отвечает, маршруты нет | GraphHopper ещё импортирует: `docker compose -f alive-maps-service/docker-compose.yml logs -f graphhopper` |
| бот молчит | `docker compose -f deploy/docker-compose.server.yml logs --tail=50` |
| бот пишет «сервис не отвечает» | карта не поднялась: `curl localhost:8080/health` |

## Что занимает место

| Что | Размер |
|---|---|
| данные OSM и тайлы (`alive-maps-service/data`) | ~1.5–2 ГБ |
| образы Docker | ~1.5 ГБ |
| состояние бота (`deploy/bot-state`) | мегабайты |
