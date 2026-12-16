import json
from datetime import datetime, timedelta, timezone

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import planner
from .providers import InvalidTrip, ProviderError

MAX_LOAD_LB = 120_000
INTERVALS = (10, 25, 50)


def _bad(message: str, status: int = 400) -> JsonResponse:
    return JsonResponse({"error": message}, status=status)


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
    origin, destination = body.get("origin"), body.get("destination")
    if not all(isinstance(q, str) and q.strip() for q in (origin, destination)):
        return _bad("Origin and destination are required.")
    origin, destination = origin.strip(), destination.strip()
    if max(len(origin), len(destination)) > 250:
        return _bad("Use place names or coordinates up to 250 characters.")
    if origin.casefold() == destination.casefold():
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
        result = planner.plan(origin, destination, departure, load_lb, interval)
    except InvalidTrip as exc:
        return _bad(str(exc))
    except ProviderError as exc:
        return _bad(str(exc), status=502)
    return JsonResponse(result)
