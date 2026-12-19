"""
Автопостинг лучших сделок в Telegram-каналы (русский и эстонский).

Берёт сделки из data/deals.json (их создаёт fetch_deals.py), отбирает самые надёжные
и публикует через Telegram-бота. Что уже опубликовано, запоминает в data/posted.json,
чтобы не повторяться.

Запуск (после fetch_deals.py):
    TELEGRAM_BOT_TOKEN=токен_бота TELEGRAM_CHANNEL_RU=@канал python scripts/post_telegram.py

Переменные окружения:
    TELEGRAM_BOT_TOKEN   — токен бота от @BotFather (обязательно)
    TELEGRAM_CHANNEL_RU  — русский канал, например @leti_iz_tallinna
    TELEGRAM_CHANNEL_ET  — эстонский канал (если пусто — не постим)
    DRY_RUN=1            — ничего не отправлять, только показать посты
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

# ===== Правила, чтобы постить только надёжные сделки =====

POST_MIN_SAVING = 40            # в канал — только скидка от 40% (на сайте — от 30%)
POST_MIN_HISTORY_DAYS = 7       # с 7 днями истории «обычная» цена считается точно

# Пока истории меньше 7 дней, «обычная» цена — только оценка, поэтому правила строже:
NEW_ROUTE_MIN_SAVING = 50       # скидка от 50%
NEW_ROUTE_MAX_PRICE = 100       # и не дороже 100 € туда-обратно
MIN_DAYS_BEFORE_DEPARTURE = 7   # вылет не раньше чем через 7 дней (свежие кэш-цены надёжнее)
MAX_POSTS_PER_RUN = 2           # не больше 2 постов за запуск, чтобы не спамить
REPOST_AFTER_DAYS = 7           # тот же маршрут снова — не раньше чем через 7 дней...
REPOST_IF_CHEAPER = 0.10        # ...или если цена упала ещё на 10%+

ROOT = Path(__file__).resolve().parent.parent
DEALS_FILE = ROOT / "data" / "deals.json"
POSTED_FILE = ROOT / "data" / "posted.json"

# Названия для эстонского канала
ET_NAMES = {
    "TLL": ("Tallinn", ""), "RIX": ("Riia", ""),
    "LON": ("London", "Suurbritannia"), "PAR": ("Pariis", "Prantsusmaa"),
    "MIL": ("Milano", "Itaalia"), "ROM": ("Rooma", "Itaalia"),
    "BCN": ("Barcelona", "Hispaania"), "MAD": ("Madrid", "Hispaania"),
    "LIS": ("Lissabon", "Portugal"), "BER": ("Berliin", "Saksamaa"),
    "AMS": ("Amsterdam", "Holland"), "PRG": ("Praha", "Tšehhi"),
    "VIE": ("Viin", "Austria"), "BUD": ("Budapest", "Ungari"),
    "ATH": ("Ateena", "Kreeka"), "IST": ("Istanbul", "Türgi"),
    "AYT": ("Antalya", "Türgi"), "TBS": ("Thbilisi", "Gruusia"),
    "DXB": ("Dubai", "AÜE"), "NCE": ("Nice", "Prantsusmaa"),
    "CPH": ("Kopenhaagen", "Taani"), "OSL": ("Oslo", "Norra"),
}

RU_MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
             "августа", "сентября", "октября", "ноября", "декабря"]


# ===== Файлы =====

def load_json(path, default):
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ===== Тексты постов =====

def escape(text):
    """Telegram (parse_mode=HTML) требует экранировать & < >"""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def ru_date(iso):
    d = date.fromisoformat(iso)
    return f"{d.day} {RU_MONTHS[d.month - 1]}"


def et_date(iso):
    d = date.fromisoformat(iso)
    return f"{d.day:02d}.{d.month:02d}"


def ru_transfers(deal):
    if deal["transfers"] == 0 and deal.get("return_transfers", 0) == 0:
        return "Прямой рейс в обе стороны"
    return "С пересадкой"


def et_transfers(deal):
    if deal["transfers"] == 0 and deal.get("return_transfers", 0) == 0:
        return "Otselend mõlemas suunas"
    return "Ümberistumisega"


def post_ru(deal):
    return (
        f"✈️ <b>{escape(deal['origin_name'])} → {escape(deal['city'])} и обратно — {deal['price']} €</b>\n\n"
        f"📅 {ru_date(deal['depart'])} – {ru_date(deal['return'])}\n"
        f"🛫 {ru_transfers(deal)}\n"
        f"💰 Обычно этот маршрут стоит около {deal['usual']} € (−{deal['saving']}%)\n\n"
        f"👉 <a href=\"{escape(deal['link'])}\">Смотреть билеты</a>\n\n"
        f"<i>Цены меняются быстро — проверяйте цену и условия багажа перед покупкой. Ссылка партнёрская.</i>"
    )


def post_et(deal):
    origin = ET_NAMES.get(deal["origin"], (deal["origin_name"], ""))[0]
    city = ET_NAMES.get(deal["destination"], (deal["city"], ""))[0]
    return (
        f"✈️ <b>{escape(origin)} → {escape(city)} ja tagasi — {deal['price']} €</b>\n\n"
        f"📅 {et_date(deal['depart'])} – {et_date(deal['return'])}\n"
        f"🛫 {et_transfers(deal)}\n"
        f"💰 Tavaliselt maksab see suund umbes {deal['usual']} € (−{deal['saving']}%)\n\n"
        f"👉 <a href=\"{escape(deal['link'])}\">Vaata pileteid</a>\n\n"
        f"<i>Hinnad muutuvad kiiresti — kontrolli enne ostu hinda ja pagasitingimusi. Tegemist on partnerlingiga.</i>"
    )


# ===== Отбор сделок =====

def is_reliable(deal, today):
    """Проверки, чтобы в канал попадали только надёжные сделки."""
    if deal.get("history_days", 0) >= POST_MIN_HISTORY_DAYS:
        # История есть — обычные правила
        if deal["saving"] < POST_MIN_SAVING:
            return False
    else:
        # Истории мало — только очень выгодные и дешёвые билеты
        if deal["saving"] < NEW_ROUTE_MIN_SAVING or deal["price"] > NEW_ROUTE_MAX_PRICE:
            return False
    if date.fromisoformat(deal["depart"]) < today + timedelta(days=MIN_DAYS_BEFORE_DEPARTURE):
        return False  # слишком скоро — кэш-цена могла уже уйти
    if not deal.get("link", "").startswith("https://"):
        return False
    return True


def already_posted(deal, posted, today):
    """True, если этот маршрут недавно уже был и цена не стала заметно ниже."""
    route = f"{deal['origin']}-{deal['destination']}"
    last = posted.get(route)
    if not last:
        return False
    days_ago = (today - date.fromisoformat(last["date"])).days
    much_cheaper = deal["price"] <= last["price"] * (1 - REPOST_IF_CHEAPER)
    return days_ago < REPOST_AFTER_DAYS and not much_cheaper


def choose_deals(deals, posted, today):
    good = [d for d in deals if is_reliable(d, today) and not already_posted(d, posted, today)]
    good.sort(key=lambda d: d["saving"], reverse=True)
    return good[:MAX_POSTS_PER_RUN]


# ===== Отправка в Telegram =====

def send_message(bot_token, channel, text):
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    body = urllib.parse.urlencode({
        "chat_id": channel,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=20) as response:
            return json.loads(response.read().decode("utf-8")).get("ok", False)
    except urllib.error.HTTPError as error:
        # Текст ошибки от Telegram (например, бот не админ канала)
        print(f"  Telegram ошибка {error.code}: {error.read().decode('utf-8', 'ignore')}")
    except (urllib.error.URLError, TimeoutError) as error:
        print(f"  Не удалось отправить: {error}")
    return False


# ===== Главная функция =====

def main(send=send_message):
    dry_run = os.environ.get("DRY_RUN") == "1"
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    channel_ru = os.environ.get("TELEGRAM_CHANNEL_RU", "").strip()
    channel_et = os.environ.get("TELEGRAM_CHANNEL_ET", "").strip()

    if not dry_run and (not bot_token or not channel_ru):
        print("Нет TELEGRAM_BOT_TOKEN или TELEGRAM_CHANNEL_RU — постинг пропущен.")
        return []

    data = load_json(DEALS_FILE, {"deals": []})
    if data.get("example"):
        print("В deals.json пример, а не настоящие цены — постинг пропущен.")
        return []

    today = date.today()
    posted = load_json(POSTED_FILE, {})
    chosen = choose_deals(data.get("deals", []), posted, today)

    if not chosen:
        print("Сегодня нет сделок, которые проходят все проверки. Ничего не публикуем.")
        return []

    for deal in chosen:
        route = f"{deal['origin']}-{deal['destination']}"
        print(f"Публикуем: {route} за {deal['price']} € (−{deal['saving']}%)")

        if dry_run:
            print(post_ru(deal), "\n---\n", post_et(deal), "\n=====")
            continue

        ok = send(bot_token, channel_ru, post_ru(deal))
        if channel_et:
            send(bot_token, channel_et, post_et(deal))

        if ok:
            posted[route] = {"date": today.isoformat(), "price": deal["price"]}

    if not dry_run:
        save_json(POSTED_FILE, posted)
    return chosen


if __name__ == "__main__":
    main()
    sys.exit(0)
