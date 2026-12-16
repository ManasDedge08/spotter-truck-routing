"""Small geometry helpers: polyline decoding, distances, points along a line."""

import math
from bisect import bisect_left

EARTH_RADIUS_MI = 3958.8


def decode_polyline(encoded: str, precision: int = 6) -> list[tuple[float, float]]:
    """Decode a Google-style encoded polyline (Valhalla uses precision 6) to (lat, lon)."""
    coords, index, lat, lon = [], 0, 0, 0
    factor = 10**precision
    while index < len(encoded):
        for axis in (0, 1):
            shift = result = 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if axis == 0:
                lat += delta
            else:
                lon += delta
        coords.append((lat / factor, lon / factor))
    return coords


def haversine_mi(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MI * math.asin(math.sqrt(h))


def cumulative_miles(coords: list[tuple[float, float]]) -> list[float]:
    out = [0.0]
    for a, b in zip(coords, coords[1:]):
        out.append(out[-1] + haversine_mi(a, b))
    return out


def interpolate(coords, cum_mi, cum_s, mile: float) -> tuple[float, float, float]:
    """(lat, lon, seconds from start) at a given mile along the line."""
    if mile <= 0:
        return coords[0][0], coords[0][1], cum_s[0]
    if mile >= cum_mi[-1]:
        return coords[-1][0], coords[-1][1], cum_s[-1]
    i = bisect_left(cum_mi, mile)  # cum_mi[i-1] < mile <= cum_mi[i]
    span = cum_mi[i] - cum_mi[i - 1]
    t = (mile - cum_mi[i - 1]) / span if span else 0.0
    (lat0, lon0), (lat1, lon1) = coords[i - 1], coords[i]
    return (
        lat0 + (lat1 - lat0) * t,
        lon0 + (lon1 - lon0) * t,
        cum_s[i - 1] + (cum_s[i] - cum_s[i - 1]) * t,
    )


def bearing_deg(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    y = math.sin(lon2 - lon1) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    return math.degrees(math.atan2(y, x)) % 360


def destination(origin, bearing: float, miles: float) -> tuple[float, float]:
    """Point reached by travelling `miles` from `origin` on an initial `bearing`."""
    lat1, lon1 = map(math.radians, origin)
    brg = math.radians(bearing)
    d = miles / EARTH_RADIUS_MI
    lat2 = math.asin(math.sin(lat1) * math.cos(d) + math.cos(lat1) * math.sin(d) * math.cos(brg))
    lon2 = lon1 + math.atan2(
        math.sin(brg) * math.sin(d) * math.cos(lat1), math.cos(d) - math.sin(lat1) * math.sin(lat2)
    )
    return math.degrees(lat2), (math.degrees(lon2) + 540) % 360 - 180


def simplify(coords: list[tuple[float, float]], every_mi: float) -> list[tuple[float, float]]:
    """Keep a point roughly every `every_mi` miles (always keeps both ends)."""
    if len(coords) < 3:
        return list(coords)
    out, since = [coords[0]], 0.0
    for a, b in zip(coords, coords[1:]):
        since += haversine_mi(a, b)
        if since >= every_mi:
            out.append(b)
            since = 0.0
    if out[-1] != coords[-1]:
        out.append(coords[-1])
    return out
