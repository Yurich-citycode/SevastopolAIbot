# testroutes09.12 — песочница City Routes 2.0

Тестовый бот для отработки обновлений по ТЗ `TZ_SevastopolAI_CITY_ROUTES_2.0.docx`.
Основной бот и основная таблица **не затрагиваются**.

## Что внутри

| Файл | Для чего |
|---|---|
| `app/routes20.py` | ядро: Haversine, check-in, прогресс, XP, QR — без Telegram |
| `app/storage.py` | слой данных: сейчас JSON, потом SQLite без переписывания |
| `app/bot_test.py` | тестовый бот на aiogram 3 |
| `colab/CITY_ROUTES_TEST.ipynb` | блокнот Google Colab: поднять бота, тесты, правки |
| `tests/test_acceptance.py` | критерии приёмки из раздела 7 ТЗ |
| `seed_test_db.py` | демо-данные: 3 маршрута (2/5/15 точек) |

## Запуск в Colab

1. Открыть `colab/CITY_ROUTES_TEST.ipynb` в [colab.research.google.com](https://colab.research.google.com) (File → Upload notebook).
2. Вписать токен тестового бота в `.env` (или прямо в ячейку).
3. Запустить ячейки по порядку.

Бот поднимется на 3 часа. Основной бот у Вадика продолжает работать — токены разные.

## Запуск локально

```bash
pip install -r requirements.txt
export TG_TOKEN_TEST=<токен тестового бота>
export ADMIN_IDS=<ваш telegram id>
python app/bot_test.py
```

## Что уже работает

- `Route_ID` / `Point_ID` — постоянные, не зависят от порядка строк
- GPS check-in по Haversine с индивидуальным радиусом точки
- Защита от повторного начисления XP за одну точку
- Прогресс по уникальным подтверждённым точкам
- QR check-in по deep link `?start=qr_<TOKEN>`, токен отзываемый
- Пользовательские фото/заметки — только после одобрения админом
- XP_Log — неизменяемый журнал

## Что НЕ трогаем

Основная таблица `Sevastopol AI База.xlsx` живёт отдельно. В тесте — своя
`test_db.json`, которую можно ломать сколько угодно.
