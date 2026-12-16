from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from urllib.parse import parse_qs, urlparse

from django.test import SimpleTestCase

from routing import weather
from routing.providers import ProviderError


START = datetime(2026, 12, 16, 8, tzinfo=timezone.utc)
POINT = (41.9, -87.6)


def forecast():
    return {
        "hourly_units": {
            "wind_speed_10m": "mp/h", "wind_gusts_10m": "mp/h",
            "rain": "inch", "showers": "inch", "snowfall": "inch",
        },
        "hourly": {
            "time": ["2026-12-16T08:00", "2026-12-16T09:00"],
            "wind_speed_10m": [10, 35], "wind_gusts_10m": [22, 42],
            "rain": [0, 0.03], "showers": [0, 0.07], "snowfall": [0, 1.0],
        },
    }


def ask(points, start=START, hours=2):
    """First request: the URLs to fetch and the token to send back."""
    try:
        weather.supplied(None)(points, start, hours)
    except weather.WeatherNeeded as need:
        return need.urls, need.token
    raise AssertionError("expected WeatherNeeded")


def answer(points, forecasts, start=START, hours=2):
    """Second request: forecasts sent back with the token from the first."""
    _, token = ask(points, start, hours)
    return weather.supplied(forecasts, token)(points, start, hours)


class WeatherTests(SimpleTestCase):
    def test_grid_deduplication_and_utc_window(self):
        local = datetime(2026, 12, 16, 14, 15, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        neighbor = (41.901, -87.601)
        urls, _ = ask([POINT, neighbor], local)
        query = parse_qs(urlparse(urls[0]).query)
        self.assertEqual(query["latitude"], ["41.90"])  # both points share one cell
        self.assertEqual(query["start_hour"], ["2026-12-16T08:00"])
        self.assertEqual(query["end_hour"], ["2026-12-16T09:00"])
        lookup, start, resolution = answer([POINT, neighbor], [forecast()], local)
        self.assertEqual((start, resolution), (START, 0.05))
        self.assertEqual(lookup(*neighbor), {
            "wind": [10, 35], "gust": [22, 42], "rain": [0, 0.1], "snow": [0, 1],
        })

    def test_multiple_locations_preserve_their_forecasts(self):
        first, second = forecast(), forecast()
        second["location_id"] = 1
        second["hourly"]["wind_speed_10m"] = [55, 60]
        points = [POINT, (40, -80)]
        lookup, _, _ = answer(points, [[first, second]])
        self.assertEqual(lookup(*POINT)["wind"], [55, 60])
        self.assertEqual(lookup(40, -80)["wind"], [10, 35])
        with self.assertRaises(ProviderError):
            answer(points, [[second, first]])

    def test_missing_or_invalid_readings_never_treated_as_calm(self):
        for field, values in (
            ("time", ["2026-12-16T07:00", "2026-12-16T08:00"]),
            ("rain", [0, None]), ("showers", [0]), ("snowfall", [0, -1]),
            ("wind_speed_10m", [0, float("nan")]), ("wind_gusts_10m", [0, "22"]),
        ):
            with self.subTest(field=field):
                data = forecast()
                data["hourly"][field] = values
                with self.assertRaises(ProviderError):
                    answer([POINT], [data])

    def test_wrong_units_missing_locations_and_junk(self):
        data = forecast()
        data["hourly_units"]["rain"] = "mm"
        for forecasts, points in (([data], [POINT]), ([[forecast()]], [POINT, (40, -80)]),
                                  (["not a forecast"], [POINT]), ([], [POINT]), ("x", [POINT])):
            with self.subTest(forecasts=forecasts), self.assertRaises(ProviderError):
                answer(points, forecasts)

    def test_forecasts_for_other_places_are_refused(self):
        _, token = ask([(40, -80)])
        with self.assertRaisesRegex(ProviderError, "Plan the trip again"):
            weather.supplied([forecast()], token)([POINT], START, 2)
        with self.assertRaisesRegex(ProviderError, "Plan the trip again"):
            weather.supplied([forecast()], None)([POINT], START, 2)

    @patch("routing.weather.BUDGET", 1)
    def test_grid_budget_is_enforced_even_on_long_trips(self):
        with self.assertRaises(ProviderError):
            ask([POINT, (40, -80)])
