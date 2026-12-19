# Запуск тестового бота в Colab

Можно открыть готовый ноутбук из GitHub в Colab или создать новый и вставить ячейки ниже. Запускай сверху вниз. Нужен только токен `@SAItestccbot` — не токен основного бота. В старой сессии ничего восстанавливать не нужно.

Главное меню тестового бота отправляется как HTML-виджет Bot API 10.4: вкладки и каталог остаются внутри виджета; списки мест, локаций, событий и маршрутов подгружаются по запросу. Страница «City Passport» доступна из виджета. Для запуска используй существующий ноутбук и его ячейки; отдельную копию Colab создавать не нужно.

## Ячейка 1 — получить актуальный код и зависимости

```python
import os
import subprocess
import sys
from pathlib import Path

BRANCH = "arena/34896a7b-sevastopolaibot"
REPO_URL = "https://github.com/Yurich-citycode/SevastopolAIbot.git"
REPO_DIR = Path("/content/SevastopolAIbot")

if (REPO_DIR / ".git").exists():
    # Обновляем безопасно, не удаляя папку с тестовым состоянием.
    subprocess.run(["git", "-C", str(REPO_DIR), "fetch", "origin", BRANCH], check=True)
    subprocess.run(["git", "-C", str(REPO_DIR), "checkout", BRANCH], check=True)
    subprocess.run(["git", "-C", str(REPO_DIR), "pull", "--ff-only", "origin", BRANCH], check=True)
else:
    subprocess.run(["git", "clone", "--depth", "1", "-b", BRANCH, REPO_URL, str(REPO_DIR)], check=True)

BOT_DIR = REPO_DIR / "citycode_clone"
os.chdir(BOT_DIR)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"], check=True)
# В уже использовавшемся Colab ядро может держать старый aiogram в памяти.
import aiogram
if not hasattr(aiogram.Bot, "send_widget"):
    raise RuntimeError("Перезапусти среду Colab: Runtime → Restart session, затем выполни ячейки 1–4 заново")
print("Код готов:", BOT_DIR, "aiogram:", aiogram.__version__)
```

## Ячейка 2 — настройки изолированного тестового запуска

```python
import os
from getpass import getpass
from pathlib import Path

TG_TOKEN = getpass("Токен ТЕСТОВОГО бота @SAItestccbot (ввод скрыт): ").strip()
ADMIN_ID = input("Твой Telegram ID (только цифры): ").strip()
if not TG_TOKEN or not ADMIN_ID.isdigit():
    raise ValueError("Нужны токен тестового бота и числовой Telegram ID")

# Как в текущем тестовом запуске: бот читает таблицу, но не должен в неё записывать.
SPREADSHEET_ID = "1ye3K2PuppKgmRtKdS6RHJLw3xOPKpwRv"
MINIAPP_URL = "https://yurich-citycode.github.io/SevastopolAIbot/"
BOT_DIR = Path.cwd()

os.environ.update({
    "TG_TOKEN": TG_TOKEN,
    "ADMIN_ID": ADMIN_ID,
    "SPREADSHEET_ID": SPREADSHEET_ID,
    "MINIAPP_URL": MINIAPP_URL,
    "BOT_LABEL": "Sevastopol AI · TEST",
    "TEST_MODE": "1",
    "CITYCODE_ENABLED": "1",
    "CITYCODE_ADMIN_ONLY": "0",  # обычный тестировщик сможет проверить интерфейс
    "PAYMENTS_ENABLED": "0",
    "CHANNEL_PUBLISH_ENABLED": "0",
    "STATE_FILE": str(BOT_DIR / "bot_state_clone.json"),
    "BACKUP_DIR": str(BOT_DIR / "backups_clone"),
})
print("Настройки записаны; Mini App:", os.environ["MINIAPP_URL"])
print("Состояние тестового бота:", os.environ["STATE_FILE"])
print("Платежи и публикации выключены.")
```

## Ячейка 3 — регрессионные тесты

```python
import subprocess
import sys

for test in (
    "tests/access_scenarios.py",
    "tests/api_scenarios.py",
    "tests/citycode_scenarios.py",
    "tests/test_routes_core.py",
    "tests/test_carousels.py",
    "tests/test_ui_cards.py",
):
    print("\n===", test, "===")
    subprocess.run([sys.executable, test], check=True)
print("\nВсе тесты завершились без ошибки.")
```

## Ячейка 4 — запустить бота

```python
!python -u sevastopolaibot.py
```

Остановить — кнопкой ⏹ в Colab. Повторный запуск ячейки 4 использует отдельное состояние `citycode_clone/bot_state_clone.json`.

## Проверка в Telegram

1. Открой `@SAItestccbot`, отправь `/start`.
2. Проверь карточки главного меню и переходы: «Где поесть», «Локации», «Маршруты», «События», паспорт, CITY CODE.
3. Для проверки обычным человеком попроси тестировщика открыть **тестового** бота. Админ-команды остаются доступны только указанному `ADMIN_ID`.
4. Основной бот на сервере этими ячейками не обновляется и не запускается.

> В старую копию ноутбука на Google Drive этот файл сам не попадёт. Создай новый Colab по этим четырём code-cell или скопируй ячейки из `CITYCODE_COLAB.ipynb` в репозитории. Токен вводи только через скрытый prompt ячейки 2; не сохраняй его в ноутбук и не публикуй скриншоты с токеном.
