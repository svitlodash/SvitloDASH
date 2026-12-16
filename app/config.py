"""Налаштування застосунку (шляхи, інтервали, прапорці)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
DATA_DIR = Path(os.getenv("SVITLO_DATA_DIR", ROOT / "data"))
DB_PATH = Path(os.getenv("SVITLO_DB", DATA_DIR / "svitlo.db"))
CACHE_DIR = Path(os.getenv("SVITLO_CACHE_DIR", ROOT / "cache"))

# Скільки хвилин дані вважаються свіжими для кожного джерела.
CORE_REFRESH_MINUTES = int(os.getenv("SVITLO_REFRESH_MINUTES", "3"))
TOMORROW_REFRESH_MINUTES = int(os.getenv("SVITLO_TOMORROW_MINUTES", "10"))
EXTRAS_REFRESH_MINUTES = int(os.getenv("SVITLO_EXTRAS_MINUTES", "5"))

# Як часто перевіряти, чи не опублікував оператор новий графік на завтра.
# Перевірка дешева: завантажуємо лише ті області, де графіка ще немає.
WATCH_MINUTES = int(os.getenv("SVITLO_WATCH_MINUTES", "1"))
# Те саме, але поза вікном публікації (зазвичай 10:00–23:59 за Києвом).
SLOW_WATCH_MINUTES = int(os.getenv("SVITLO_SLOW_WATCH_MINUTES", "5"))
# Скільки секунд знімок може бути «старим», перш ніж API сам запустить
# фонове оновлення. Тож клієнт, який питає дані щосекунди, отримує свіжі.
STALE_SECONDS = int(os.getenv("SVITLO_STALE_SECONDS", "30"))
# Те саме для сьогоднішніх графіків: вони змінюються рідше, тому й
# перевіряти можна рідше.
CORE_STALE_SECONDS = int(os.getenv("SVITLO_CORE_STALE_SECONDS", "30"))
# Те саме для ЦЕК: /api/cek оновлюється так само, як core/emerg, — якщо
# знімок застарів, API запускає фоновий скрейп, не блокуючи відповідь.
# Скрейп ЦЕК дешевий (одна сторінка Telegram), тож інтервал як у core.
CEK_STALE_SECONDS = int(os.getenv("SVITLO_CEK_STALE_SECONDS", "30"))
# Мінімальний інтервал між двома скрейпами одного джерела (секунди) —
# захист від надто частих запитів на сайт.
MIN_REFRESH_SECONDS = int(os.getenv("SVITLO_MIN_REFRESH_SECONDS", "20"))

# Аварійні відключення: Telegram-канали офіційних енергокомпаній.
# Повідомлення змінюються швидко, тому оновлюємо частіше за графіки.
EMERG_REFRESH_MINUTES = int(os.getenv("SVITLO_EMERG_REFRESH_MINUTES", "3"))
# Через скільки секунд знімок аварій вважається застарілим.
EMERG_STALE_SECONDS = int(os.getenv("SVITLO_EMERG_STALE_SECONDS", "60"))

# Планувальник можна вимкнути для тестів або ручного керування.
SCHEDULER_ENABLED = os.getenv("SVITLO_SCHEDULER", "1") not in ("0", "false", "no")

# Автоматична перевірка змін коду на підключеному по LAN ПК: лише виявлення
# (без завантаження файлів), раз на N хвилин + перша — невдовзі після старту.
LAN_CHECK_MINUTES = float(os.getenv("SVITLO_LAN_CHECK_MINUTES", "5"))
LAN_CHECK_FIRST_SECONDS = float(os.getenv("SVITLO_LAN_CHECK_FIRST_SEC", "60"))

# Скрейп сайтів (bezsvitla.com.ua ~25 сторінок). 0 — тільки Telegram-канали.
WEBSITE_ENABLED = os.getenv("SVITLO_WEBSITE", "1").lower() not in ("0", "false", "no")

# Таймаут одного HTTP-запиту до джерел (секунди).
SCRAPE_TIMEOUT = int(os.getenv("SVITLO_SCRAPE_TIMEOUT", "180"))
# Скільки секунд чекати на ручний скрейп (/api/refresh). Повний скрейп
# усіх областей зазвичай ~15 с, але при повільному сайті може затягнутися —
# тоді віддаємо останні дані з бази, щоб шлюз перед сервером не встиг
# обривати запит.
REFRESH_TIMEOUT = int(os.getenv("SVITLO_REFRESH_TIMEOUT", "120"))

# Дозволені для проксі шляхи bezsvitla.com.ua.
PROXY_PATHS = ("/search-locality", "/schedule-history/changes", "/header-regions")

# Історія «які години були без світла» — живить прогноз і тренди.
# Скільки днів тримати в базі (старіше видаляється).
OUTAGE_FACT_RETENTION_DAYS = int(os.getenv("SVITLO_OUTAGE_FACT_RETENTION_DAYS", "120"))
# Скільки днів історії брати за замовчуванням у прогнозі/трендах.
FORECAST_DEFAULT_DAYS = int(os.getenv("SVITLO_FORECAST_DAYS", "60"))

# Нагадування про «мою чергу»: за скільки хвилин до зміни попереджати
# і як часто планувальник перевіряє підписки.
REMIND_DEFAULT_MINUTES = int(os.getenv("SVITLO_REMIND_MINUTES", "15"))
REMIND_CHECK_MINUTES = int(os.getenv("SVITLO_REMIND_CHECK_MINUTES", "1"))


def ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
