#!/usr/bin/env python3
"""
Wildberries Price Monitor — Telegram Bot

Установка:
    pip install -r requirements.txt

Запуск:
    export TELEGRAM_TOKEN=токен_от_@BotFather
    python price_monitor.py
"""

import asyncio
import csv
import html
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

import aiohttp
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# ── Конфигурация ─────────────────────────────────────────────────────────────

TOKEN: str = os.getenv("TELEGRAM_TOKEN", "")
CHECK_INTERVAL: int = 3600  # секунды (1 час)
FIRST_CHECK_DELAY: int = 300  # первая авто-проверка через 5 минут после старта

PRODUCTS_FILE = Path("products.csv")
HISTORY_FILE = Path("price_history.csv")
CHATS_FILE = Path("notify_chats.txt")

# Пробуем v2, затем v1 — WB периодически меняет актуальную версию
_WB_CARD_ENDPOINTS = [
    "https://card.wb.ru/cards/v2/detail?appType=1&curr=rub&dest=-1257786&spp=30&nm={}",
    "https://card.wb.ru/cards/v1/detail?appType=1&curr=rub&dest=-1257786&spp=30&nm={}",
]
WB_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "ru-RU,ru;q=0.9",
    "Origin": "https://www.wildberries.ru",
    "Referer": "https://www.wildberries.ru/",
}

# ── Глобальное состояние ──────────────────────────────────────────────────────

console = Console()
notify_chats: set[int] = set()

# ── Персистентность чатов ─────────────────────────────────────────────────────

def load_chats() -> None:
    if CHATS_FILE.exists():
        with CHATS_FILE.open() as f:
            for line in f:
                line = line.strip()
                if line.isdigit():
                    notify_chats.add(int(line))


def save_chats() -> None:
    with CHATS_FILE.open("w") as f:
        f.write("\n".join(str(c) for c in notify_chats))

# ── CSV: товары ───────────────────────────────────────────────────────────────

_PRODUCT_FIELDS = ["id", "url", "name", "current_price", "last_checked"]


def load_products() -> list[dict]:
    if not PRODUCTS_FILE.exists():
        return []
    with PRODUCTS_FILE.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_products(products: list[dict]) -> None:
    with PRODUCTS_FILE.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_PRODUCT_FIELDS)
        writer.writeheader()
        writer.writerows(products)

# ── CSV: история цен ──────────────────────────────────────────────────────────

_HISTORY_FIELDS = ["product_id", "price", "timestamp"]


def append_history(product_id: str, price: float) -> None:
    exists = HISTORY_FILE.exists()
    with HISTORY_FILE.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_HISTORY_FIELDS)
        if not exists:
            writer.writeheader()
        writer.writerow({
            "product_id": product_id,
            "price": f"{price:.2f}",
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        })


def load_history(product_id: str) -> list[dict]:
    if not HISTORY_FILE.exists():
        return []
    with HISTORY_FILE.open(newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if r["product_id"] == product_id]

# ── Wildberries API ───────────────────────────────────────────────────────────

def extract_wb_id(url: str) -> Optional[str]:
    m = re.search(r"/catalog/(\d+)/", url)
    return m.group(1) if m else None


def _price_from_product(p: dict) -> Optional[float]:
    """
    Извлекает цену из ответа WB API.
    v2 хранит цену в sizes[].price.product (в копейках).
    v1 хранит в salePriceU / priceU (тоже в копейках).
    """
    for size in p.get("sizes", []):
        block = size.get("price", {})
        for key in ("product", "total", "basic"):
            raw = block.get(key)
            if raw and raw > 0:
                return raw / 100
    for key in ("salePriceU", "priceU"):
        raw = p.get(key)
        if raw and raw > 0:
            return raw / 100
    return None


def _basket_host(nm_id: int) -> str:
    """
    Вычисляет адрес basket-CDN сервера WB по артикулу.

    Таблица проверена эмпирически по реальным ответам CDN (2025-05-13).
    Для basket-32+ используется формула: каждый новый шард = 312 vol.
    """
    vol = nm_id // 100000
    # Верхние границы vol для basket-01..basket-31 (включительно)
    thresholds = [
        143,  287,  431,  719,  1007, 1061, 1115, 1169, 1313, 1601,
        1655, 1919, 2045, 2189, 2405, 2621, 2837, 3053, 3269, 3485,
        3701, 3917, 4133, 4349, 4565, 4877, 5189, 5501, 5813, 6125,
        6437,
    ]
    for i, t in enumerate(thresholds):
        if vol <= t:
            return f"basket-{i + 1:02d}.wbbasket.ru"
    # basket-32+ — каждый шард охватывает 312 vol, начиная с 6438
    n = 32 + (vol - 6438) // 312
    return f"basket-{n:02d}.wbbasket.ru"


async def fetch_wb(nm_id: str) -> Optional[dict]:
    """
    Получает название и актуальную цену товара WB.
    Порядок попыток:
      1. card.wb.ru v2 (актуальный API)
      2. card.wb.ru v1 (старый API, fallback)
      3. basket CDN: card.json (имя) + price-history.json (последняя цена)
    """
    async with aiohttp.ClientSession() as session:
        # ── Попытки через card API ────────────────────────────────────────────
        for url_tpl in _WB_CARD_ENDPOINTS:
            url = url_tpl.format(nm_id)
            try:
                async with session.get(
                    url, headers=WB_HEADERS, timeout=aiohttp.ClientTimeout(total=15)
                ) as resp:
                    tlog(f"Card API → HTTP {resp.status} ({url[30:58]}…)", "dim")
                    if resp.status != 200:
                        continue
                    data = await resp.json(content_type=None)
                    products = data.get("data", {}).get("products", [])
                    if not products:
                        tlog(f"Card API: товар {nm_id} не найден в ответе", "yellow")
                        continue
                    p = products[0]
                    price = _price_from_product(p)
                    if price is None:
                        tlog(
                            f"Card API: цена не определена. "
                            f"Поля ответа: {list(p.keys())}",
                            "yellow",
                        )
                        continue
                    return {"name": p.get("name", "Без названия"), "price": price}
            except asyncio.TimeoutError:
                tlog(f"Таймаут: {url[8:60]}", "yellow")
            except Exception as e:
                tlog(f"Ошибка card API: {e}", "red")

        # ── Fallback: basket CDN ──────────────────────────────────────────────
        nm = int(nm_id)
        vol = nm // 100000
        part = nm // 1000
        host = _basket_host(nm)
        base = f"https://{host}/vol{vol}/part{part}/{nm}/info"
        name = "Без названия"

        try:
            async with session.get(
                f"{base}/ru/card.json",
                headers=WB_HEADERS,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                tlog(f"Basket CDN ({host}) card → HTTP {resp.status}", "dim")
                if resp.status == 200:
                    card = await resp.json(content_type=None)
                    name = card.get("imt_name") or card.get("subj_name") or name
        except Exception as e:
            tlog(f"Basket card.json ошибка: {e}", "red")

        try:
            async with session.get(
                f"{base}/price-history.json",
                headers=WB_HEADERS,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                tlog(f"Basket CDN ({host}) price-history → HTTP {resp.status}", "dim")
                if resp.status == 200:
                    history = await resp.json(content_type=None)
                    if isinstance(history, list) and history:
                        raw = history[-1].get("price", {}).get("RUB", 0)
                        if raw > 0:
                            return {"name": name, "price": raw / 100}
        except Exception as e:
            tlog(f"Basket price-history ошибка: {e}", "red")

        tlog(f"Все источники WB недоступны для артикула {nm_id}", "red")
        return None

# ── Rich: терминальный вывод ──────────────────────────────────────────────────

def tlog(msg: str, color: str = "white") -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    console.print(f"[dim]{ts}[/dim] [{color}]{msg}[/{color}]")


def show_table() -> None:
    products = load_products()
    table = Table(
        title=f"Мониторинг цен · {datetime.now().strftime('%d.%m.%Y %H:%M')}",
        header_style="bold cyan",
        show_lines=True,
        min_width=70,
    )
    table.add_column("#", style="dim", width=4, justify="right")
    table.add_column("Название", min_width=30)
    table.add_column("Цена", justify="right", style="bold green", width=14)
    table.add_column("Проверено", style="dim", width=17)

    if not products:
        table.add_row("—", "[dim]Список пуст — добавьте товары через /add[/dim]", "—", "—")
    else:
        for p in products:
            checked = p["last_checked"][:16].replace("T", " ")
            table.add_row(
                p["id"],
                p["name"][:48],
                f"{float(p['current_price']):,.2f} ₽",
                checked,
            )
    console.print(table)

# ── Ядро: обновление цен ──────────────────────────────────────────────────────

async def refresh_prices(bot=None) -> list[str]:
    """
    Обходит все товары, обновляет цены в CSV.
    Если bot передан — шлёт Telegram-уведомления при снижении цены.
    Возвращает список строк для итогового отчёта.
    """
    products = load_products()
    if not products:
        return []

    updated: list[dict] = []
    report: list[str] = []

    for p in products:
        nm_id = extract_wb_id(p["url"])
        if not nm_id:
            report.append(f"⚠️ #{p['id']} — некорректная ссылка")
            updated.append(p)
            continue

        data = await fetch_wb(nm_id)
        old_price = float(p["current_price"])
        now = datetime.now().isoformat(timespec="seconds")

        if data is None:
            report.append(f"❌ #{p['id']} {p['name'][:35]} — сайт недоступен")
            updated.append(p)
            continue

        new_price = data["price"]
        p["name"] = data["name"]  # имя могло обновиться на стороне WB
        p["last_checked"] = now

        if abs(new_price - old_price) < 0.01:
            report.append(f"✅ #{p['id']} {p['name'][:35]} — {new_price:,.2f} ₽ (без изм.)")
        else:
            diff = new_price - old_price
            pct = (diff / old_price * 100) if old_price else 0
            icon = "📉" if diff < 0 else "📈"
            report.append(
                f"{icon} #{p['id']} {p['name'][:35]}\n"
                f"    {old_price:,.2f} → {new_price:,.2f} ₽  "
                f"({diff:+,.2f} ₽, {pct:+.1f}%)"
            )

            if diff < 0:
                tlog(
                    f"Снижение #{p['id']}: {p['name'][:40]} "
                    f"{old_price:.2f} → {new_price:.2f} ₽",
                    "green",
                )
                if bot:
                    await _send_drop_notification(bot, p, old_price, new_price, diff, pct)
            else:
                tlog(
                    f"Рост #{p['id']}: {p['name'][:40]} "
                    f"{old_price:.2f} → {new_price:.2f} ₽",
                    "yellow",
                )

            append_history(p["id"], new_price)
            p["current_price"] = f"{new_price:.2f}"

        updated.append(p)

    save_products(updated)
    return report


async def _send_drop_notification(
    bot, product: dict, old: float, new: float, diff: float, pct: float
) -> None:
    text = (
        f"🎉 <b>Цена снизилась!</b>\n\n"
        f"<b>{html.escape(product['name'])}</b>\n\n"
        f"Было:  <s>{old:,.2f} ₽</s>\n"
        f"Стало: <b>{new:,.2f} ₽</b>\n\n"
        f"Снижение: <b>{abs(diff):,.2f} ₽</b> ({abs(pct):.1f}%)\n\n"
        f'<a href="{html.escape(product["url"])}">Открыть на Wildberries</a>'
    )
    for chat_id in list(notify_chats):
        try:
            await bot.send_message(chat_id, text, parse_mode="HTML")
        except Exception as e:
            tlog(f"Ошибка отправки уведомления в {chat_id}: {e}", "red")

# ── Telegram: команды ─────────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    notify_chats.add(update.effective_chat.id)
    save_chats()
    tlog(f"Подключился чат {update.effective_chat.id}")
    await update.message.reply_text(
        "👋 <b>Привет!</b> Я слежу за ценами на Wildberries.\n\n"
        "📋 <b>Доступные команды:</b>\n\n"
        "/add <code>[url]</code>\n"
        "    Добавить товар для отслеживания\n\n"
        "/list\n"
        "    Все товары с текущими ценами\n\n"
        "/remove <code>[номер]</code>\n"
        "    Удалить товар из списка\n\n"
        "/check\n"
        "    Проверить цены прямо сейчас\n\n"
        "/history <code>[номер]</code>\n"
        "    История цен конкретного товара\n\n"
        "⏱ Цены проверяются автоматически <b>раз в час</b>.\n"
        "🔔 Уведомление придёт, когда цена снизится.",
        parse_mode="HTML",
    )


async def cmd_add(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    notify_chats.add(update.effective_chat.id)
    save_chats()

    if not ctx.args:
        await update.message.reply_text(
            "❌ Укажите ссылку на товар:\n\n"
            "<code>/add https://www.wildberries.ru/catalog/12345678/detail.aspx</code>",
            parse_mode="HTML",
        )
        return

    url = ctx.args[0].strip()
    nm_id = extract_wb_id(url)
    if not nm_id:
        await update.message.reply_text(
            "❌ Не могу распознать ссылку Wildberries.\n\n"
            "Ожидаемый формат:\n"
            "<code>https://www.wildberries.ru/catalog/XXXXXXXX/detail.aspx</code>",
            parse_mode="HTML",
        )
        return

    products = load_products()
    if any(p["url"] == url for p in products):
        await update.message.reply_text("⚠️ Этот товар уже отслеживается.")
        return

    msg = await update.message.reply_text("⏳ Получаю данные о товаре…")
    data = await fetch_wb(nm_id)

    if not data:
        await msg.edit_text(
            "❌ Не удалось получить данные.\n"
            "Проверьте ссылку или попробуйте позже."
        )
        return

    new_id = str(max((int(p["id"]) for p in products), default=0) + 1)
    now = datetime.now().isoformat(timespec="seconds")

    products.append({
        "id": new_id,
        "url": url,
        "name": data["name"],
        "current_price": f"{data['price']:.2f}",
        "last_checked": now,
    })
    save_products(products)
    append_history(new_id, data["price"])
    tlog(f"Добавлен #{new_id}: {data['name']} — {data['price']:.2f} ₽", "green")

    await msg.edit_text(
        f"✅ <b>Товар добавлен!</b>\n\n"
        f"<b>#{new_id}</b> {html.escape(data['name'])}\n"
        f"💰 Текущая цена: <b>{data['price']:,.2f} ₽</b>",
        parse_mode="HTML",
    )
    show_table()


async def cmd_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    products = load_products()
    if not products:
        await update.message.reply_text(
            "📋 Список пуст.\n\n"
            "Добавьте товар командой:\n"
            "<code>/add [url с wildberries.ru]</code>",
            parse_mode="HTML",
        )
        return

    lines = [f"📋 <b>Отслеживается товаров: {len(products)}</b>\n"]
    for p in products:
        checked = p["last_checked"][:16].replace("T", " ")
        lines.append(
            f"<b>#{p['id']}</b> {html.escape(p['name'])}\n"
            f"💰 <b>{float(p['current_price']):,.2f} ₽</b> · 🕐 {checked}\n"
            f"🔗 {p['url']}\n"
        )

    # Telegram лимит 4096 символов — обрезаем если нужно
    text = "\n".join(lines)
    if len(text) > 4000:
        text = text[:3990] + "\n\n<i>…список обрезан</i>"

    await update.message.reply_text(text, parse_mode="HTML")


async def cmd_remove(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not ctx.args:
        await update.message.reply_text(
            "❌ Укажите номер товара:\n<code>/remove [номер]</code>",
            parse_mode="HTML",
        )
        return

    target = ctx.args[0].strip()
    products = load_products()
    filtered = [p for p in products if p["id"] != target]

    if len(filtered) == len(products):
        await update.message.reply_text(
            f"❌ Товар <b>#{target}</b> не найден.\n"
            f"Посмотрите список командой /list",
            parse_mode="HTML",
        )
        return

    removed = next(p for p in products if p["id"] == target)
    save_products(filtered)
    tlog(f"Удалён #{target}: {removed['name']}", "yellow")

    await update.message.reply_text(
        f"🗑 <b>Удалено из мониторинга:</b>\n\n"
        f"#{target} {html.escape(removed['name'])}",
        parse_mode="HTML",
    )
    show_table()


async def cmd_check(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    products = load_products()
    if not products:
        await update.message.reply_text(
            "📋 Список пуст. Добавьте товары через\n"
            "<code>/add [url с wildberries.ru]</code>",
            parse_mode="HTML",
        )
        return

    msg = await update.message.reply_text(
        f"⏳ Проверяю {len(products)} товар(ов)…"
    )
    tlog(f"Ручная проверка цен ({len(products)} товаров)")

    report_lines = await refresh_prices()

    header = (
        f"🔍 <b>Проверка цен</b> "
        f"({datetime.now().strftime('%d.%m.%Y %H:%M')})\n\n"
    )
    body = "\n".join(report_lines) if report_lines else "Нет товаров"
    text = header + html.escape(body)

    if len(text) > 4000:
        text = text[:3990] + "\n\n<i>…отчёт обрезан</i>"

    await msg.edit_text(text, parse_mode="HTML")
    show_table()


async def cmd_history(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not ctx.args:
        await update.message.reply_text(
            "❌ Укажите номер товара:\n<code>/history [номер]</code>",
            parse_mode="HTML",
        )
        return

    target = ctx.args[0].strip()
    products = load_products()
    product = next((p for p in products if p["id"] == target), None)

    if not product:
        await update.message.reply_text(
            f"❌ Товар <b>#{target}</b> не найден.\n"
            f"Посмотрите список командой /list",
            parse_mode="HTML",
        )
        return

    history = load_history(target)
    if not history:
        await update.message.reply_text("📊 История цен пуста.")
        return

    lines = [
        f"📊 <b>История цен #{target}:</b>\n"
        f"<i>{html.escape(product['name'])}</i>\n"
    ]

    # Показываем последние 20 записей
    for rec in history[-20:]:
        ts = rec["timestamp"][:16].replace("T", " ")
        price = float(rec["price"])
        lines.append(f"• {ts}: <b>{price:,.2f} ₽</b>")

    # Итоговое изменение от первой до последней записи
    if len(history) >= 2:
        first_price = float(history[0]["price"])
        last_price = float(history[-1]["price"])
        diff = last_price - first_price
        pct = (diff / first_price * 100) if first_price else 0
        icon = "📉" if diff < 0 else ("📈" if diff > 0 else "➡️")
        lines.append(
            f"\n{icon} За всё время: <b>{diff:+,.2f} ₽</b> ({pct:+.1f}%)\n"
            f"📅 Записей в истории: {len(history)}"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")

# ── Периодическая задача ──────────────────────────────────────────────────────

async def job_auto_check(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    products = load_products()
    tlog(f"Авто-проверка цен ({len(products)} товаров)…")
    await refresh_prices(bot=ctx.bot)
    tlog("Авто-проверка завершена", "dim")
    show_table()

# ── Запуск ────────────────────────────────────────────────────────────────────

def main() -> None:
    if not TOKEN:
        console.print(Panel(
            "[red bold]Ошибка: переменная TELEGRAM_TOKEN не задана!\n\n"
            "[white]1. Создайте бота у @BotFather в Telegram\n"
            "2. Скопируйте токен\n"
            "3. Выполните в терминале:\n\n"
            "[cyan]   export TELEGRAM_TOKEN=ваш_токен\n\n"
            "[white]4. Снова запустите скрипт",
            title="[red]Price Monitor[/red]",
            border_style="red",
            expand=False,
        ))
        return

    load_chats()

    console.print(Panel.fit(
        "[bold cyan]💰 Wildberries Price Monitor[/bold cyan]\n"
        "[dim]Telegram-бот для мониторинга цен[/dim]",
        border_style="cyan",
    ))
    console.print(f"[green]✓[/green] Токен загружен")
    console.print(f"[green]✓[/green] Подписанных чатов: [cyan]{len(notify_chats)}[/cyan]")
    console.print(
        f"[green]✓[/green] Авто-проверка каждые "
        f"[cyan]{CHECK_INTERVAL // 60} мин[/cyan] "
        f"(первая через {FIRST_CHECK_DELAY // 60} мин)"
    )
    console.print()
    show_table()
    console.print()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("add", cmd_add))
    app.add_handler(CommandHandler("list", cmd_list))
    app.add_handler(CommandHandler("remove", cmd_remove))
    app.add_handler(CommandHandler("check", cmd_check))
    app.add_handler(CommandHandler("history", cmd_history))

    app.job_queue.run_repeating(
        job_auto_check,
        interval=CHECK_INTERVAL,
        first=FIRST_CHECK_DELAY,
    )

    console.print("[bold green]Бот запущен! Нажмите Ctrl+C для остановки.[/bold green]\n")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
