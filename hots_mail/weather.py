import json
import urllib.request
from urllib.parse import urlencode

from PySide6.QtCore import QThread, Signal

from . import log as _log

log = _log.get("weather")

_GEOCODE = "https://geocoding-api.open-meteo.com/v1/search?"
_FORECAST = "https://api.open-meteo.com/v1/forecast?"


def _get(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "HOTS-Mail"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def kind(code: int, is_day: bool) -> str:
    """Which picture (see weather_icons) shows a WMO weather code."""
    if code == 0:
        return "sun" if is_day else "moon"
    if code in (1, 2):
        return "partly" if is_day else "partly_night"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (56, 57, 66, 67):
        return "sleet"                  # freezing drizzle / freezing rain
    if 51 <= code <= 55:
        return "drizzle"
    if 61 <= code <= 65 or 80 <= code <= 82:
        return "rain"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code >= 95:
        return "storm"
    return "cloud"


def _num(values, index: int):
    """values[index] rounded, or None when the API did not give it."""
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


class WeatherFetcher(QThread):
    """Current weather and a short forecast from Open-Meteo (no key needed).
    Emits a dict, {"missing": True} when the city was not found, or None on failure (no network...)."""

    done = Signal(object)

    def __init__(self, city: str, lang: str, lat=None, lon=None, place: str = "", unit: str = "C", parent=None):
        super().__init__(parent)
        self._city = city
        self._lang = lang
        self._lat = lat
        self._lon = lon
        self._place = place
        self._unit = "F" if unit == "F" else "C"

    def run(self):
        try:
            lat, lon, place = self._lat, self._lon, self._place
            if lat is None or lon is None:
                name, _, hint = self._city.partition(",")
                found = _get(_GEOCODE + urlencode({"name": name.strip(), "count": 10, "language": self._lang}))
                hit, tag = pick_place(found.get("results") or [], hint)
                if hit is None:
                    self.done.emit({"missing": True})
                    return
                lat, lon = hit["latitude"], hit["longitude"]
                place = f"{hit['name']}, {tag}" if tag else hit["name"]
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
                    days.append((times[i], kind(_num(codes, i), True), _num(hi, i), _num(lo, i)))
            self.done.emit({
                "lat": lat, "lon": lon, "place": place, "unit": self._unit,
                "temp": round(current["temperature_2m"]),
                "kind": kind(int(current["weather_code"]), bool(current["is_day"])),
                "hi": _num(hi, 0), "lo": _num(lo, 0), "rain": _num(rain, 0), "days": days[:3]})
        except Exception as e:
            _log.failure(log, "Could not fetch the weather", e)
            self.done.emit(None)
