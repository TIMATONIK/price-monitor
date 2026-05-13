# 💰 Wildberries Price Monitor

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20macOS%20%7C%20Windows-lightgrey?style=flat-square)](https://github.com/TIMATONIK/price-monitor)
[![Telegram Bot](https://img.shields.io/badge/Telegram-Bot-26A5E4?style=flat-square&logo=telegram&logoColor=white)](https://core.telegram.org/bots)

Telegram-бот для автоматического мониторинга цен товаров на **Wildberries**. Добавляйте ссылки на товары — бот будет проверять цены раз в час и присылать уведомление, как только цена снизится.

---

## ✨ Возможности

- 🔍 Парсинг цен напрямую через WB CDN API (без сторонних сервисов)
- 🔔 Уведомления при снижении цены — сумма в рублях и процент
- ⏱ Автоматическая проверка раз в час
- 📊 История изменений цены для каждого товара
- 💾 Хранение данных в CSV (без базы данных)
- 🖥 Красивый вывод в терминале через `rich`
- 🛡 Обработка ошибок: таймауты, недоступность сайта, неверные ссылки

---

## 🤖 Команды бота

| Команда | Описание |
|---------|----------|
| `/start` | Запустить бота и зарегистрировать чат для уведомлений |
| `/add [url]` | Добавить товар Wildberries по ссылке |
| `/list` | Показать все отслеживаемые товары с текущими ценами |
| `/remove [номер]` | Удалить товар из списка по его номеру |
| `/check` | Немедленно проверить цены всех товаров |
| `/history [номер]` | История цен конкретного товара |

**Пример использования:**
```
/add https://www.wildberries.ru/catalog/169508838/detail.aspx
/history 1
/remove 1
```

---

## 📋 Требования

- Python **3.11+**
- Доступ к интернету (для запросов к Wildberries CDN)
- Telegram-бот (токен от [@BotFather](https://t.me/BotFather))

### Зависимости

| Пакет | Версия | Назначение |
|-------|--------|-----------|
| `python-telegram-bot[job-queue]` | ≥ 20.0 | Telegram Bot API + планировщик задач |
| `aiohttp` | ≥ 3.9 | Асинхронные HTTP-запросы к WB API |
| `rich` | ≥ 13.0 | Красивый вывод в терминале |

---

## 🚀 Установка и запуск

### 1. Клонировать репозиторий

```bash
git clone https://github.com/TIMATONIK/price-monitor.git
cd price-monitor
```

### 2. Создать виртуальное окружение

```bash
python -m venv venv

# Linux / macOS
source venv/bin/activate

# Windows
venv\Scripts\activate
```

### 3. Установить зависимости

```bash
pip install -r requirements.txt
```

### 4. Получить токен Telegram-бота

1. Откройте Telegram и найдите [@BotFather](https://t.me/BotFather)
2. Отправьте команду `/newbot`
3. Придумайте **имя** бота (например: `My Price Monitor`)
4. Придумайте **username** бота — должен заканчиваться на `bot` (например: `mypricemonitor_bot`)
5. BotFather пришлёт токен вида:
   ```
   5812345678:AAHdqTcvCH1vGWJxfSeofSs0K67d0CzXXXX
   ```

### 5. Задать переменную окружения

```bash
# Linux / macOS (текущая сессия)
export TELEGRAM_TOKEN=ваш_токен_здесь

# Linux / macOS (постоянно — добавить в ~/.bashrc или ~/.zshrc)
echo 'export TELEGRAM_TOKEN=ваш_токен_здесь' >> ~/.bashrc
source ~/.bashrc

# Windows (PowerShell)
$env:TELEGRAM_TOKEN="ваш_токен_здесь"

# Windows (cmd)
set TELEGRAM_TOKEN=ваш_токен_здесь
```

### 6. Запустить бота

```bash
python price_monitor.py
```

---

## 🖥 Пример вывода в терминале

```
╭─────────────────────────────────────────────╮
│     💰 Wildberries Price Monitor            │
│     Telegram-бот для мониторинга цен        │
╰─────────────────────────────────────────────╯
✓ Токен загружен
✓ Подписанных чатов: 1
✓ Авто-проверка каждые 60 мин (первая через 5 мин)

        Мониторинг цен · 13.05.2025 10:42
┌────┬───────────────────────────────────┬──────────────┬─────────────────┐
│  # │ Название                          │        Цена  │ Проверено       │
├────┼───────────────────────────────────┼──────────────┼─────────────────┤
│  1 │ Кроссовки мужские беговые Nike    │  4 990,00 ₽  │ 2025-05-13 10:42│
│  2 │ Наушники Sony WH-1000XM5          │ 18 490,00 ₽  │ 2025-05-13 10:42│
│  3 │ Рюкзак городской Fjallraven Kanken│  7 299,00 ₽  │ 2025-05-13 09:00│
└────┴───────────────────────────────────┴──────────────┴─────────────────┘

Бот запущен! Нажмите Ctrl+C для остановки.

10:43:15 Подключился чат 123456789
10:43:22 Добавлен #1: Кроссовки мужские беговые Nike — 4990.00 ₽
11:00:00 Авто-проверка цен (3 товара)…
11:00:04 Снижение #2: Наушники Sony WH-1000XM5 21490.00 → 18490.00 ₽
11:00:06 Авто-проверка завершена
```

### Уведомление о снижении цены в Telegram

```
🎉 Цена снизилась!

Наушники Sony WH-1000XM5

Было:  ~~21 490,00 ₽~~
Стало: 18 490,00 ₽

Снижение: 3 000,00 ₽ (13.9%)

Открыть на Wildberries
```

---

## 📁 Структура файлов

```
price-monitor/
├── price_monitor.py     # Основной скрипт
├── requirements.txt     # Зависимости Python
├── README.md            # Документация
├── products.csv         # База товаров (создаётся автоматически)
├── price_history.csv    # История цен (создаётся автоматически)
└── notify_chats.txt     # ID чатов для уведомлений (создаётся автоматически)
```

---

## ⚙️ Технические детали

### Как работает парсинг

Бот использует три источника данных WB в порядке приоритета:

1. **`card.wb.ru/cards/v2/detail`** — основной API, актуальная цена
2. **`card.wb.ru/cards/v1/detail`** — резервный API
3. **Basket CDN** (`basket-XX.wbbasket.ru`) — статический CDN, адрес вычисляется по артикулу

Номер basket-сервера вычисляется детерминированно по формуле из артикула:

```python
vol = nm_id // 100000   # номер тома
# далее — таблица порогов для basket-01..31
# для basket-32+: n = 32 + (vol - 6438) // 312
```

### Формат ссылки Wildberries

```
https://www.wildberries.ru/catalog/{АРТИКУЛ}/detail.aspx
                                    ^^^^^^^^
                                    nm_id = 169508838
```

---

## 🔒 Безопасность

- Токен Telegram-бота передаётся **только через переменную окружения** — не хранится в коде
- CSV-файлы с данными создаются локально и не передаются никуда
- Запросы к WB CDN идут напрямую, без посредников

---

## 📜 Лицензия

MIT © 2025 [TIMATONIK](https://github.com/TIMATONIK)
