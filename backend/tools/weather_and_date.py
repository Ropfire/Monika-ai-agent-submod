"""Real-world weather (Open-Meteo) and date/relationship calendar context tools."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, Optional

import httpx

from backend.api.maica import OFFLINE_CITIES_COORDINATES

WEATHER_CODES_RU = {
    0: "ясно",
    1: "преимущественно ясно",
    2: "переменная облачность",
    3: "пасмурно",
    45: "туман",
    48: "изморозь",
    51: "лёгкая морось",
    53: "морось",
    55: "сильная морось",
    61: "небольшой дождь",
    63: "дождь",
    65: "сильный дождь",
    71: "небольшой снег",
    73: "снег",
    75: "сильный снегопад",
    77: "снежная крупа",
    80: "ливень",
    81: "сильный ливень",
    82: "проливной дождь",
    85: "снегопад",
    86: "сильный снегопад",
    95: "гроза",
    96: "гроза с градом",
    99: "сильная гроза с градом",
}

WEEKDAYS_RU = [
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
]


class WeatherError(Exception):
    pass


def _resolve_city_coords(city: str) -> Dict[str, Any]:
    clean = (city or "").strip()
    if not clean:
        raise WeatherError("Город не указан")

    key = clean.split(",")[0].strip().lower()
    if key in OFFLINE_CITIES_COORDINATES:
        return dict(OFFLINE_CITIES_COORDINATES[key])

    try:
        with httpx.Client(timeout=6.0) as client:
            resp = client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": clean, "count": 1, "language": "ru", "format": "json"},
            )
            resp.raise_for_status()
            results = resp.json().get("results") or []
            if results:
                r0 = results[0]
                return {
                    "latitude": float(r0["latitude"]),
                    "longitude": float(r0["longitude"]),
                    "name": r0.get("name") or clean,
                    "country": r0.get("country", ""),
                    "timezone": r0.get("timezone", "auto"),
                }
    except Exception as exc:
        raise WeatherError(f"Не удалось определить координаты города '{clean}': {type(exc).__name__}") from exc

    raise WeatherError(f"Город '{clean}' не найден")


def get_weather(city: Optional[str] = None, default_city: Optional[str] = None) -> Dict[str, Any]:
    """Fetch current real-world weather via Open-Meteo (no API key required)."""
    target_city = (city or "").strip() or (default_city or "").strip()
    if not target_city:
        raise WeatherError("Город не указан и не задан в профиле игрока")

    geo = _resolve_city_coords(target_city)
    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": geo["latitude"],
                    "longitude": geo["longitude"],
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                    "timezone": geo.get("timezone") or "auto",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        raise WeatherError(f"Сервис погоды недоступен: {type(exc).__name__}") from exc

    cur = payload.get("current") or {}
    code = int(cur.get("weather_code", -1)) if cur.get("weather_code") is not None else -1
    return {
        "city": geo.get("name") or target_city,
        "country": geo.get("country", ""),
        "temperature_c": cur.get("temperature_2m"),
        "feels_like_c": cur.get("apparent_temperature"),
        "humidity_percent": cur.get("relative_humidity_2m"),
        "wind_kmh": cur.get("wind_speed_10m"),
        "condition": WEATHER_CODES_RU.get(code, "неизвестно"),
        "weather_code": code,
        "observed_at": cur.get("time"),
    }


def get_date_context(core_memory: Optional[Any] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return exact local date/time, weekday, time of day, and relationship milestones."""
    current = now or datetime.now()
    hour = current.hour
    if 5 <= hour < 12:
        tod = "утро"
    elif 12 <= hour < 17:
        tod = "день"
    elif 17 <= hour < 23:
        tod = "вечер"
    else:
        tod = "ночь"

    result: Dict[str, Any] = {
        "date": current.strftime("%Y-%m-%d"),
        "time": current.strftime("%H:%M"),
        "weekday": WEEKDAYS_RU[current.weekday()],
        "time_of_day": tod,
        "is_weekend": current.weekday() >= 5,
    }

    if core_memory is not None:
        facts = list(getattr(core_memory, "key_relationship_facts", None) or [])
        prefs = dict(getattr(core_memory, "active_player_preferences", None) or {})
        result["player_name"] = getattr(core_memory, "player_name", None)
        result["affection_status"] = getattr(core_memory, "affection_status", None)
        result["geolocation"] = prefs.get("geolocation")
        if facts:
            result["relationship_milestones"] = facts[:6]

    # Relationship start fallback (Feb 12, 2021) if mentioned in milestones
    anniversary = date(current.year, 2, 12)
    if anniversary < current.date():
        anniversary = date(current.year + 1, 2, 12)
    result["days_until_feb12_anniversary"] = (anniversary - current.date()).days

    return result
