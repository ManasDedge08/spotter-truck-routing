import json
import math
from datetime import datetime, timedelta, timezone

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import planner
from .providers import InvalidTrip, ProviderError
from .weather import WeatherNeeded

MAX_LOAD_LB = 120_000
INTERVALS = (10, 25, 50)


def _bad(message: str, status: int = 400) -> JsonResponse:
    return JsonResponse({"error": message}, status=status)


def _place(value) -> dict | None:
    """A geocoded place from the browser, or None if it is malformed."""
    if not isinstance(value, dict):
        return None
    lat, lon, label = value.get("lat"), value.get("lon"), value.get("label")
    if type(lat) not in (int, float) or type(lon) not in (int, float) or not isinstance(label, str):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return {"lat": float(lat), "lon": float(lon), "label": label.strip()[:200] or f"{lat:.4f}, {lon:.4f}"}


@require_GET
def health(request):
    return JsonResponse({"ok": True})


@csrf_exempt  # JSON API with no cookies or sessions
@require_POST
def plan(request):
    try:
        body = json.loads(request.body or b"{}")
    except (ValueError, RecursionError):
        return _bad("Body must be JSON.")

    if not isinstance(body, dict):
        return _bad("Body must be a JSON object.")
    origin, destination = _place(body.get("origin")), _place(body.get("destination"))
    if not origin or not destination:
        return _bad("Origin and destination must each be {lat, lon, label}.")
    if (origin["lat"], origin["lon"]) == (destination["lat"], destination["lon"]):
        return _bad("Origin and destination must differ.")

    try:
        departure = datetime.fromisoformat(str(body.get("departure", "")))
    except ValueError:
        return _bad("Departure must be an ISO 8601 date-time.")
    if departure.tzinfo is None:
        return _bad("Departure must include a time zone offset.")
    now = datetime.now(timezone.utc)
    if not now - timedelta(hours=1) <= departure <= now + timedelta(days=7):
        return _bad("Departure must be between now and 7 days ahead (forecast range).")

    load_lb = body.get("load_lb")
    if type(load_lb) not in (int, float):
        return _bad("Load weight must be a number of pounds.")
    if not 0 <= load_lb <= MAX_LOAD_LB:
        return _bad(f"Load weight must be between 0 and {MAX_LOAD_LB:,} lb.")

    interval = body.get("interval_mi", 25)
    if interval not in INTERVALS:
        return _bad("Checkpoint interval must be 10, 25 or 50 miles.")

    try:
        result = planner.plan(origin, destination, departure, load_lb, interval,
                              body.get("forecasts"), body.get("weather_token"))
    except WeatherNeeded as need:
        # The visitor's browser fetches these and repeats the request with `forecasts` and the token.
        return JsonResponse({"weather_urls": need.urls, "weather_token": need.token})
    except InvalidTrip as exc:
        return _bad(str(exc))
    except ProviderError as exc:
        return _bad(str(exc), status=502)
    return JsonResponse(result)
