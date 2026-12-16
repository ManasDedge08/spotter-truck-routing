from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.test import SimpleTestCase

from routing import providers
from .test_planner import fake_weather


class ProviderTests(SimpleTestCase):
    def test_trip_uses_reported_distance_and_duration(self):
        data = {
            "legs": [{"shape": "_p~iF~ps|U_ulLnnqC", "maneuvers": [
                {"begin_shape_index": 0, "end_shape_index": 1, "time": 90},
            ]}],
            "summary": {"time": 100, "length": 15.1},
        }
        route = providers._parse_trip(data)
        self.assertEqual(route["cum_mi"], [0, 15.1])
        self.assertEqual(route["cum_s"], [0, 100])

    @patch("routing.providers.requests.get")
    def test_osrm_preserves_destination_when_annotations_differ(self, get):
        get.return_value.json.return_value = {"code": "Ok", "routes": [{
            "geometry": "_p~iF~ps|U_ulLnnqC_mqNvxq`@",
            "legs": [{"annotation": {"duration": [98]}}],
            "distance": 16093.44, "duration": 100,
        }]}
        route = providers._osrm([], True)[0]
        self.assertEqual(len(route["coords"]), 3)
        self.assertEqual(len(route["cum_s"]), 3)
        self.assertEqual(route["cum_s"][-1], 100)

    @patch("routing.providers.requests.post")
    def test_invalid_routing_response(self, post):
        post.return_value.json.return_value = {"trip": {}}
        with self.assertRaises(providers.ProviderError):
            providers._valhalla([], 0, 2)

    @patch("routing.providers._valhalla")
    def test_split_route_uses_first_legs_snapped_endpoint(self, route):
        start, via, end = [{"lat": 0, "lon": lon} for lon in (0, 8, 14)]
        route.side_effect = [
            [providers._route([(0, 0), (0, 8.1)], [0, 100], 520, 100, "valhalla-truck")],
            [providers._route([(0, 8.1), (0, 14)], [0, 120], 440, 120, "valhalla-truck")],
        ]
        result = providers._detour([start, end], via, 0, True)
        self.assertEqual(route.call_args.args[0][0]["lon"], 8.1)
        self.assertEqual(result["cum_mi"], [0, 520, 960])
        self.assertEqual(result["cum_s"], [0, 100, 220])

    @patch("routing.providers._detour")
    @patch("routing.providers._valhalla")
    def test_duplicate_routes_replaced_with_two_distinct_detours(self, direct, detour):
        start, end = [{"lat": 0, "lon": lon} for lon in (0, 1)]

        def option(lat):
            coords = [(0, 0), (lat, 0.5), (0, 1)]
            return providers._route(coords, [0, 100, 200], 70, 200, "valhalla-truck")

        direct.return_value = [option(0)] * 3
        detour.side_effect = lambda ends, via, *_: option(via["lat"])
        choices = providers.routes(start, end, 0)
        self.assertEqual(len(choices), 3)
        self.assertEqual(len({r["coords"][1] for r in choices}), 3)
        self.assertEqual(detour.call_count, 3)


class ApiTests(SimpleTestCase):
    def setUp(self):
        self.trip = {"origin": "40,-70", "destination": "42,-80", "load_lb": 40_000,
                     "departure": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}

    def post(self, data):
        return self.client.post("/api/plan", data, content_type="application/json")

    @patch("routing.planner.plan")
    def test_bad_inputs_rejected_before_routing(self, plan):
        for body in ([], {**self.trip, "origin": None}, {**self.trip, "interval_mi": 10.5},
                     {**self.trip, "load_lb": True}, {**self.trip, "load_lb": -1}):
            with self.subTest(body=body):
                self.assertEqual(self.post(body).status_code, 400)
        plan.assert_not_called()

    def test_invalid_coordinates_or_identical_places(self):
        for destination in ("91,0", "40.0,-70.0"):
            self.assertEqual(self.post({**self.trip, "destination": destination}).status_code, 400)

    @patch("routing.providers.routes", side_effect=providers.ProviderError("Unavailable"))
    def test_unavailable_provider(self, routes):
        response = self.post(self.trip)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json(), {"error": "Unavailable"})

    @patch("routing.weather.hourly", side_effect=fake_weather())
    @patch("routing.providers._valhalla")
    def test_successful_plan_selects_only_the_fastest_calm_route(self, direct, hourly):
        direct.return_value = [
            providers._route([(40, -70), (lat, -75), (42, -80)], [0, 18000, total], 550, total, "valhalla-truck")
            for lat, total in ((40, 39000), (41, 36500), (42, 41000))
        ]
        response = self.post(self.trip)
        self.assertEqual(response.status_code, 200)
        plan = response.json()
        self.assertEqual(len(plan["routes"]), 3)
        self.assertEqual(sum(r["recommended"] for r in plan["routes"]), 1)
        self.assertEqual(plan["routes"][plan["recommendation"]["route_id"]]["duration_s"], 36500)
        self.assertEqual(len(plan["heatmap"]["hours"]), 49)
        for route in plan["routes"]:
            self.assertEqual(route["checkpoints"][-1]["eta"], route["arrival"])
            self.assertEqual(route["summary"]["miles_by_level"]["Low"], 550)


class GeocodeFallbackTests(SimpleTestCase):
    def setUp(self):
        providers.cache.clear()

    @patch("routing.providers._lookup")
    def test_photon_answers_when_nominatim_refuses(self, lookup):
        photon = {"features": [{"properties": {"name": "Chicago", "state": "Illinois", "country": "United States"},
                                "geometry": {"coordinates": [-87.62, 41.88]}}]}
        lookup.side_effect = [providers.ProviderError("403"), photon]
        hit = providers.geocode("Chicago, IL")
        self.assertEqual(hit, {"lat": 41.88, "lon": -87.62, "label": "Chicago, Illinois, United States"})
        self.assertIn("photon", lookup.call_args.args[0])

    @patch("routing.providers._lookup")
    def test_no_match_from_photon_is_a_user_error(self, lookup):
        lookup.side_effect = [providers.ProviderError("403"), {"features": []}]
        with self.assertRaises(providers.InvalidTrip):
            providers.geocode("Nowhereville")

    @patch("routing.providers._lookup")
    def test_both_geocoders_down_is_a_provider_error(self, lookup):
        lookup.side_effect = providers.ProviderError("down")
        with self.assertRaises(providers.ProviderError):
            providers.geocode("Denver, CO")
