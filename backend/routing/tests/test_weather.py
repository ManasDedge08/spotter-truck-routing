from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import requests
from django.core.cache import cache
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


class WeatherTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.get = self.enterContext(patch("routing.weather.requests.get"))
        self.response = self.get.return_value
        self.response.status_code = 200
        self.response.json.return_value = forecast()

    def test_grid_deduplication_utc_window_and_cache(self):
        local = datetime(2026, 12, 16, 14, 15, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        neighbor = (41.901, -87.601)
        lookup, start, resolution = weather.hourly([POINT, neighbor], local, 2)
        self.assertEqual(start, START)
        self.assertEqual(resolution, 0.05)
        self.assertEqual(lookup(*neighbor), {
            "wind": [10, 35], "gust": [22, 42], "rain": [0, 0.1], "snow": [0, 1],
        })
        params = self.get.call_args.kwargs["params"]
        self.assertEqual(params["latitude"], "41.90")
        self.assertEqual(params["start_hour"], "2026-12-16T08:00")
        self.assertEqual(params["end_hour"], "2026-12-16T09:00")
        cached, _, _ = weather.hourly([POINT], START, 2)
        self.assertEqual(cached(*POINT), lookup(*POINT))
        self.get.assert_called_once()

    def test_multiple_locations_preserve_their_forecasts(self):
        first, second = forecast(), forecast()
        second["location_id"] = 1
        second["hourly"]["wind_speed_10m"] = [55, 60]
        self.response.json.return_value = [first, second]
        lookup, _, _ = weather.hourly([POINT, (40, -80)], START, 2)
        self.assertEqual(lookup(*POINT)["wind"], [55, 60])
        self.assertEqual(lookup(40, -80)["wind"], [10, 35])
        self.response.json.return_value.reverse()
        with self.assertRaises(ProviderError):
            weather._fetch_batch([POINT, (40, -80)], START, 2)

    def test_missing_or_invalid_readings_never_treated_as_calm(self):
        for field, values in (
            ("time", ["2026-12-16T07:00", "2026-12-16T08:00"]),
            ("rain", [0, None]), ("showers", [0]), ("snowfall", [0, -1]),
            ("wind_speed_10m", [0, float("nan")]), ("wind_gusts_10m", [0, "22"]),
        ):
            with self.subTest(field=field):
                data = forecast()
                data["hourly"][field] = values
                self.response.json.return_value = data
                with self.assertRaises(ProviderError):
                    weather._fetch_batch([POINT], START, 2)

    def test_wrong_units_missing_locations_and_invalid_json(self):
        self.response.json.return_value["hourly_units"]["rain"] = "mm"
        with self.assertRaises(ProviderError):
            weather._fetch_batch([POINT], START, 2)
        self.response.json.return_value = [forecast()]
        with self.assertRaises(ProviderError):
            weather._fetch_batch([POINT, (40, -80)], START, 2)
        self.response.json.side_effect = ValueError("invalid response")
        with self.assertRaises(ProviderError):
            weather._fetch_batch([POINT], START, 2)

    def test_rate_limit_stops_without_retry(self):
        self.response.status_code = 429
        with self.assertRaisesRegex(ProviderError, "minute"):
            weather._fetch_batch([POINT], START, 2)
        self.get.assert_called_once()

    def test_recovers_once_from_connection_timeout(self):
        self.get.side_effect = [requests.Timeout(), self.response]
        self.assertEqual(weather._fetch_batch([POINT], START, 2)[POINT]["wind"], [10, 35])
        self.assertEqual(self.get.call_count, 2)

    def test_persistent_outage_has_bounded_retries(self):
        self.response.status_code = 503
        with self.assertRaisesRegex(ProviderError, "503"):
            weather._fetch_batch([POINT], START, 2)
        self.assertEqual(self.get.call_count, 2)

    @patch("routing.weather.BUDGET", 1)
    def test_grid_budget_is_enforced_even_on_long_trips(self):
        with self.assertRaises(ProviderError):
            weather.hourly([POINT, (40, -80)], START, 2)
        self.get.assert_not_called()
