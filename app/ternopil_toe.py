"""Пошук черги/підчерги та графіка відключень за адресою (Тернопільська область).

Джерело: відкрите API АТ «Тернопільобленерго» (poweron.toe.com.ua), безкоштовно.
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any

BASE_URL = "https://api-poweron.toe.com.ua/api"
SITE_URL = "https://poweron.toe.com.ua/"
USER_AGENT = "SvitloDash/1.0 (+https://poweron.toe.com.ua/)"
TIMEOUT = 20

# Простий in-memory TTL-кеш, щоб не бити по TOE API на кожен запит.
_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_TTL = 10 * 60  # 10 хв
_CACHE_MAX = 256


def _cache_get(key: str) -> Any | None:
    item = _CACHE.get(key)
    if not item:
        return None
    ts, value = item
    if time.time() - ts > _CACHE_TTL:
        _CACHE.pop(key, None)
        return None
    return value


def _cache_set(key: str, value: Any) -> None:
    if len(_CACHE) >= _CACHE_MAX:
        # прибираємо найстаріші
        for k in sorted(_CACHE.keys(), key=lambda x: _CACHE[x][0])[:64]:
            _CACHE.pop(k, None)
    _CACHE[key] = (time.time(), value)


class ToeApiError(RuntimeError):
    pass


def _http_get_json(path: str, params: dict[str, Any] | None = None, extra_headers: dict[str, str] | None = None) -> Any:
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
        raise ToeApiError(f"HTTP {e.code} від API TOE: {e.reason}. {body}".strip()) from e
    except urllib.error.URLError as e:
        raise ToeApiError(f"Сервер TOE недоступний: {getattr(e, 'reason', e)}") from e
    except TimeoutError as e:
        raise ToeApiError("Таймаут запиту до API TOE.") from e
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise ToeApiError("Несподіваний формат відповіді API TOE.") from e


def _norm(text: str) -> str:
    t = (text or "").strip().lower().replace("’", "'").replace("`", "'").replace("ʼ", "'").replace("ё", "е")
    t = re.sub(r"\s+", " ", t)
    for p in [r"^вул\.?\s*", r"^вулиця\s*", r"^просп\.?\s*", r"^проспект\s*", r"^пров\.?\s*", r"^провулок\s*",
              r"^бульв\.?\s*", r"^бульвар\s*", r"^пл\.?\s*", r"^площа\s*", r"^м\.?\s*", r"^місто\s*",
              r"^с\.?\s*", r"^село\s*", r"^смт\.?\s*", r"^селище\s*"]:
        t = re.sub(p, "", t)
    t = t.replace(".", " ").replace(",", " ")
    return re.sub(r"\s+", " ", t).strip()


def _score_match(query: str, candidate: str) -> int:
    q, c = _norm(query), _norm(candidate)
    if not q:
        return 0
    if c == q:
        return 100
    if c.startswith(q) or q.startswith(c):
        return 80
    if q in c:
        return 60
    q_tokens = [x for x in q.split() if x]
    c_tokens = [x for x in c.split() if x]
    if q_tokens and all(any(qt in ct for ct in c_tokens) for qt in q_tokens):
        return 50
    return 0


def _best_matches(query: str, items: list[dict[str, Any]], name_key: str, limit: int = 8) -> list[dict[str, Any]]:
    scored = []
    for item in items:
        score = _score_match(query, str(item.get(name_key, "")))
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda x: (-x[0], _norm(str(x[1].get(name_key, "")))))
    return [it for _, it in scored[:limit]]


def get_cities() -> list[dict[str, Any]]:
    cached = _cache_get("cities")
    if isinstance(cached, list):
        return cached
    data = _http_get_json("/pw_cities", {"pagination": "false"})
    members = data.get("hydra:member", data) if isinstance(data, dict) else data
    if not isinstance(members, list):
        raise ToeApiError("Несподіваний формат списку населених пунктів.")
    _cache_set("cities", members)
    return members


def get_streets(city_id: int) -> list[dict[str, Any]]:
    key = f"streets:{city_id}"
    cached = _cache_get(key)
    if isinstance(cached, list):
        return cached
    data = _http_get_json("/pw_streets", {"pagination": "false", "city.id": city_id})
    members = data.get("hydra:member", data) if isinstance(data, dict) else data
    if not isinstance(members, list):
        raise ToeApiError("Несподіваний формат списку вулиць.")
    _cache_set(key, members)
    return members


def get_buildings(city_id: int, street_id: int) -> list[dict[str, Any]]:
    key = f"buildings:{city_id}:{street_id}"
    cached = _cache_get(key)
    if isinstance(cached, list):
        return cached
    data = _http_get_json("/pw-accounts/building-names", {"cityId": city_id, "streetId": street_id})
    if not isinstance(data, dict):
        raise ToeApiError("Несподіваний формат списку будинків.")
    buildings = data.get("buildingNames", [])
    if not isinstance(buildings, list):
        raise ToeApiError("Несподіваний формат buildingNames.")
    _cache_set(key, buildings)
    return buildings


def _pick_city(cities: list[dict[str, Any]], query: str) -> dict[str, Any]:
    matches = _best_matches(query, cities, "name")
    if not matches:
        sample = ", ".join(str(c.get("name")) for c in cities[:10])
        raise ToeApiError(f"Населений пункт '{query}' не знайдено. Приклади: {sample}")
    top = matches[0]
    if _score_match(query, str(top.get("name", ""))) >= 80 or len(matches) == 1:
        return top
    options = [str(m.get("name")) for m in matches]
    raise ToeApiError(f"Уточніть населений пункт '{query}'. Варіанти: {', '.join(options)}")


def _pick_street(streets: list[dict[str, Any]], query: str, city_name: str) -> dict[str, Any]:
    matches = _best_matches(query, streets, "name")
    if not matches:
        sample = ", ".join(str(s.get("name")) for s in streets[:12])
        raise ToeApiError(f"Вулицю '{query}' не знайдено в '{city_name}'. Приклади: {sample}")
    top = matches[0]
    if _score_match(query, str(top.get("name", ""))) >= 80 or len(matches) == 1:
        return top
    options = [str(m.get("name")) for m in matches]
    raise ToeApiError(f"Уточніть вулицю '{query}' у '{city_name}'. Варіанти: {', '.join(options)}")


def _norm_house(value: str) -> str:
    t = (value or "").strip().lower().replace(" ", "")
    return t.replace("’", "'").replace("`", "'").replace("ʼ", "'").replace("а", "a").replace("в", "b").replace("с", "c")


def _pick_building(buildings: list[dict[str, Any]], house: str, street_name: str) -> dict[str, Any]:
    if not buildings:
        raise ToeApiError(f"Для вулиці '{street_name}' не знайдено будинків.")
    q = _norm_house(house)
    exact = [b for b in buildings if _norm_house(str(b.get("buildingName", ""))) == q]
    if exact:
        return exact[0]
    starts = [b for b in buildings if _norm_house(str(b.get("buildingName", ""))).startswith(q)]
    if len(starts) == 1:
        return starts[0]
    if len(starts) > 1:
        options = ", ".join(str(b.get("buildingName")) for b in starts[:20])
        raise ToeApiError(f"Будинок '{house}' неоднозначний на '{street_name}'. Варіанти: {options}")
    contains = [b for b in buildings if q and q in _norm_house(str(b.get("buildingName", "")))]
    if len(contains) == 1:
        return contains[0]
    if len(contains) > 1:
        options = ", ".join(str(b.get("buildingName")) for b in contains[:20])
        raise ToeApiError(f"Будинок '{house}' неоднозначний на '{street_name}'. Варіанти: {options}")
    sample = ", ".join(str(b.get("buildingName")) for b in buildings[:25])
    raise ToeApiError(f"Будинок '{house}' не знайдено на '{street_name}'. Приклади: {sample}")


def get_schedule_for_group(group: str, days_back: int = 1, days_forward: int = 1) -> list[dict[str, Any]]:
    now = datetime.now()
    after = (now - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
    before = (now + timedelta(days=days_forward)).replace(hour=0, minute=0, second=0, microsecond=0)
    time_str = ""
    debug_key = base64.b64encode(time_str.encode("utf-8")).decode("ascii")
    data = _http_get_json(
        "/a_gpv_g",
        params={
            "after": after.strftime("%Y-%m-%dT12:00:00+00:00"),
            "before": before.strftime("%Y-%m-%dT00:00:00+00:00"),
            "group": group,
            "time": time_str,
        },
        extra_headers={"X-debug-key": debug_key},
    )
    if not isinstance(data, dict):
        raise ToeApiError("Несподіваний формат графіка.")
    members = data.get("hydra:member", [])
    return members if isinstance(members, list) else []


def _as_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("{"):
            try:
                p = json.loads(s)
                return p if isinstance(p, dict) else None
            except Exception:
                return None
    return None


def _extract_group_hours(data_json: Any, group: str) -> dict[str, Any] | None:
    obj = _as_dict(data_json)
    if obj is None:
        return None
    if group in obj and isinstance(obj[group], dict):
        inner = obj[group]
        if any(str(k).isdigit() for k in inner.keys()):
            return {str(k): v for k, v in inner.items()}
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
    keys = [str(k) for k in obj.keys()]
    digit_keys = [k for k in keys if k.isdigit() and 1 <= int(k) <= 24]
    if len(digit_keys) >= 12:
        return {str(k): v for k, v in obj.items()}
    return None


def _status_label(value: Any) -> str:
    s = str(value).strip().lower()
    return {
        "0": "light", "1": "off", "2": "maybe", "3": "maybe",
        "yes": "light", "no": "off", "on": "light", "off": "off",
        "true": "light", "false": "off", "light": "light", "dark": "off", "maybe": "maybe",
    }.get(s, s)


def _ranges_from_hours(hours: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for k, v in hours.items():
        ks = str(k).strip()
        if ks.isdigit():
            n = int(ks)
            if 1 <= n <= 24:
                items.append((n, _status_label(v)))
    if not items:
        return []
    items.sort(key=lambda x: x[0])
    ranges = []
    cur_s, cur_e, cur_st = items[0][0], items[0][0], items[0][1]
    for h, st in items[1:]:
        if st == cur_st and h == cur_e + 1:
            cur_e = h
        else:
            ranges.append((cur_s, cur_e, cur_st))
            cur_s, cur_e, cur_st = h, h, st
    ranges.append((cur_s, cur_e, cur_st))
    out = []
    for s_h, e_h, st in ranges:
        start = f"{(s_h-1) % 24:02d}:00"
        end = "24:00" if e_h == 24 else f"{e_h % 24:02d}:00"
        out.append({"from": start, "to": end, "status": st})
    return out


def _simplify_schedule_record(rec: dict[str, Any], group: str) -> dict[str, Any]:
    hours = _extract_group_hours(rec.get("dataJson"), group)
    return {
        "dateGraph": rec.get("dateGraph"),
        "description": rec.get("description"),
        "hours": hours,
        "ranges": _ranges_from_hours(hours) if hours else [],
        "hasDataJson": rec.get("dataJson") is not None,
    }


def lookup_address(settlement: str, street: str, house: str, include_schedule: bool = True) -> dict[str, Any]:
    cities = get_cities()
    if not cities:
        raise ToeApiError("API повернуло порожній список населених пунктів.")
    city = _pick_city(cities, settlement)
    city_id = city.get("id")
    city_name = str(city.get("name"))
    if not isinstance(city_id, int):
        raise ToeApiError("Некоректний ID населеного пункту.")
    streets = get_streets(city_id)
    street_obj = _pick_street(streets, street, city_name)
    street_id = street_obj.get("id")
    street_name = str(street_obj.get("name"))
    if not isinstance(street_id, int):
        raise ToeApiError("Некоректний ID вулиці.")
    buildings = get_buildings(city_id, street_id)
    building = _pick_building(buildings, house, street_name)

    group = str(building.get("chergGpv") or "").strip() or None
    result: dict[str, Any] = {
        "ok": True,
        "source": SITE_URL,
        "region": "Тернопільська область",
        "settlement": city_name,
        "street": street_name,
        "house": str(building.get("buildingName", house)),
        "group": group,  # черга/підчерга (ГПВ)
        "queues": {
            "gpv": building.get("chergGpv"),
            "gav": building.get("chergGav"),
            "achr": building.get("chergAchr"),
            "gvsp": building.get("chergGvsp"),
            "sgav": building.get("chergSgav"),
        },
        "schedule": [],
        "scheduleNote": None,
    }

    if include_schedule and group:
        try:
            members = get_schedule_for_group(group)
            records = members[-2:] if len(members) > 2 else members
            result["schedule"] = [_simplify_schedule_record(r, group) for r in records]
            if not records:
                result["scheduleNote"] = "Активний графік для цієї черги зараз не опубліковано в API."
        except ToeApiError as e:
            result["scheduleNote"] = f"Не вдалося отримати графік: {e}"
    elif not group:
        result["scheduleNote"] = "Для цієї адреси чергу/підчергу не визначено в API."
    return result
