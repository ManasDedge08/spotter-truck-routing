"""Turns a trip request into scored routes, checkpoints and a corridor heatmap."""

import math
from bisect import bisect_left
from datetime import datetime, timedelta

from . import geo, providers, risk, weather

HEATMAP_HOURS = 49  # hour 0 .. hour 48
CORRIDOR_STEP_DEG = 0.5  # heatmap grid spacing, ~30 mi
CORRIDOR_MI = 35  # how far either side of the routes the heatmap reaches
MAX_HEAT_CELLS = 160
ROUTE_NAMES = "ABC"


def _checkpoint_miles(total: float, interval: float) -> list[float]:
    """0, interval, 2*interval, ... and always the destination itself."""
    miles = [i * interval for i in range(int(total // interval) + 1) if i * interval < total - 0.5]
    return (miles or [0.0]) + [total]


def _position_at(route: dict, seconds: float) -> tuple[float, float] | None:
    """Where the truck is `seconds` after departure (None once it has arrived)."""
    cum_s, coords = route["cum_s"], route["coords"]
    if seconds <= 0:
        return coords[0]
    if seconds > cum_s[-1]:
        return None
    i = bisect_left(cum_s, seconds)
    span = cum_s[i] - cum_s[i - 1]
    t = (seconds - cum_s[i - 1]) / span if span else 0.0
    (a, b), (c, d) = coords[i - 1], coords[i]
    return a + (c - a) * t, b + (d - b) * t


def _grid_cells(pts, step: float) -> list[tuple[float, float]]:
    # Visit only the grid surrounding each sample, even on diagonal cross-country trips.
    cells = set()
    radius = CORRIDOR_MI / 69
    for lat, lon in pts:
        width = radius / max(0.01, math.cos(math.radians(lat)))
        for i in range(math.ceil((lat - radius) / step), math.floor((lat + radius) / step) + 1):
            for j in range(math.ceil((lon - width) / step), math.floor((lon + width) / step) + 1):
                cell = round(i * step, 3), round(j * step, 3)
                if abs(cell[0]) > 90 or abs(cell[1]) > 180 or cell in cells:
                    continue
                if geo.haversine_mi(cell, (lat, lon)) <= CORRIDOR_MI:
                    cells.add(cell)
    return sorted(cells)


def _corridor(routes: list[dict]) -> tuple[list[tuple[float, float]], float]:
    """Regular grid cells within CORRIDOR_MI of any route, for the heatmap.

    A fixed grid (rather than points along each route) keeps weather lookups few and
    makes the heatmap even. Long trips get a coarser grid to stay under MAX_HEAT_CELLS.
    """
    pts = [
        geo.interpolate(r["coords"], r["cum_mi"], r["cum_s"], mile)[:2]
        for r in routes for mile in _checkpoint_miles(r["distance_mi"], 8)
    ]
    step = CORRIDOR_STEP_DEG
    cells = _grid_cells(pts, step)
    while len(cells) > MAX_HEAT_CELLS:
        step = max(round(step + 0.02, 2), round(step * math.sqrt(len(cells) / MAX_HEAT_CELLS), 2))
        cells = _grid_cells(pts, step)
    return cells, step


def _assess_checkpoint(c: dict, departure: datetime, lead_s: float, lookup, load_lb: float) -> None:
    eta = departure + timedelta(seconds=c["seconds"])
    elapsed = (lead_s + c["seconds"]) / 3600
    hour = int(elapsed + 0.5)
    precip_hour = math.ceil(elapsed)
    s = lookup(c["lat"], c["lon"])
    a = risk.assess(s["wind"][hour], s["rain"][precip_hour], s["snow"][precip_hour], load_lb)
    c.update(
        eta=eta.isoformat(),
        wind_mph=round(s["wind"][hour], 1),
        gust_mph=round(s["gust"][hour], 1),
        rain_in_hr=round(s["rain"][precip_hour], 3),
        snow_in_hr=round(s["snow"][precip_hour], 3),
        level=a.level,
        risk=a.name,
        reasons=a.reasons,
    )
    c["lat"], c["lon"] = round(c["lat"], 5), round(c["lon"], 5)
    del c["seconds"]


def _route_result(idx: int, r: dict, cps: list[dict], departure: datetime) -> dict:
    positions = []
    for h in range(HEATMAP_HOURS):
        p = _position_at(r, h * 3600)
        positions.append([round(p[0], 5), round(p[1], 5)] if p else None)
    return {
        "id": idx,
        "name": f"Route {ROUTE_NAMES[idx]}",
        "geometry": [[round(lon, 5), round(lat, 5)] for lat, lon in geo.simplify(r["coords"], 0.3)],
        "engine": r["engine"],
        "distance_mi": round(r["distance_mi"], 1),
        "duration_s": round(r["duration_s"]),
        "arrival": (departure + timedelta(seconds=r["duration_s"])).isoformat(),
        "checkpoints": cps,
        "summary": risk.summarize(cps, r["duration_s"]),
        "positions": positions,
    }


def _heat_point(lat, lon, series, wind_start, precip_start, load_lb):
    wind = series["wind"][wind_start:wind_start + HEATMAP_HOURS]
    rain = series["rain"][precip_start:precip_start + HEATMAP_HOURS]
    snow = series["snow"][precip_start:precip_start + HEATMAP_HOURS]
    scores = [risk.score(w, r, sn, load_lb) for w, r, sn in zip(wind, rain, snow, strict=True)]
    return {
        "lat": lat,
        "lon": lon,
        "risk": [int(score) for score in scores],
        "score": scores,
    }


def plan(origin: dict, dest: dict, departure: datetime, load_lb: float, interval_mi: int,
         forecasts=None, weather_token=None) -> dict:
    """Origin and destination arrive geocoded by the browser. Raises weather.WeatherNeeded
    until the browser has sent the forecasts for this trip."""
    found = providers.routes(origin, dest, load_lb)
    return build_plan(origin, dest, found, departure, load_lb, interval_mi, weather.supplied(forecasts, weather_token))


def build_plan(origin: dict, dest: dict, found: list[dict], departure: datetime, load_lb: float,
               interval_mi: int, hourly) -> dict:
    # One weather lookup covers every checkpoint and the 0-48 h heatmap window.
    longest_h = max(r["duration_s"] for r in found) / 3600
    hours = max(HEATMAP_HOURS + 1, math.ceil(longest_h) + 2)

    checkpoint_sets = []
    for r in found:
        cps = []
        for mile in _checkpoint_miles(r["cum_mi"][-1], interval_mi):
            lat, lon, sec = geo.interpolate(r["coords"], r["cum_mi"], r["cum_s"], mile)
            cps.append({"mile": round(mile, 1), "lat": lat, "lon": lon, "seconds": sec})
        checkpoint_sets.append(cps)

    corridor, step = _corridor(found)
    all_points = [(c["lat"], c["lon"]) for cps in checkpoint_sets for c in cps] + corridor
    lookup, start, weather_res = hourly(all_points, departure, hours)
    lead_s = (departure - start).total_seconds()  # departure is up to 59 min after hour 0

    # Wind is instantaneous. Each precipitation bucket covers the preceding hour.
    wind_start = int(lead_s / 3600 + 0.5)
    precip_start = math.ceil(lead_s / 3600)
    routes_out = []
    for idx, (r, cps) in enumerate(zip(found, checkpoint_sets)):
        for c in cps:
            _assess_checkpoint(c, departure, lead_s, lookup, load_lb)
        routes_out.append(_route_result(idx, r, cps, departure))

    ranked = sorted(routes_out, key=lambda r: risk.rank_key(r["summary"]))
    for rank, r in enumerate(ranked, 1):
        r["rank"] = rank
        r["recommended"] = rank == 1
    best = ranked[0]

    heat = [
        _heat_point(lat, lon, lookup(lat, lon), wind_start, precip_start, load_lb)
        for lat, lon in corridor
    ]

    return {
        "origin": origin,
        "destination": dest,
        "departure": departure.isoformat(),
        "load_lb": load_lb,
        "interval_mi": interval_mi,
        "routes": routes_out,
        "recommendation": {
            "route_id": best["id"],
            "reason": risk.explain(best, [r for r in routes_out if r is not best]),
        },
        "weather_grid_deg": weather_res,
        "heatmap": {
            "step_deg": step,
            "start": departure.isoformat(),
            "hours": [(departure + timedelta(hours=h)).isoformat() for h in range(HEATMAP_HOURS)],
            "points": heat,
        },
    }
