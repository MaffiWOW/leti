"""
Скрипт ищет дешёвые авиабилеты из Таллинна и Риги через Travelpayouts (Aviasales) API
и сохраняет лучшие сделки в data/deals.json — этот файл потом показывает сайт.

Запуск:
    TRAVELPAYOUTS_TOKEN=твой_токен python scripts/fetch_deals.py

Нужен только Python 3.9+, внешние библиотеки не нужны.
"""

import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

# ===== Настройки =====

# Откуда летим (код города IATA: название по-русски)
ORIGINS = {
    "TLL": "Таллинн",
    "RIX": "Рига",
}

# Куда летим (код города IATA: (город, страна))
DESTINATIONS = {
    "LON": ("Лондон", "Великобритания"),
    "PAR": ("Париж", "Франция"),
    "MIL": ("Милан", "Италия"),
    "ROM": ("Рим", "Италия"),
    "BCN": ("Барселона", "Испания"),
    "MAD": ("Мадрид", "Испания"),
    "LIS": ("Лиссабон", "Португалия"),
    "BER": ("Берлин", "Германия"),
    "AMS": ("Амстердам", "Нидерланды"),
    "PRG": ("Прага", "Чехия"),
    "VIE": ("Вена", "Австрия"),
    "BUD": ("Будапешт", "Венгрия"),
    "ATH": ("Афины", "Греция"),
    "IST": ("Стамбул", "Турция"),
    "AYT": ("Анталья", "Турция"),
    "TBS": ("Тбилиси", "Грузия"),
    "DXB": ("Дубай", "ОАЭ"),
    "NCE": ("Ницца", "Франция"),
    "CPH": ("Копенгаген", "Дания"),
    "OSL": ("Осло", "Норвегия"),
}

MONTHS_AHEAD = 3        # сколько месяцев вперёд смотреть (включая текущий)
MIN_SAVING = 30         # показывать, только если дешевле обычного минимум на 30%
MAX_PRICE = 250         # и не дороже 250 € туда-обратно
MAX_TRANSFERS = 1       # не больше 1 пересадки в каждую сторону (0 = только прямые)
MIN_HISTORY_DAYS = 7    # сколько дней истории нужно, чтобы считать «обычную» цену по истории
HISTORY_KEEP = 60       # сколько последних дней хранить в истории
PAUSE_SECONDS = 0.3     # пауза между запросами, чтобы не превышать лимиты API

API_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
AVIASALES_URL = "https://www.aviasales.com"

ROOT = Path(__file__).resolve().parent.parent
DEALS_FILE = ROOT / "data" / "deals.json"
HISTORY_FILE = ROOT / "data" / "history.json"


# ===== Работа с API =====

def get_offers(token, origin, destination, month):
    """Возвращает список билетов туда-обратно на месяц month ("2027-03")."""
    params = {
        "origin": origin,
        "destination": destination,
        "departure_at": month,
        "return_at": month,
        "one_way": "false",
        "sorting": "price",
        "currency": "eur",
        "limit": 30,
    }
    url = API_URL + "?" + urllib.parse.urlencode(params)
    # Токен передаём в заголовке, а не в ссылке, чтобы он не попал в логи
    request = urllib.request.Request(url, headers={"X-Access-Token": token})

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        print(f"  ошибка {origin}->{destination} {month}: {error}")
        return []

    if not data.get("success"):
        print(f"  API вернул ошибку {origin}->{destination} {month}: {data.get('error')}")
        return []

    return data.get("data", [])


def next_months(count):
    """Список месяцев вида ["2026-12", "2027-01", ...] начиная с текущего."""
    today = date.today()
    months = []
    year, month = today.year, today.month
    for _ in range(count):
        months.append(f"{year}-{month:02d}")
        month += 1
        if month > 12:
            month = 1
            year += 1
    return months


def make_link(offer_link):
    """Делает полную ссылку на Aviasales. Если задан MARKER — добавляет партнёрскую метку."""
    link = AVIASALES_URL + offer_link
    marker = os.environ.get("TRAVELPAYOUTS_MARKER", "").strip()
    if marker:
        separator = "&" if "?" in link else "?"
        link += separator + "marker=" + urllib.parse.quote(marker)
    return link


# ===== История цен =====

def load_json(path, default):
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def update_history(history, route_key, today_min):
    """Сохраняет сегодняшнюю минимальную цену маршрута (одна запись в день)."""
    today = date.today().isoformat()
    records = [r for r in history.get(route_key, []) if r["date"] != today]
    records.append({"date": today, "min": today_min})
    history[route_key] = records[-HISTORY_KEEP:]


def usual_price(history, route_key, current_prices):
    """
    «Обычная» цена маршрута:
    - если истории достаточно — медиана минимальных цен за прошлые дни;
    - иначе — медиана всех найденных сегодня цен.
    Возвращает (обычная_цена, сколько_дней_истории).
    """
    past = [r["min"] for r in history.get(route_key, []) if r["date"] != date.today().isoformat()]
    if len(past) >= MIN_HISTORY_DAYS:
        return statistics.median(past), len(past)
    return statistics.median(current_prices), len(past)


# ===== Главная функция =====

def find_deals(token, fetch=get_offers):
    history = load_json(HISTORY_FILE, {})
    months = next_months(MONTHS_AHEAD)
    deals = []

    for origin, origin_name in ORIGINS.items():
        for destination, (city, country) in DESTINATIONS.items():
            print(f"{origin} -> {destination}")

            offers = []
            for month in months:
                offers += fetch(token, origin, destination, month)
                time.sleep(PAUSE_SECONDS)

            # Только билеты туда-обратно и с ценой
            offers = [o for o in offers if o.get("return_at") and o.get("departure_at") and o.get("price")]

            # Без лишних пересадок (туда и обратно)
            offers = [o for o in offers
                      if o.get("transfers", 0) <= MAX_TRANSFERS
                      and o.get("return_transfers", 0) <= MAX_TRANSFERS]

            if not offers:
                continue

            prices = [offer["price"] for offer in offers]
            best = min(offers, key=lambda offer: offer["price"])
            route_key = f"{origin}-{destination}"

            usual, history_days = usual_price(history, route_key, prices)
            update_history(history, route_key, best["price"])

            saving = round((1 - best["price"] / usual) * 100)
            print(f"  лучшая {best['price']} €, обычно {round(usual)} €, скидка {saving}%")

            if saving >= MIN_SAVING and best["price"] <= MAX_PRICE:
                deals.append({
                    "origin": origin,
                    "origin_name": origin_name,
                    "destination": destination,
                    "city": city,
                    "country": country,
                    "price": round(best["price"]),
                    "usual": round(usual),
                    "saving": saving,
                    "depart": best["departure_at"][:10],
                    "return": best["return_at"][:10],
                    "transfers": best.get("transfers", 0),
                    "return_transfers": best.get("return_transfers", 0),
                    "airline": best.get("airline", ""),
                    "history_days": history_days,  # сколько дней истории было у маршрута
                    "link": make_link(best.get("link", "")),
                })

    deals.sort(key=lambda d: d["saving"], reverse=True)

    save_json(HISTORY_FILE, history)
    save_json(DEALS_FILE, {
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "example": False,
        "deals": deals,
    })
    print(f"\nГотово: {len(deals)} сделок сохранено в {DEALS_FILE.relative_to(ROOT)}")
    return deals


if __name__ == "__main__":
    api_token = os.environ.get("TRAVELPAYOUTS_TOKEN", "").strip()
    if not api_token:
        print("Нет токена. Запусти так: TRAVELPAYOUTS_TOKEN=твой_токен python scripts/fetch_deals.py")
        sys.exit(1)
    find_deals(api_token)
