import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from PySide6.QtCore import QThread, Signal

from . import constants
from . import log as _log
from .constants import load_settings, save_settings

log = _log.get("weather")

MAX_CITIES = 4
_LEGACY_KEYS = ("weather_city", "weather_geo2_for", "weather_lat", "weather_lon", "weather_place", "weather_places")

_GEOCODE = "https://geocoding-api.open-meteo.com/v1/search?"
_FORECAST = "https://api.open-meteo.com/v1/forecast?"


def load_cities(settings: dict) -> list:
    raw = settings.get("weather_cities")
    if not isinstance(raw, list):
        city = str(settings.get("weather_city") or "").strip()
        known = settings.get("weather_geo2_for") == city
        raw = [{"id": "home", "city": city, "lat": settings.get("weather_lat") if known else None,
                "lon": settings.get("weather_lon") if known else None,
                "place": str(settings.get("weather_place") or "") if known else ""}] if city else []
    return [e for e in raw if isinstance(e, dict) and e.get("id") and str(e.get("city") or "").strip()][:MAX_CITIES]


def store_cities(entries: list):
    fresh = load_settings()
    for key in _LEGACY_KEYS:
        fresh.pop(key, None)
    fresh["weather_cities"] = entries
    save_settings(fresh)


def remember_place(entry_id: str, lat, lon, place: str, lang: str):
    entries = load_cities(load_settings())
    for entry in entries:
        if entry["id"] == entry_id:
            if (entry.get("lat"), entry.get("lon"), entry.get("place"), entry.get("lang")) != (lat, lon, place, lang):
                entry.update(lat=lat, lon=lon, place=place, lang=lang)
                store_cities(entries)
            return


def set_home_city(text: str):
    text = text.strip()
    entries = load_cities(load_settings())
    if entries and entries[0]["city"] == text:
        return
    first = [{"id": os.urandom(4).hex(), "city": text, "lat": None, "lon": None, "place": ""}] if text else []
    store_cities(first + entries[1:])


STALE_AFTER = 1200
_CACHE_MAX_AGE = 3 * 86400


def _cache_path():
    return constants.SETTINGS_PATH.parent / "weather_cache.json"


def load_cache() -> dict:
    try:
        with open(_cache_path(), encoding="utf-8") as handle:
            found = json.load(handle)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def save_cache(entry_id: str, data: dict, keep: list):
    cache = {key: value for key, value in load_cache().items() if key in keep}
    cache[entry_id] = data
    path = _cache_path()
    try:
        temporary = path.with_suffix(".tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(cache, handle)
        os.replace(temporary, path)
    except OSError as e:
        _log.failure(log, "Could not save the forecast", e)


def as_of_now(data: dict, now: float):
    try:
        age = now - data["fetched"]
        if age < STALE_AFTER:
            return data
        if age > _CACHE_MAX_AGE:
            return None
        local = datetime.fromtimestamp(now, timezone.utc) + timedelta(seconds=data["offset"])
        stamp = local.strftime("%Y-%m-%dT%H:00")
        days = [day for day in data["days"] if day["date"] >= stamp[:10]]
        hour = next((h for h in data["hours"] if h[0] == stamp), None)
        if not days or hour is None:
            return None
        daylight = days[0]["sunrise"] <= local.strftime("%H:%M") <= days[0]["sunset"]
        return {**data, "days": days, "now": stamp, "temp": hour[2], "kind": hour[1], "day": daylight,
                "feels": None, "humidity": None, "wind": None}
    except (KeyError, TypeError, IndexError):
        return None


def _get(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "HOTS-Mail"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def kind(code: int, is_day: bool) -> str:
    if code == 0:
        return "sun" if is_day else "moon"
    if code in (1, 2):
        return "partly" if is_day else "partly_night"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (56, 57, 66, 67):
        return "sleet"
    if 51 <= code <= 55:
        return "drizzle"
    if 61 <= code <= 65 or 80 <= code <= 82:
        return "rain"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code >= 95:
        return "storm"
    return "cloud"


WET_MIN_CHANCE = 50
_WET = ("drizzle", "rain", "sleet", "snow", "storm")


def likely(name: str, chance) -> str:
    return "cloud" if name in _WET and chance is not None and chance < WET_MIN_CHANCE else name


def _num(values, index: int):
    try:
        value = values[index]
    except (TypeError, IndexError, KeyError):
        return None
    return None if value is None else round(value)


def pick_place(results: list, hint: str):
    """The place the user means. "Springfield" gives the first (largest) hit; "Springfield, US" or
    "Springfield, Illinois" the first hit whose country code, country or region matches the hint."""
    hint = hint.strip().lower()
    if hint:
        for hit in results:
            region = str(hit.get("admin1") or "").lower()
            if hint == str(hit.get("country_code") or "").lower() or hint in str(hit.get("country") or "").lower():
                return hit, str(hit.get("country_code") or "")
            if region and hint in region:
                return hit, str(hit.get("admin1") or "")
    return (results[0], str(results[0].get("country_code") or "")) if results else (None, "")


def _place_of(hit: dict) -> str:
    code = str(hit.get("country_code") or "")
    return f"{hit['name']}, {code}" if code else hit["name"]


def _localized(city: str, lang: str, lat, lon):
    try:
        found = _get(_GEOCODE + urlencode({"name": city.partition(",")[0].strip(), "count": 10, "language": lang}))
    except Exception as e:
        _log.failure(log, "Could not translate the place name", e)
        return None
    for hit in found.get("results") or []:
        if abs(hit["latitude"] - lat) < 0.1 and abs(hit["longitude"] - lon) < 0.1:
            return _place_of(hit)
    return None


def locate(city: str, lang: str, lat, lon, place: str, place_lang: str = ""):
    if lat is not None and lon is not None:
        if place and place_lang and place_lang != lang:
            translated = _localized(city, lang, lat, lon)
            if translated:
                return lat, lon, translated, lang
        return lat, lon, place, place_lang
    name, _, hint = city.partition(",")
    found = _get(_GEOCODE + urlencode({"name": name.strip(), "count": 10, "language": lang}))
    hit, _tag = pick_place(found.get("results") or [], hint)
    if hit is None:
        return None
    return hit["latitude"], hit["longitude"], _place_of(hit), lang


class WeatherFetcher(QThread):
    """Current weather and a short forecast from Open-Meteo (no key needed).
    Emits a dict, {"missing": True} when the city was not found, or None on failure (no network...)."""

    done = Signal(object)

    def __init__(self, city: str, lang: str, lat=None, lon=None, place: str = "", place_lang: str = "",
                 unit: str = "C", parent=None):
        super().__init__(parent)
        self._city = city
        self._lang = lang
        self._lat = lat
        self._lon = lon
        self._place = place
        self._place_lang = place_lang
        self._unit = "F" if unit == "F" else "C"

    def run(self):
        try:
            found = locate(self._city, self._lang, self._lat, self._lon, self._place, self._place_lang)
            if found is None:
                self.done.emit({"missing": True})
                return
            lat, lon, place, place_lang = found
            query = {
                "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 4,
                "current": "temperature_2m,weather_code,is_day",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}
            if self._unit == "F":
                query["temperature_unit"] = "fahrenheit"
            answer = _get(_FORECAST + urlencode(query))
            current = answer["current"]
            daily = answer.get("daily") or {}
            times = daily.get("time") or []
            hi, lo = daily.get("temperature_2m_max") or [], daily.get("temperature_2m_min") or []
            codes, rain = daily.get("weather_code") or [], daily.get("precipitation_probability_max") or []
            days = []
            for i in range(1, len(times)):          # 0 is today, shown with the current weather
                if _num(hi, i) is not None and _num(lo, i) is not None and _num(codes, i) is not None:
                    days.append((times[i], likely(kind(_num(codes, i), True), _num(rain, i)), _num(hi, i), _num(lo, i)))
            self.done.emit({
                "lat": lat, "lon": lon, "place": place, "place_lang": place_lang, "unit": self._unit,
                "temp": round(current["temperature_2m"]),
                "kind": kind(int(current["weather_code"]), bool(current["is_day"])),
                "hi": _num(hi, 0), "lo": _num(lo, 0), "rain": _num(rain, 0), "days": days[:3]})
        except Exception as e:
            _log.failure(log, "Could not fetch the weather", e)
            self.done.emit(None)


class SearchFetcher(QThread):
    done = Signal(object)

    def __init__(self, text: str, lang: str, parent=None):
        super().__init__(parent)
        self._text = text
        self._lang = lang

    def run(self):
        try:
            found = _get(_GEOCODE + urlencode({"name": self._text.partition(",")[0].strip(), "count": 8,
                                               "language": self._lang}))
            hits = []
            for hit in found.get("results") or []:
                label = ", ".join(str(x) for x in (hit["name"], hit.get("admin1"), hit.get("country")) if x)
                hits.append({"city": hit["name"], "label": label, "lat": hit["latitude"], "lon": hit["longitude"],
                             "place": _place_of(hit)})
            self.done.emit(hits)
        except Exception as e:
            _log.failure(log, "Could not search for a place", e)
            self.done.emit(None)


class ForecastFetcher(QThread):
    done = Signal(int, object)

    def __init__(self, cities: list, lang: str, unit: str = "C", parent=None):
        super().__init__(parent)
        self._cities = cities
        self._lang = lang
        self._unit = "F" if unit == "F" else "C"

    def run(self):
        for index, (city, lat, lon, place, place_lang) in enumerate(self._cities):
            try:
                found = locate(city, self._lang, lat, lon, place, place_lang)
                if found is None:
                    self.done.emit(index, {"missing": True})
                    continue
                self.done.emit(index, self._forecast(*found))
            except Exception as e:
                _log.failure(log, "Could not fetch the forecast", e)
                self.done.emit(index, None)

    def _forecast(self, lat, lon, place: str, place_lang: str) -> dict:
        query = {
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 14,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code,is_day",
            "hourly": "temperature_2m,weather_code,is_day,precipitation_probability",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                     "wind_speed_10m_max,sunrise,sunset"}
        if self._unit == "F":
            query.update(temperature_unit="fahrenheit", wind_speed_unit="mph")
        answer = _get(_FORECAST + urlencode(query))
        current, hourly, daily = answer["current"], answer["hourly"], answer["daily"]
        now = current["time"][:13] + ":00"
        now_kind = kind(int(current["weather_code"]), bool(current["is_day"]))
        hours = []
        for i, stamp in enumerate(hourly["time"]):
            if hourly["temperature_2m"][i] is None or hourly["weather_code"][i] is None:
                continue
            chance = _num(hourly["precipitation_probability"], i)
            name = kind(int(hourly["weather_code"][i]), bool(hourly["is_day"][i]))
            hours.append((stamp, name if stamp <= now else likely(name, chance), round(hourly["temperature_2m"][i]), chance))
        days = []
        for i, date in enumerate(daily["time"]):
            if None in (daily["weather_code"][i], daily["temperature_2m_max"][i], daily["temperature_2m_min"][i]):
                continue
            chance = _num(daily["precipitation_probability_max"], i)
            name = kind(int(daily["weather_code"][i]), True)
            days.append({"date": date, "kind": name if i == 0 and now_kind in _WET else likely(name, chance),
                         "hi": round(daily["temperature_2m_max"][i]), "lo": round(daily["temperature_2m_min"][i]),
                         "rain": chance, "wind": _num(daily["wind_speed_10m_max"], i),
                         "sunrise": str(daily["sunrise"][i])[11:16], "sunset": str(daily["sunset"][i])[11:16]})
        return {
            "lat": lat, "lon": lon, "place": place, "place_lang": place_lang, "unit": self._unit,
            "wind_unit": "mph" if self._unit == "F" else "km/h", "now": now,
            "temp": round(current["temperature_2m"]), "feels": round(current["apparent_temperature"]),
            "humidity": _num([current["relative_humidity_2m"]], 0), "wind": _num([current["wind_speed_10m"]], 0),
            "kind": now_kind, "day": bool(current["is_day"]), "hours": hours, "days": days,
            "offset": answer.get("utc_offset_seconds") or 0, "fetched": time.time()}
