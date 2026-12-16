from datetime import datetime, timedelta, timezone
from unittest import mock

from django.test import SimpleTestCase

from routing import geo, planner, weather


def straight_route(miles: float, mph: float = 50) -> dict:
    """A due-east line along the equator, sampled every mile, at constant speed."""
    deg_per_mile = 1 / 69.17
    coords = [(0.0, i * deg_per_mile) for i in range(int(miles) + 1)]
    cum = geo.cumulative_miles(coords)
    return {
        "coords": coords,
        "cum_mi": cum,
        "cum_s": [m / mph * 3600 for m in cum],
        "distance_mi": cum[-1],
        "duration_s": cum[-1] / mph * 3600,
        "engine": "test",
    }


class GeoTests(SimpleTestCase):
    def test_polyline6_round_trip_of_a_known_string(self):
        # Two points: (38.5, -120.2) and (40.7, -120.95), precision 5 example from Google's docs.
        self.assertEqual(geo.decode_polyline("_p~iF~ps|U_ulLnnqC", 5), [(38.5, -120.2), (40.7, -120.95)])

    def test_interpolate_gives_eta_proportional_to_distance(self):
        r = straight_route(100)
        lat, lon, sec = geo.interpolate(r["coords"], r["cum_mi"], r["cum_s"], 50)
        self.assertAlmostEqual(sec, 3600, delta=5)  # 50 mi at 50 mph

    def test_destination_then_distance_round_trips(self):
        p = geo.destination((40, -100), 90, 30)
        self.assertAlmostEqual(geo.haversine_mi((40, -100), p), 30, places=2)


class CheckpointTests(SimpleTestCase):
    def test_checkpoints_every_interval_and_at_the_destination(self):
        self.assertEqual(planner._checkpoint_miles(60, 25), [0, 25, 50, 60])

    def test_destination_close_to_a_multiple_is_not_duplicated(self):
        self.assertEqual(planner._checkpoint_miles(50.2, 25), [0, 25, 50.2])

    def test_short_trip_still_has_start_and_end(self):
        self.assertEqual(planner._checkpoint_miles(3, 50), [0, 3])


def fake_weather(storm_from_lon=None):
    """Calm everywhere, or 40 mph wind east of `storm_from_lon` at every hour."""
    def hourly(points, start, hours):
        start = start.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        out = {}
        for p in points:
            k = weather.grid_key(*p)
            windy = storm_from_lon is not None and k[1] >= storm_from_lon
            out[k] = {"wind": [40.0 if windy else 5.0] * hours, "gust": [0.0] * hours,
                      "rain": [0.0] * hours, "snow": [0.0] * hours}
        return (lambda lat, lon: out[weather.grid_key(lat, lon)]), start, 0.05
    return hourly


class PlanTests(SimpleTestCase):
    def setUp(self):
        self.departure = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=1)
        geocode = mock.patch("routing.providers.geocode", side_effect=lambda q: {"lat": 0, "lon": 0, "label": q})
        geocode.start()
        self.addCleanup(geocode.stop)

    def run_plan(self, routes, wx, load_lb=42_000, interval=25):
        with mock.patch("routing.providers.routes", return_value=routes), \
             mock.patch("routing.weather.hourly", side_effect=wx):
            return planner.plan("A", "B", self.departure, load_lb, interval)

    def test_heavy_load_in_strong_wind_avoids_the_windy_route(self):
        fast_windy = straight_route(100, mph=60)
        slow_calm = straight_route(100, mph=40)
        # Shift the calm route far north so the fake storm (east of lon 0.5) misses it.
        slow_calm["coords"] = [(10.0, -lon) for _, lon in slow_calm["coords"]]
        result = self.run_plan([fast_windy, slow_calm], fake_weather(storm_from_lon=0.5))
        best = next(r for r in result["routes"] if r["recommended"])
        self.assertEqual(best["id"], 1)
        windy = result["routes"][0]
        self.assertGreater(windy["summary"]["severe_miles"], 0)  # 40 mph + 42,000 lb is Severe
        self.assertIn("Severe", result["recommendation"]["reason"])

    def test_checkpoint_eta_uses_departure_plus_travel_time(self):
        result = self.run_plan([straight_route(100, mph=50)], fake_weather())
        cps = result["routes"][0]["checkpoints"]
        self.assertEqual([c["mile"] for c in cps][:4], [0, 25, 50, 75])
        self.assertAlmostEqual(cps[-1]["mile"], 100, delta=0.5)  # destination
        eta_50 = datetime.fromisoformat(cps[2]["eta"])
        self.assertAlmostEqual((eta_50 - self.departure).total_seconds(), 3600, delta=10)

    def test_heatmap_has_49_hours_and_a_risk_per_hour(self):
        result = self.run_plan([straight_route(100)], fake_weather())
        heat = result["heatmap"]
        self.assertEqual(len(heat["hours"]), 49)
        self.assertTrue(heat["points"])
        self.assertTrue(all(len(p["risk"]) == 49 for p in heat["points"]))

    def test_truck_position_is_none_after_arrival(self):
        result = self.run_plan([straight_route(50, mph=50)], fake_weather())
        positions = result["routes"][0]["positions"]
        self.assertIsNotNone(positions[0])
        self.assertIsNone(positions[5])

    def test_partial_hour_departure_and_forecast_buckets(self):
        self.departure = self.departure.replace(minute=15, second=0)

        def hourly(points, start, hours):
            series = {"wind": list(range(hours)), "gust": [0] * hours,
                      "rain": [0, 0.7] + [0] * (hours - 2), "snow": [0] * hours}
            return lambda lat, lon: series, start.replace(minute=0), 0.05

        result = self.run_plan([straight_route(100)], hourly)
        route, heat = result["routes"][0], result["heatmap"]
        self.assertEqual(heat["hours"][0], self.departure.isoformat())
        self.assertEqual(heat["hours"][-1], (self.departure + timedelta(hours=48)).isoformat())
        self.assertEqual(heat["points"][0]["risk"][:2], [3, 0])
        self.assertEqual(heat["points"][0]["risk"][-1], 4)  # 48 mph with the heavy load
        self.assertEqual(route["checkpoints"][0]["risk"], "Severe")
        self.assertEqual(route["checkpoints"][1]["wind_mph"], 1)
        self.assertEqual(route["checkpoints"][2]["risk"], "Low")
        self.assertEqual(route["positions"][1][1], route["checkpoints"][2]["lon"])

    def test_last_forecast_hour_includes_late_departure(self):
        self.departure = self.departure.replace(minute=59)
        result = self.run_plan([straight_route(60, mph=1)], fake_weather())
        route, heat = result["routes"][0], result["heatmap"]
        self.assertEqual(len(heat["points"][0]["risk"]), 49)
        self.assertEqual(route["checkpoints"][-1]["eta"], route["arrival"])

    def test_heatmap_follows_long_sparse_geometry_within_budget(self):
        route = straight_route(2500)
        for key in ("coords", "cum_mi", "cum_s"):
            route[key] = [route[key][0], route[key][-1]]
        cells, step = planner._corridor([route])
        self.assertLessEqual(len(cells), planner.MAX_HEAT_CELLS)
        self.assertTrue(any(17 < lon < 19 for _, lon in cells))
