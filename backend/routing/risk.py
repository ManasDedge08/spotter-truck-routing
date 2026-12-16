"""Weather risk rules from the brief, plus route scoring and ranking.

Levels are ordered integers so "worse" is simply "greater":
0 Low, 1 Moderate, 2 High, 3 Severe, 4 No Travel.
"""

from dataclasses import dataclass, field

LOW, MODERATE, HIGH, SEVERE, NO_TRAVEL = range(5)
LEVEL_NAMES = ["Low", "Moderate", "High", "Severe", "No Travel"]


def wind_level(mph: float) -> int:
    # <25 Low, 25-34 Moderate, 35-44 High, 45-54 Severe, >=55 No Travel
    return sum(mph >= edge for edge in (25, 35, 45, 55))


def rain_level(in_per_hr: float) -> int:
    # <0.10 Low, 0.10-0.25 Moderate, 0.25-0.50 High, 0.50-1.00 Severe, >1.00 No Travel
    if in_per_hr > 1.00:
        return NO_TRAVEL
    return sum(in_per_hr >= edge for edge in (0.10, 0.25, 0.50))


def snow_level(in_per_hr: float) -> int:
    # <0.5 Low, 0.5-1.0 Moderate, 1.0-2.0 High, 2.0-3.0 Severe, >3.0 No Travel
    if in_per_hr > 3.0:
        return NO_TRAVEL
    return sum(in_per_hr >= edge for edge in (0.5, 1.0, 2.0))


def loaded_wind_level(mph: float, load_lb: float) -> int:
    """Wind level after the load rules: heavy trucks are pushed up a level in strong wind."""
    level = wind_level(mph)
    if level == SEVERE and load_lb > 30_000:  # 45-54 mph
        return NO_TRAVEL
    if level == HIGH and load_lb > 40_000:  # 35-44 mph
        return SEVERE
    return level


@dataclass
class Assessment:
    level: int
    wind: int
    rain: int
    snow: int
    reasons: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return LEVEL_NAMES[self.level]


def assess(wind_mph: float, rain_in_hr: float, snow_in_hr: float, load_lb: float) -> Assessment:
    """Overall checkpoint risk is the worst of wind (load-adjusted), rain and snow."""
    w = loaded_wind_level(wind_mph, load_lb)
    r = rain_level(rain_in_hr)
    s = snow_level(snow_in_hr)
    reasons = []
    if w > LOW:
        bumped = w != wind_level(wind_mph)
        reasons.append(
            f"Wind {wind_mph:.0f} mph"
            + (f" with {load_lb:,.0f} lb load" if bumped else "")
            + f" → {LEVEL_NAMES[w]}"
        )
    if r > LOW:
        reasons.append(f"Rain {rain_in_hr:.2f} in/hr → {LEVEL_NAMES[r]}")
    if s > LOW:
        reasons.append(f"Snow {snow_in_hr:.2f} in/hr → {LEVEL_NAMES[s]}")
    return Assessment(max(w, r, s), w, r, s, reasons)


def _fraction(value: float, edges: tuple) -> float:
    """Position of `value` along band edges as a continuous 0-4 level."""
    for i in range(1, len(edges)):
        if value < edges[i]:
            return i - 1 + (value - edges[i - 1]) / (edges[i] - edges[i - 1])
    return 4.0


def score(wind_mph: float, rain_in_hr: float, snow_in_hr: float, load_lb: float) -> float:
    """Continuous 0-4 risk for the heatmap. The integer part is the checkpoint risk band."""
    smooth = max(
        _fraction(wind_mph, (0, 25, 35, 45, 55)),
        _fraction(rain_in_hr, (0, 0.10, 0.25, 0.50, 1.00)),
        _fraction(snow_in_hr, (0, 0.5, 1.0, 2.0, 3.0)),
    )
    level = max(loaded_wind_level(wind_mph, load_lb), rain_level(rain_in_hr), snow_level(snow_in_hr))
    # Rounding must not promote e.g. exactly 1 in/hr rain from Severe to No Travel.
    return min(level + 0.99, round(max(smooth, level), 2))


def segment_miles(checkpoints: list[dict]) -> list[tuple[float, int]]:
    """Miles between consecutive checkpoints, each rated at the worse of its two ends.

    Taking the worse end is deliberately conservative: a storm sampled at either end
    of a stretch counts for the whole stretch.
    """
    return [
        (b["mile"] - a["mile"], max(a["level"], b["level"]))
        for a, b in zip(checkpoints, checkpoints[1:])
    ]


def summarize(checkpoints: list[dict], duration_s: float) -> dict:
    segments = segment_miles(checkpoints)
    miles_by_level = [0.0] * 5
    for miles, level in segments:
        miles_by_level[level] += miles
    total = sum(miles_by_level)
    avg = sum(level * miles for miles, level in segments) / total if total else 0.0
    return {
        "miles_by_level": {LEVEL_NAMES[i]: round(m, 1) for i, m in enumerate(miles_by_level)},
        "no_travel_miles": round(miles_by_level[NO_TRAVEL], 1),
        "severe_miles": round(miles_by_level[SEVERE], 1),
        "high_miles": round(miles_by_level[HIGH], 1),
        "avg_risk": avg,
        "max_level": LEVEL_NAMES[max((c["level"] for c in checkpoints), default=LOW)],
        "duration_s": duration_s,
    }


def rank_key(summary: dict) -> tuple:
    """Brief's order: fewest Severe miles, fewest High miles, lowest average risk, shortest time.

    No Travel miles come first: a No Travel stretch is worse than any Severe one.
    """
    return (
        summary["no_travel_miles"],
        summary["severe_miles"],
        summary["high_miles"],
        summary["avg_risk"],
        summary["duration_s"],
    )


def _duration(seconds: float) -> str:
    if seconds < 60:
        return "under 1 min"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def _worst_weather(summary: dict) -> str:
    by_level = summary.get("miles_by_level") or {
        "No Travel": summary["no_travel_miles"], "Severe": summary["severe_miles"], "High": summary["high_miles"]}
    for name in reversed(LEVEL_NAMES[1:]):
        if by_level.get(name, 0) > 0:
            return f"crosses {by_level[name]:g} mi of {name}"
    return "has higher average risk"


def explain(best: dict, others: list[dict]) -> str:
    """Why the winner won against the runner-up, plus the trade-off when a faster route lost on weather."""
    s = best["summary"]
    if s["no_travel_miles"] > 0:
        return (
            "Every route crosses No Travel conditions. "
            f"{best['name']} has {s['no_travel_miles']:g} mi in those conditions. Check a later departure."
        )
    if not others:
        return f"{best['name']} is the only route found."
    reason = _reason(best, min(others, key=lambda r: rank_key(r["summary"])))
    fastest = min(others, key=lambda r: r["summary"]["duration_s"])
    saved = s["duration_s"] - fastest["summary"]["duration_s"]
    if saved > 0:
        reason += f" {fastest['name']} is {_duration(saved)} faster but {_worst_weather(fastest['summary'])}."
    return reason


def _reason(best: dict, next_route: dict) -> str:
    s, runner = best["summary"], next_route["summary"]
    for key, label in (
        ("no_travel_miles", "No Travel"),
        ("severe_miles", "Severe"),
        ("high_miles", "High"),
    ):
        if s[key] < runner[key]:
            return (
                f"{best['name']} has {s[key]:g} {label}-risk miles versus "
                f"{runner[key]:g} on the next best route."
            )
    if s["avg_risk"] < runner["avg_risk"]:
        return (
            f"{best['name']} and {next_route['name']} tie on Severe and High miles. "
            f"{best['name']} has lower average risk."
        )
    gap = runner["duration_s"] - s["duration_s"]
    if gap == 0:
        return f"{best['name']} and the next route tie on weather risk and travel time."
    return f"{best['name']} and {next_route['name']} have equal weather risk, and {best['name']} is {_duration(gap)} faster."
