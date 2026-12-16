"""Hourly forecasts from Open-Meteo, fetched in batches and cached."""

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests
from django.conf import settings
from django.core.cache import cache

from .providers import USER_AGENT, ProviderError

BATCH = 60  # Open-Meteo accepts many locations per request; keep URLs a sane length
UNITS = {
    "wind_speed_10m": ("mp/h", "mph"),
    "wind_gusts_10m": ("mp/h", "mph"),
    "rain": ("inch",), "showers": ("inch",), "snowfall": ("inch",),
}
CACHE_S = 30 * 60


RESOLUTIONS = (0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.75, 1.0)  # degrees; finest first
# Locations per plan. Open-Meteo's free tier counts each location against a per-IP quota
# (600/min, 10,000/day) that shared hosting IPs also spend, so keep each plan small.
BUDGET = 150


def grid_key(lat: float, lon: float, res: float = 0.05) -> tuple[float, float]:
    """Snap to a grid so nearby points share one forecast (0.05 deg is ~3-5 km)."""
    return round(round(lat / res) * res, 3), round(round(lon / res) * res, 3)


def _fetch_batch(keys: list[tuple[float, float]], start: datetime, hours: int) -> dict:
    end = start + timedelta(hours=hours - 1)
    params = {
        "latitude": ",".join(f"{k[0]:.2f}" for k in keys),
        "longitude": ",".join(f"{k[1]:.2f}" for k in keys),
        "hourly": ",".join(UNITS),
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "GMT",
        "start_hour": start.strftime("%Y-%m-%dT%H:00"),
        "end_hour": end.strftime("%Y-%m-%dT%H:00"),
    }
    for attempt in range(2):
        try:
            resp = requests.get(
                settings.OPEN_METEO_URL, params=params, timeout=(4, 10), headers={"User-Agent": USER_AGENT}
            )
        except (requests.Timeout, requests.ConnectionError) as exc:
            if attempt:  # timeouts happen under load; retry
                raise ProviderError("Weather service unavailable.") from exc
            continue
        except requests.RequestException as exc:
            raise ProviderError("Weather service unavailable.") from exc
        if resp.status_code == 429:  # free tier is limited per minute; wait for the window to roll
            raise ProviderError("Weather service is rate limiting us. Try again in a minute.")
        if resp.status_code == 200:
            break
        if attempt or resp.status_code < 500:
            raise ProviderError(f"Weather service error ({resp.status_code})")

    return _parse_forecast(resp, keys, start, hours)


def _parse_forecast(resp: requests.Response, keys: list[tuple[float, float]], start: datetime, hours: int) -> dict:
    times = [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(hours)]
    out = {}
    try:
        data = resp.json()
        if isinstance(data, dict):  # a single location comes back unwrapped
            data = [data]
        for i, (key, loc) in enumerate(zip(keys, data, strict=True)):
            h = loc["hourly"]
            if loc.get("location_id", i) != i or loc.get("utc_offset_seconds", 0) != 0 or h["time"] != times:
                raise ValueError("Wrong forecast location or time")
            # Missing readings must never be interpreted as calm weather.
            for name, units in UNITS.items():
                values = h[name]
                if loc["hourly_units"][name] not in units or not isinstance(values, list) or len(values) != hours:
                    raise ValueError(f"Wrong units or forecast length for {name}")
                if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in values):
                    raise ValueError(f"Invalid forecast for {name}")
            out[key] = {
                "wind": h["wind_speed_10m"],
                "gust": h["wind_gusts_10m"],
                # Showers are rain too; Open-Meteo reports them separately.
                "rain": [round(r + s, 3) for r, s in zip(h["rain"], h["showers"])],
                "snow": h["snowfall"],
            }
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ProviderError("Incomplete weather forecast. Try an earlier departure or retry later.") from exc
    return out


def hourly(points: list[tuple[float, float]], start: datetime, hours: int):
    """Forecast series for each point, `hours` long, beginning at `start` floored to the hour (UTC).

    Uses the finest grid that keeps the request within BUDGET locations, so very long
    trips sampled every 10 miles still fit the free tier.
    Returns (lookup(lat, lon) -> {"wind", "gust", "rain", "snow"} lists, start_hour, resolution).
    """
    start = start.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    for res in RESOLUTIONS:
        keys = sorted({grid_key(*p, res) for p in points})
        if len(keys) <= BUDGET:
            break
    else:
        raise ProviderError("Too many forecast locations. Try a shorter trip or wider checkpoint spacing.")
    tag = f"wx:{start:%Y%m%d%H}:{hours}"
    found, missing = {}, []
    for k in keys:
        hit = cache.get(f"{tag}:{k[0]}:{k[1]}")
        if hit is None:
            missing.append(k)
        else:
            found[k] = hit
    batches = [missing[i : i + BATCH] for i in range(0, len(missing), BATCH)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for result in pool.map(lambda b: _fetch_batch(b, start, hours), batches):
            for k, series in result.items():
                cache.set(f"{tag}:{k[0]}:{k[1]}", series, CACHE_S)
                found[k] = series
    return (lambda lat, lon: found[grid_key(lat, lon, res)]), start, res
