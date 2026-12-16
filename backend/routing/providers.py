"""Third-party lookups: geocoding (Nominatim, Photon) and routing (Valhalla, OSRM)."""

import hashlib
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

import requests
from django.conf import settings
from django.core.cache import cache

from . import geo

USER_AGENT = "weather-aware-truck-routing/1.0 (take-home demo)"
TIMEOUT = (4, 10)
TARE_LB = 35_000
VALHALLA_MAX_KM = 1495  # public server refuses requests whose legs sum past 1500 km as the crow flies
LB_PER_TONNE = 2204.62


class InvalidTrip(ValueError):
    """The request cannot identify two usable endpoints."""


class ProviderError(Exception):
    """A third-party service failed or returned nothing usable."""


_LATLON = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


_geo_lock = Lock()
_next_lookup = 0.0


def geocode(query: str) -> dict:
    """Place name (or "lat, lon") to {lat, lon, label}. Nominatim first, Photon if it is unreachable."""
    m = _LATLON.match(query)
    if m:
        lat, lon = float(m[1]), float(m[2])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise InvalidTrip(f"Coordinates out of range: {query}")
        return {"lat": lat, "lon": lon, "label": f"{lat:.4f}, {lon:.4f}"}

    key = "geocode:" + hashlib.sha1(query.strip().lower().encode()).hexdigest()
    if (hit := cache.get(key)) is not None:
        return hit
    try:
        hit = _nominatim(query)
    except ProviderError:
        hit = _photon(query)  # Nominatim refuses many shared cloud IPs (Render's included)
    if hit is None:
        raise InvalidTrip(f"Could not find '{query}'. Try including the state or country.")
    cache.set(key, hit, 60 * 60 * 24)
    return hit


def _lookup(url: str, params: dict, query: str):
    try:
        resp = requests.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        resp.raise_for_status()
        return resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise ProviderError(f"Geocoding failed for '{query}'") from exc


def _place(lat, lon, label) -> dict:
    try:
        lat, lon = float(lat), float(lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or not isinstance(label, str) or not label:
            raise ValueError()
    except (TypeError, ValueError, OverflowError) as exc:
        raise ProviderError("Invalid geocoding response") from exc
    return {"lat": lat, "lon": lon, "label": label}


def _nominatim(query: str) -> dict | None:
    global _next_lookup
    # Public Nominatim allows one request per second across the demo's worker threads.
    with _geo_lock:
        time.sleep(max(0.0, _next_lookup - time.monotonic()))
        _next_lookup = time.monotonic() + 1
    results = _lookup(settings.NOMINATIM_URL, {"q": query, "format": "json", "limit": 1}, query)
    if results == []:
        return None
    try:
        first = results[0]
        return _place(first["lat"], first["lon"], first["display_name"])
    except (TypeError, KeyError, IndexError) as exc:
        raise ProviderError("Invalid geocoding response") from exc


def _photon(query: str) -> dict | None:
    data = _lookup(settings.PHOTON_URL, {"q": query, "limit": 1}, query)
    try:
        features = data["features"]
        if not features:
            return None
        props = features[0]["properties"]
        lon, lat = features[0]["geometry"]["coordinates"]
        label = ", ".join(dict.fromkeys(props[k] for k in ("name", "state", "country") if props.get(k)))
        return _place(lat, lon, label)
    except (TypeError, KeyError, ValueError) as exc:
        raise ProviderError("Invalid geocoding response") from exc


def _valhalla(locations: list[dict], load_lb: float, alternates: int) -> list[dict]:
    body = {
        "locations": locations,
        "costing": "truck",
        "costing_options": {"truck": {"weight": round((load_lb + TARE_LB) / LB_PER_TONNE, 2)}},
        "units": "miles",
        "alternates": alternates,
        "directions_options": {"units": "miles"},
    }
    try:
        resp = requests.post(settings.VALHALLA_URL, json=body, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
    except requests.RequestException as exc:
        raise ProviderError("Routing service unreachable") from exc
    if resp.status_code == 400:
        raise ProviderError("No truck route found. Check both locations and the load.")
    if not resp.ok:
        raise ProviderError(f"Routing service error ({resp.status_code})")
    try:
        data = resp.json()
        trips = [data["trip"]] + [a["trip"] for a in data.get("alternates", [])]
        return [_parse_trip(t) for t in trips]
    except (TypeError, KeyError, IndexError, ValueError, OverflowError) as exc:
        raise ProviderError("Invalid truck route data") from exc


def _route(coords, seconds, miles, duration, engine):
    """Align the shape with route totals, including turn delays omitted from segment times."""
    if any(not (-90 <= lat <= 90 and -180 <= lon <= 180) for lat, lon in coords):
        raise ProviderError("Routing service returned invalid coordinates.")
    cum_mi = geo.cumulative_miles(coords)
    if not all(math.isfinite(v) and v > 0 for v in (miles, duration, cum_mi[-1])):
        raise ProviderError("No usable road segment found between these locations.")
    if any(not math.isfinite(t) or t < prev for prev, t in zip(seconds, seconds[1:])):
        raise ProviderError("Routing service returned invalid travel times.")
    # Some OSRM profiles return annotations on a different geometry. Keep the destination.
    if len(coords) != len(seconds) or seconds[-1] <= 0:
        seconds = cum_mi
    return {
        "coords": coords,
        "cum_mi": [d / cum_mi[-1] * miles for d in cum_mi],
        "cum_s": [t / seconds[-1] * duration for t in seconds],
        "distance_mi": miles,
        "duration_s": duration,
        "engine": engine,
    }


def _parse_trip(trip: dict) -> dict:
    """Flatten Valhalla legs into one line with cumulative miles and seconds per point."""
    coords: list[tuple[float, float]] = []
    seconds: list[float] = []
    for leg in trip["legs"]:
        shape = geo.decode_polyline(leg["shape"], 6)
        point_s = [0.0] * len(shape)  # time to reach point i from point i-1
        for man in leg["maneuvers"]:
            b, e = man["begin_shape_index"], man["end_shape_index"]
            dists = [geo.haversine_mi(shape[i], shape[i + 1]) for i in range(b, e)]
            total = sum(dists)
            for k, d in enumerate(dists):
                point_s[b + k + 1] += man["time"] * (d / total if total else 1 / len(dists))
        start = 1 if coords else 0  # the next leg starts where the last one ended
        offset = seconds[-1] if seconds else 0.0
        running = offset
        for i in range(start, len(shape)):
            running += point_s[i]
            coords.append(shape[i])
            seconds.append(running)
    return _route(coords, seconds, trip["summary"]["length"], trip["summary"]["time"], "valhalla-truck")


def _osrm(points: list[dict], alternatives: bool) -> list[dict]:
    """Car routing from the public OSRM server. Fallback only, no truck restrictions."""
    path = ";".join(f"{p['lon']},{p['lat']}" for p in points)
    params = {
        "alternatives": "3" if alternatives else "false",
        "overview": "full",
        "geometries": "polyline6",
        "annotations": "duration",
    }
    try:
        resp = requests.get(f"{settings.OSRM_URL}/{path}", params=params, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as exc:
        raise ProviderError("Routing service unreachable") from exc
    if not isinstance(data, dict) or data.get("code") != "Ok" or not data.get("routes"):
        raise ProviderError("No route found")
    out = []
    try:
        for r in data["routes"]:
            coords = geo.decode_polyline(r["geometry"], 6)
            seconds = [0.0]
            for leg in r["legs"]:
                for duration in leg["annotation"]["duration"]:
                    seconds.append(seconds[-1] + duration)
            out.append(_route(coords, seconds, r["distance"] / 1609.344, r["duration"], "osrm-car"))
    except (TypeError, KeyError, IndexError, ValueError, OverflowError) as exc:
        raise ProviderError("Invalid road route data") from exc
    return out


def _straight_km(points: list[dict]) -> float:
    return sum(
        geo.haversine_mi((a["lat"], a["lon"]), (b["lat"], b["lon"])) * 1.609344
        for a, b in zip(points, points[1:])
    )


def _overlap(candidate: dict, existing: dict, tolerance_mi: float = 2.0) -> float:
    """Share of the candidate's length that runs within `tolerance_mi` of an existing route."""
    cand = geo.simplify(candidate["coords"], 2.5 * tolerance_mi)
    ref = geo.simplify(existing["coords"], tolerance_mi)
    near = sum(any(geo.haversine_mi(p, q) <= tolerance_mi for q in ref) for p in cand)
    return near / len(cand)


def _detour_vias(origin: dict, dest: dict) -> list[dict]:
    """Through-points either side of the straight line, to coax out distinct corridors."""
    a, b = (origin["lat"], origin["lon"]), (dest["lat"], dest["lon"])
    straight = geo.haversine_mi(a, b)
    brg = geo.bearing_deg(a, b)
    vias = []
    # Six tries keep us polite to the public routing server. Avoid duplicate capped offsets.
    for frac, side, scale in (
        (0.5, 90, 0.18), (0.5, -90, 0.18), (0.5, 90, 0.3),
        (0.5, -90, 0.3), (0.35, 90, 0.22), (0.65, -90, 0.22),
    ):
        mid = geo.destination(a, brg, straight * frac)
        off = min(straight, 540) * scale
        lat, lon = geo.destination(mid, brg + side, off)
        vias.append({"lat": lat, "lon": lon})
    return vias


def _detour(ends: list[dict], via: dict, load_lb: float, use_valhalla: bool) -> dict | None:
    try:
        if not use_valhalla:
            return _osrm([ends[0], via, ends[1]], alternatives=False)[0]
        # A through waypoint avoids joining independent routes on different roads.
        points = [ends[0], via, ends[1]]
        if _straight_km(points) <= VALHALLA_MAX_KM:
            return _valhalla(points, load_lb, alternates=0)[0]
        # Near the demo server's limit, start leg two at the snapped end of leg one.
        first = _valhalla(points[:2], load_lb, alternates=0)[0]
        lat, lon = first["coords"][-1]
        second = _valhalla([{"lat": lat, "lon": lon}, ends[1]], load_lb, alternates=0)[0]
        if geo.haversine_mi((lat, lon), second["coords"][0]) > 0.01:
            return None
        return {
            "coords": first["coords"] + second["coords"][1:],
            "cum_mi": first["cum_mi"] + [first["distance_mi"] + d for d in second["cum_mi"][1:]],
            "cum_s": first["cum_s"] + [first["duration_s"] + t for t in second["cum_s"][1:]],
            "distance_mi": first["distance_mi"] + second["distance_mi"],
            "duration_s": first["duration_s"] + second["duration_s"],
            "engine": first["engine"],
        }
    except ProviderError:
        return None


def routes(origin: dict, dest: dict, load_lb: float, want: int = 3) -> list[dict]:
    """Up to `want` distinct routes, fastest first.

    Valhalla's truck profile (which respects the truck's weight) is used whenever the
    public server accepts the trip; longer trips fall back to OSRM car routing.
    """
    ends = [{"lat": origin["lat"], "lon": origin["lon"]}, {"lat": dest["lat"], "lon": dest["lon"]}]
    if ends[0] == ends[1]:
        raise InvalidTrip("Origin and destination must differ.")
    use_valhalla = _straight_km(ends) <= VALHALLA_MAX_KM
    direct = _valhalla(ends, load_lb, alternates=want - 1) if use_valhalla else _osrm(ends, alternatives=True)
    found = []
    for route in direct:
        if all(route["coords"] != other["coords"] for other in found):
            found.append(route)
    if len(found) >= want:
        return sorted(found, key=lambda r: r["duration_s"])[:want]

    fastest = min(r["duration_s"] for r in found)
    vias = [dict(v, type="through") if use_valhalla else v for v in _detour_vias(origin, dest)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i in range(0, len(vias), 3):
            # Stop after the first batch if it yields enough distinct alternatives.
            candidates = pool.map(lambda v: _detour(ends, v, load_lb, use_valhalla), vias[i:i + 3])
            for cand in sorted(filter(None, candidates), key=lambda c: c["duration_s"]):
                if len(found) == want or cand["duration_s"] > fastest * 1.6:
                    break
                tolerance = min(2.0, cand["distance_mi"] / 20)
                if all(_overlap(cand, r, tolerance) < 0.8 for r in found):
                    found.append(cand)
            if len(found) == want:
                break
    return sorted(found, key=lambda r: r["duration_s"])
