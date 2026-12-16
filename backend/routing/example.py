"""Illustrative corridors and a moving storm. Never used for live requests."""

from datetime import datetime, timezone
from math import exp

from django.http import JsonResponse
from django.views.decorators.cache import cache_page
from django.views.decorators.http import require_GET

from . import geo, planner

CHICAGO = (41.88, -87.63)
DENVER = (39.74, -104.99)


def _route(via):
    coords = [CHICAGO, *via, DENVER]
    miles = geo.cumulative_miles(coords)
    seconds = [m * 3600 / 56 for m in miles]
    return dict(coords=coords, cum_mi=miles, cum_s=seconds, distance_mi=miles[-1],
                duration_s=seconds[-1], engine="example")


def _forecast(points, start, hours):
    def lookup(lat, lon):
        wind = [round(10 + 33 * exp(-((lon + 99 - h * .35) / 2.4)**2
                                    - ((lat - 42.15) / 1.85)**2), 1) for h in range(hours)]
        return dict(wind=wind, gust=[v + 6 for v in wind], rain=[0] * hours, snow=[0] * hours)
    return lookup, start, 0


@require_GET
@cache_page(600)
def example(request):
    origin = dict(zip(("lat", "lon"), CHICAGO), label="Chicago, IL")
    destination = dict(zip(("lat", "lon"), DENVER), label="Denver, CO")
    routes = [
        _route([(41.52, -88.08), (41.36, -89.13), (41.53, -90.58), (41.66, -91.53),
                (41.59, -93.62), (41.26, -95.94), (40.81, -96.7), (40.82, -98.38),
                (40.69, -99.08), (41.12, -100.77), (41.13, -101.72), (40.63, -103.21),
                (40.25, -103.8)]),
        _route([(41.52, -88.08), (40.48, -88.99), (39.8, -89.65), (38.63, -90.2),
                (38.95, -92.33), (39.1, -94.58), (39.05, -95.68), (38.84, -97.61),
                (38.87, -99.33), (39.35, -101.71), (39.3, -102.28), (39.26, -103.69)]),
        _route([(42.27, -89.09), (43.07, -89.4), (43.63, -89.77), (43.81, -91.25),
                (43.65, -93.37), (43.55, -96.73), (43.71, -98.03), (43.74, -100.39),
                (43.99, -102.24), (42.83, -103), (41.87, -103.66), (41.14, -104.82),
                (40.57, -105.06)]),
    ]
    departure = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
    return JsonResponse(planner.build_plan(origin, destination, routes, departure, 42000, 25, _forecast))
