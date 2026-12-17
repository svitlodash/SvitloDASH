#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Безкоштовний скрипт для пошуку черги/підчерги та графіка погодинних відключень
електроенергії за адресою (населений пункт, вулиця, будинок) у Тернопільській області.

Джерело даних (відкрите API АТ «Тернопільобленерго»):
  - https://poweron.toe.com.ua/
  - https://api-poweron.toe.com.ua/api/

Залежності: тільки стандартна бібліотека Python 3 (без платних сервісів).

Використання:
  python3 ternopil_power_schedule.py
  python3 ternopil_power_schedule.py "Тернопіль" "Микулинецька" "1"
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any

BASE_URL = "https://api-poweron.toe.com.ua/api"
SITE_URL = "https://poweron.toe.com.ua/"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
TIMEOUT = 20  # seconds


class ToeApiError(RuntimeError):
    """Помилка запиту до API/сайту TOE."""


def _http_get_json(path: str, params: dict[str, Any] | None = None, extra_headers: dict[str, str] | None = None) -> Any:
    """GET-запит до API TOE з обробкою помилок мережі/сайту."""
    query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
    url = f"{BASE_URL}{path}" + (f"?{query}" if query else "")
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json, */*",
            "User-Agent": USER_AGENT,
            "Referer": SITE_URL,
            **(extra_headers or {}),
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="ignore")[:300]
        except Exception:
            pass
        raise ToeApiError(
            f"Сайт/API повернув помилку HTTP {e.code} ({e.reason}) для {url}. "
            f"{'Деталі: ' + body if body else ''}".strip()
        ) from e
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        raise ToeApiError(
            "Сайт/сервер Тернопільобленерго тимчасово недоступний або немає з'єднання. "
            f"Технічна причина: {reason}"
        ) from e
    except TimeoutError as e:
        raise ToeApiError(
            "Перевищено час очікування відповіді від сайту Тернопільобленерго. "
            "Спробуйте пізніше."
        ) from e

    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        snippet = raw[:200].decode("utf-8", errors="ignore")
        raise ToeApiError(
            "Не вдалося розібрати відповідь API (несподіваний формат). "
            f"Фрагмент: {snippet!r}"
        ) from e


def _norm(text: str) -> str:
    """Нормалізація назви для пошуку (регістр, лапки, типові префікси)."""
    t = (text or "").strip().lower()
    t = t.replace("’", "'").replace("`", "'").replace("ʼ", "'")
    t = t.replace("ё", "е")
    t = re.sub(r"\s+", " ", t)
    # прибираємо типові префікси вулиць/населених пунктів
    prefixes = [
        r"^вул\.?\s*", r"^вулиця\s*", r"^просп\.?\s*", r"^проспект\s*",
        r"^пров\.?\s*", r"^провулок\s*", r"^бульв\.?\s*", r"^бульвар\s*",
        r"^пл\.?\s*", r"^площа\s*", r"^майдан\s*", r"^узвіз\s*",
        r"^м\.?\s*", r"^місто\s*", r"^с\.?\s*", r"^село\s*",
        r"^смт\.?\s*", r"^селище\s*", r"^хутір\s*",
    ]
    for p in prefixes:
        t = re.sub(p, "", t)
    # прибираємо крапки/коми зайві
    t = t.replace(".", " ").replace(",", " ")
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _score_match(query: str, candidate: str) -> int:
    """Простий скоринг збігу: точний > починається з > містить > немає."""
    q = _norm(query)
    c = _norm(candidate)
    if not q:
        return 0
    if c == q:
        return 100
    if c.startswith(q) or q.startswith(c):
        return 80
    if q in c:
        return 60
    # збіг по токенах
    q_tokens = [x for x in q.split() if x]
    c_tokens = [x for x in c.split() if x]
    if q_tokens and all(any(qt in ct for ct in c_tokens) for qt in q_tokens):
        return 50
    return 0


def _best_matches(query: str, items: list[dict[str, Any]], name_key: str, limit: int = 8) -> list[dict[str, Any]]:
    scored: list[tuple[int, dict[str, Any]]] = []
    for item in items:
        name = str(item.get(name_key, ""))
        score = _score_match(query, name)
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda x: (-x[0], _norm(str(x[1].get(name_key, "")))))
    return [it for _, it in scored[:limit]]


def get_cities() -> list[dict[str, Any]]:
    """Список населених пунктів Тернопільської області (API TOE)."""
    data = _http_get_json("/pw_cities", {"pagination": "false"})
    # API може повернути hydra:member або plain list
    if isinstance(data, dict) and "hydra:member" in data:
        members = data["hydra:member"]
    elif isinstance(data, list):
        members = data
    else:
        raise ToeApiError("Несподіваний формат відповіді для списку населених пунктів.")
    if not isinstance(members, list):
        raise ToeApiError("Несподіваний формат списку населених пунктів.")
    return members


def get_streets(city_id: int) -> list[dict[str, Any]]:
    """Список вулиць для населеного пункту."""
    data = _http_get_json("/pw_streets", {"pagination": "false", "city.id": city_id})
    if isinstance(data, dict) and "hydra:member" in data:
        members = data["hydra:member"]
    elif isinstance(data, list):
        members = data
    else:
        raise ToeApiError("Несподіваний формат відповіді для списку вулиць.")
    if not isinstance(members, list):
        raise ToeApiError("Несподіваний формат списку вулиць.")
    return members


def get_buildings(city_id: int, street_id: int) -> list[dict[str, Any]]:
    """Список будинків (з чергою/підчергою) для вулиці."""
    data = _http_get_json(
        "/pw-accounts/building-names",
        {"cityId": city_id, "streetId": street_id},
    )
    if not isinstance(data, dict):
        raise ToeApiError("Несподіваний формат відповіді для списку будинків.")
    buildings = data.get("buildingNames", [])
    if not isinstance(buildings, list):
        raise ToeApiError("Несподіваний формат списку будинків (buildingNames).")
    return buildings


def _pick_city(cities: list[dict[str, Any]], query: str) -> dict[str, Any]:
    matches = _best_matches(query, cities, "name")
    if not matches:
        # покажемо кілька прикладів для підказки
        sample = ", ".join(str(c.get("name")) for c in cities[:10])
        raise ToeApiError(
            f"Населений пункт '{query}' не знайдено в Тернопільській області (ТОЕ). "
            f"Перевірте написання. Приклади: {sample}"
        )
    # якщо найкращий збіг точний/дуже хороший — беремо його
    top = matches[0]
    top_score = _score_match(query, str(top.get("name", "")))
    if top_score >= 80:
        return top
    # якщо неоднозначно — попросимо уточнити
    if len(matches) == 1:
        return top
    options = "\n".join(f"  - {m.get('name')} (id={m.get('id')})" for m in matches)
    raise ToeApiError(
        f"Населений пункт '{query}' неоднозначний. Уточніть назву. Варіанти:\n{options}"
    )


def _pick_street(streets: list[dict[str, Any]], query: str, city_name: str) -> dict[str, Any]:
    matches = _best_matches(query, streets, "name")
    if not matches:
        sample = ", ".join(str(s.get("name")) for s in streets[:12])
        raise ToeApiError(
            f"Вулицю '{query}' не знайдено в населеному пункті '{city_name}'. "
            f"Перевірте написання (можна без 'вул.'). Приклади вулиць: {sample}"
        )
    top = matches[0]
    top_score = _score_match(query, str(top.get("name", "")))
    if top_score >= 80:
        return top
    if len(matches) == 1:
        return top
    options = "\n".join(f"  - {m.get('name')} (id={m.get('id')})" for m in matches)
    raise ToeApiError(
        f"Вулиця '{query}' неоднозначна у '{city_name}'. Уточніть назву. Варіанти:\n{options}"
    )


def _norm_house(value: str) -> str:
    t = (value or "").strip().lower().replace(" ", "")
    t = t.replace("’", "'").replace("`", "'").replace("ʼ", "'")
    # українські/латинські літери в номерах будинків нормалізуємо м'яко
    t = t.replace("а", "a").replace("в", "b").replace("с", "c")
    return t


def _pick_building(buildings: list[dict[str, Any]], house: str, street_name: str) -> dict[str, Any]:
    if not buildings:
        raise ToeApiError(f"Для вулиці '{street_name}' не знайдено будинків у довіднику TOE.")

    q = _norm_house(house)
    exact = [b for b in buildings if _norm_house(str(b.get("buildingName", ""))) == q]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        # рідко, але краще показати
        return exact[0]

    # спроба: починається з номера (наприклад "12а" шукають як "12")
    starts = [b for b in buildings if _norm_house(str(b.get("buildingName", ""))).startswith(q)]
    if len(starts) == 1:
        return starts[0]
    if len(starts) > 1:
        options = ", ".join(str(b.get("buildingName")) for b in starts[:20])
        raise ToeApiError(
            f"Будинок '{house}' неоднозначний на вулиці '{street_name}'. "
            f"Уточніть номер (напр. з літерою). Варіанти: {options}"
        )

    # містить номер
    contains = [b for b in buildings if q and q in _norm_house(str(b.get("buildingName", "")))]
    if len(contains) == 1:
        return contains[0]
    if len(contains) > 1:
        options = ", ".join(str(b.get("buildingName")) for b in contains[:20])
        raise ToeApiError(
            f"Будинок '{house}' неоднозначний на вулиці '{street_name}'. "
            f"Уточніть номер. Варіанти: {options}"
        )

    sample = ", ".join(str(b.get("buildingName")) for b in buildings[:25])
    raise ToeApiError(
        f"Будинок '{house}' не знайдено на вулиці '{street_name}'. "
        f"Перевірте номер. Доступні приклади: {sample}"
    )


def get_schedule_for_group(group: str, days_back: int = 1, days_forward: int = 1) -> list[dict[str, Any]]:
    """
    Отримати графік (GPV) для черги/підчерги з API TOE.
    Повертає список записів (hydra:member) з полями dateGraph/dataJson/rawHtml тощо.
    """
    now = datetime.now()
    after = (now - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
    before = (now + timedelta(days=days_forward)).replace(hour=0, minute=0, second=0, microsecond=0)
    # Формат як у веб-клієнті poweron.toe.com.ua
    after_s = after.strftime("%Y-%m-%dT12:00:00+00:00")
    before_s = before.strftime("%Y-%m-%dT00:00:00+00:00")

    # time-параметр у веб-клієнті — рядок адреси/контексту; для запиту по черзі достатньо "".
    time_str = ""
    debug_key = base64.b64encode(time_str.encode("utf-8")).decode("ascii")

    data = _http_get_json(
        "/a_gpv_g",
        params={
            "after": after_s,
            "before": before_s,
            "group": group,
            "time": time_str.replace("/", ""),
        },
        extra_headers={"X-debug-key": debug_key},
    )

    if not isinstance(data, dict):
        raise ToeApiError("Несподіваний формат відповіді графіка (очікувався JSON-об'єкт).")
    members = data.get("hydra:member", [])
    if not isinstance(members, list):
        raise ToeApiError("Несподіваний формат графіка (hydra:member).")
    return members


def _as_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("{") or s.startswith("["):
            try:
                parsed = json.loads(s)
            except Exception:
                return None
            if isinstance(parsed, dict):
                return parsed
    return None


def _extract_group_hours(data_json: Any, group: str) -> dict[str, Any] | None:
    """
    Спроба витягнути погодинний статус для групи з dataJson.
    Повертає dict { "1": status, ..., "24": status } або None.
    """
    obj = _as_dict(data_json)
    if obj is None:
        return None

    # Варіант 1: dataJson = {"1.1": {"1": "0", ..., "24": "1"}}
    if group in obj and isinstance(obj[group], dict):
        inner = obj[group]
        # може бути одразу годинна мапа
        if any(str(k).isdigit() for k in inner.keys()):
            return {str(k): v for k, v in inner.items()}

    # Варіант 2: ключ без крапки/з іншим форматом
    alt_keys = [group.replace(".", ""), group.replace(" ", ""), f"GPV{group}", f"ГПВ-{group}"]
    for k in alt_keys:
        if k in obj and isinstance(obj[k], dict):
            return {str(kk): vv for kk, vv in obj[k].items()}

    # Варіант 3: dataJson = {"today": {...group...}} / {"tomorrow": {...}}
    # шукаємо вкладено group
    def find_group(node: Any, depth: int = 0) -> dict[str, Any] | None:
        if depth > 4:
            return None
        if isinstance(node, dict):
            if group in node and isinstance(node[group], dict):
                return {str(k): v for k, v in node[group].items()}
            for v in node.values():
                found = find_group(v, depth + 1)
                if found:
                    return found
        if isinstance(node, list):
            for v in node:
                found = find_group(v, depth + 1)
                if found:
                    return found
        return None

    found = find_group(obj)
    if found:
        return found

    # Варіант 4: сама мапа годин (коли API повертає вже для конкретної групи)
    keys = [str(k) for k in obj.keys()]
    digit_keys = [k for k in keys if k.isdigit() and 1 <= int(k) <= 24]
    if len(digit_keys) >= 12:
        return {str(k): v for k, v in obj.items()}

    return None


def _status_label(value: Any) -> str:
    """Людяний статус години."""
    s = str(value).strip().lower()
    mapping = {
        "0": "світло є",
        "1": "відключення",
        "2": "можливе відключення",
        "3": "можливе відключення",
        "yes": "світло є",
        "no": "відключення",
        "on": "світло є",
        "off": "відключення",
        "true": "світло є",
        "false": "відключення",
        "light": "світло є",
        "dark": "відключення",
        "maybe": "можливе відключення",
    }
    return mapping.get(s, str(value))


def _format_hourly_schedule(hours: dict[str, Any]) -> list[str]:
    """Форматує погодинну мапу у діапазони відключень."""
    # нормалізуємо до 1..24
    items: list[tuple[int, str]] = []
    for k, v in hours.items():
        ks = str(k).strip()
        if ks.isdigit():
            n = int(ks)
            if 1 <= n <= 24:
                items.append((n, _status_label(v)))
    if not items:
        return []
    items.sort(key=lambda x: x[0])

    lines: list[str] = []
    # зведення по діапазонах для статусів != "світло є"
    def hour_range(start_h: int, end_h: int) -> str:
        # 1 -> 00:00-01:00, ..., 24 -> 23:00-00:00
        def fmt(h: int) -> str:
            return f"{(h-1) % 24:02d}:00"
        end_label = "24:00" if end_h == 24 else f"{end_h % 24:02d}:00"
        return f"{fmt(start_h)}-{end_label}"

    # групуємо послідовні години з однаковим статусом
    ranges: list[tuple[int, int, str]] = []
    cur_s, cur_e, cur_status = items[0][0], items[0][0], items[0][1]
    for h, st in items[1:]:
        if st == cur_status and h == cur_e + 1:
            cur_e = h
        else:
            ranges.append((cur_s, cur_e, cur_status))
            cur_s, cur_e, cur_status = h, h, st
    ranges.append((cur_s, cur_e, cur_status))

    for s_h, e_h, st in ranges:
        if st == "світло є":
            continue
        lines.append(f"  - {hour_range(s_h, e_h)}: {st}")
    if not lines:
        lines.append("  - Відключень за графіком не вказано (світло є).")
    return lines


def _strip_html(text: str) -> str:
    t = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = t.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s+", "\n", t)
    return t.strip()


def _pick_schedule_records(members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Вибирає актуальні записи графіка (сьогодні/завтра) з відповіді API."""
    if not members:
        return []

    def parse_dt(m: dict[str, Any]) -> datetime | None:
        for key in ("dateGraph", "dateCreate", "createdAt"):
            val = m.get(key)
            if isinstance(val, str) and val:
                # пробуємо ISO/типові формати
                for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
                    try:
                        # fromisoformat краще, але лишаємо fallback
                        return datetime.fromisoformat(val.replace("Z", "+00:00"))
                    except Exception:
                        pass
        return None

    # Сортуємо за датою (як у веб-клієнті)
    dated = [(parse_dt(m), m) for m in members]
    dated.sort(key=lambda x: (x[0] or datetime.min))
    ordered = [m for _, m in dated]
    # беремо останні 2 (поточний/наступний), як правило цього достатньо
    return ordered[-2:]


def print_schedule_for_group(group: str) -> None:
    """Друкує графік для черги/підчерги."""
    print(f"\nГрафік відключень для черги/підчерги: {group}")
    try:
        members = get_schedule_for_group(group)
    except ToeApiError as e:
        print(f"[ПОМИЛКА] Не вдалося отримати графік: {e}")
        return

    records = _pick_schedule_records(members)
    if not records:
        print("  Наразі активний графік для цієї черги не опубліковано (API повернуло порожній результат).")
        print(f"  Перевірте також на сайті: {SITE_URL}")
        return

    for rec in records:
        date_graph = rec.get("dateGraph") or rec.get("dateCreate") or "невідома дата"
        desc = rec.get("description")
        title = f"  Дата графіка: {date_graph}"
        if desc:
            title += f" ({desc})"
        print(title)

        data_json = rec.get("dataJson")
        hours = _extract_group_hours(data_json, group)
        if hours:
            for line in _format_hourly_schedule(hours):
                print(line)
            continue

        # Fallback: rawHtml/rawMobileHtml
        raw = rec.get("rawHtml") or rec.get("rawMobileHtml")
        if isinstance(raw, str) and raw.strip():
            text = _strip_html(raw)
            # показуємо тільки релевантний фрагмент, щоб не засмічувати вивід
            snippet = text[:1200]
            print("  (Структурований dataJson недоступний, показую текст з графіка):")
            for line in snippet.splitlines():
                line = line.strip()
                if line:
                    print(f"    {line}")
            continue

        # Якщо нічого не розпарсилось — покажемо наявні ключі для діагностики
        keys = [k for k in rec.keys() if not str(k).startswith("@")]
        print("  Не вдалося розпізнати формат годин у відповіді API.")
        print(f"  Наявні поля: {', '.join(keys)}")
        print(f"  Перевірте графік на сайті: {SITE_URL}")


def resolve_address(settlement: str, street: str, house: str) -> dict[str, Any]:
    """Знаходить місто/вулицю/будинок і повертає інформацію про чергу."""
    cities = get_cities()
    if not cities:
        raise ToeApiError("API повернуло порожній список населених пунктів.")

    city = _pick_city(cities, settlement)
    city_id = city.get("id")
    city_name = str(city.get("name"))
    if not isinstance(city_id, int):
        raise ToeApiError(f"Некоректний ID населеного пункту для '{city_name}'.")

    streets = get_streets(city_id)
    if not streets:
        raise ToeApiError(f"Для населеного пункту '{city_name}' не знайдено вулиць у API TOE.")

    street_obj = _pick_street(streets, street, city_name)
    street_id = street_obj.get("id")
    street_name = str(street_obj.get("name"))
    if not isinstance(street_id, int):
        raise ToeApiError(f"Некоректний ID вулиці для '{street_name}'.")

    buildings = get_buildings(city_id, street_id)
    building = _pick_building(buildings, house, street_name)

    return {
        "city": city,
        "city_name": city_name,
        "street": street_obj,
        "street_name": street_name,
        "building": building,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Пошук черги/підчерги та графіка відключень світла за адресою "
            "в Тернопільській області (джерело: poweron.toe.com.ua)."
        )
    )
    parser.add_argument("settlement", nargs="?", help="Населений пункт (напр. Тернопіль)")
    parser.add_argument("street", nargs="?", help="Вулиця (напр. Микулинецька)")
    parser.add_argument("house", nargs="?", help="Будинок (напр. 1)")
    args = parser.parse_args(argv)

    try:
        settlement = args.settlement or input("Населений пункт (Тернопільська обл.): ").strip()
        street = args.street or input("Вулиця: ").strip()
        house = args.house or input("Будинок: ").strip()

        if not settlement or not street or not house:
            print("[ПОМИЛКА] Потрібно вказати населений пункт, вулицю і будинок.")
            return 2

        print("\nПошук в API АТ «Тернопільобленерго» (poweron.toe.com.ua)...")
        result = resolve_address(settlement, street, house)

        building = result["building"]
        cherg_gpv = building.get("chergGpv") or building.get("cherg_gpv") or "не визначено"
        building_name = building.get("buildingName", house)

        print("\n=== Результат ===")
        print(f"Область: Тернопільська")
        print(f"Населений пункт: {result['city_name']}")
        print(f"Вулиця: {result['street_name']}")
        print(f"Будинок: {building_name}")
        print(f"Черга/підчерга (ГПВ): {cherg_gpv}")

        # Додаткові технічні черги (якщо є) — корисно для звірки
        extra = []
        for key, label in [
            ("chergGav", "ГАВ"),
            ("chergAchr", "АЧР"),
            ("chergGvsp", "ГВСП"),
            ("chergSgav", "СГАВ"),
        ]:
            val = building.get(key)
            if val and str(val).strip() and str(val).strip().lower() != "не входить":
                extra.append(f"{label}: {val}")
        if extra:
            print("Інші черги: " + ", ".join(extra))

        if not cherg_gpv or str(cherg_gpv).strip().lower() in {"не визначено", "none", "null", "-"}:
            print("\n[УВАГА] Для цієї адреси чергу/підчергу не визначено в API.")
            print(f"Перевірте адресу на сайті: {SITE_URL}")
            return 1

        # Показуємо графік для знайденої черги
        print_schedule_for_group(str(cherg_gpv).strip())

        print("\nДжерело: АТ «Тернопільобленерго» — " + SITE_URL)
        return 0

    except ToeApiError as e:
        print(f"\n[ПОМИЛКА] {e}")
        print("Спробуйте ще раз пізніше або перевірте правильність адреси.")
        return 1
    except KeyboardInterrupt:
        print("\nСкасовано користувачем.")
        return 130
    except Exception as e:
        # Несподівана помилка — не падаємо трасою без пояснення
        print(f"\n[НЕСПОДІВАНА ПОМИЛКА] {type(e).__name__}: {e}")
        print("Перевірте з'єднання/вхідні дані або спробуйте пізніше.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
