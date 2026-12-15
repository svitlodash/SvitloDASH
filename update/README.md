# Спільний сервер і дашборд (`update/`)

Єдина кодова база бекенду та веб-дашборду для Windows (Electron), Mac (Electron)
і Mac (Swift): правка тут одна — діє на обох платформах і підхоплюється живими
git-оновленнями без перевстановлення застосунку.

## Структура

- `app/` — FastAPI-сервер: `main.py` (API, SSE-події, LAN-синхронізація),
  `services.py` (скрейп графіків, події змін і нагадувань), `readstate.py`
  (спільні позначки прочитаності/очищення між пристроями), `config.py`,
  `db.py`, `events.py`, `firebase_sync.py`.
- `static/dashboard.html` — єдиний дашборд (графіки, історія змін, черги,
  оновлення з GitHub, модалка «Що нового»).
- `*.py` у корені — парсери джерел: `bezsvitla_api.py`, `emergency_api.py`,
  `telegram_gpv.py`, `telegram_bot.py`; `serve.py` — standalone-запуск.
- `data/seed/` — стартові знімки графіків; `data/queue_labels.json` — підписи черг.
  Runtime-дані (БД, кеш) у git не лежать — сервер створює їх сам у data-директорії застосунку.

## Запуск standalone

Залежності (`requirements.txt`: FastAPI, uvicorn, APScheduler) ставляться
у `server/vendor/` при першому запуску застосунку або збіркою на Mac
(`build-mac.sh`); для локального запуску:

```bash
pip install -r requirements.txt --target vendor
python serve.py            # або: uvicorn app.main:app --port 5678 (PYTHONPATH=.)
```

## API (основне)

| Маршрут | Призначення |
|---|---|
| `GET /api/health` | Стан сервера і версія |
| `GET /api/core`, `/api/tomorrow`, `/api/yesterday` | Знімки графіків |
| `GET /api/emergencies` | Екстрені відключення (alerts.energy) |
| `GET /api/events` | SSE-потік подій (графіки, нагадування, readstate) |
| `GET/POST /api/readstate` | Спільні позначки: прочитаність журналу, переглянуті області, очищення історії (`history_cleared`) |
| `GET/PUT /api/labels` | Підписи черг по областях |
| `POST /api/refresh` | Примусове оновлення даних |

## LAN-синхронізація (Windows ↔ Mac)

Позначки прочитаності та очищення історії розходяться між пристроями
по LAN: один пристрій (заведено Windows) слухає LAN, інші ходять до нього
як до піра. Налаштування — у `svitlo.local.env` у папці даних сервера:
`SVITLO_SYNC_TOKEN`, `SVITLO_SYNC_PEER_URL`, `SVITLO_HOST=0.0.0.0`.
Записи монотонні (позначка лише додається/оновлює ts, ретенція 7 днів);
очищення історії — tombstone-позначка `history_cleared`: пристрої
прибирають записи з часом ≤ моменту очищення, новіші лишаються.

## Тестування

```bash
node ../tests/smoke.mjs        # з кореня репозиторію: маркери функцій, секрети
python -m py_compile app/*.py *.py
# старт сервера і перевірка:
curl http://127.0.0.1:5678/api/health
curl http://127.0.0.1:5678/api/readstate
```
