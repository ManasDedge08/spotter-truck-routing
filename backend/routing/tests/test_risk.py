from django.test import SimpleTestCase

from routing import risk
from routing.risk import HIGH, LOW, MODERATE, NO_TRAVEL, SEVERE


class ThresholdTests(SimpleTestCase):
    def test_wind_bands_match_the_brief(self):
        cases = [(0, LOW), (24.9, LOW), (25, MODERATE), (34.9, MODERATE), (35, HIGH),
                 (44.9, HIGH), (45, SEVERE), (54.9, SEVERE), (55, NO_TRAVEL), (80, NO_TRAVEL)]
        for mph, level in cases:
            with self.subTest(mph=mph):
                self.assertEqual(risk.wind_level(mph), level)

    def test_rain_bands_match_the_brief(self):
        cases = [(0, LOW), (0.099, LOW), (0.10, MODERATE), (0.249, MODERATE), (0.25, HIGH),
                 (0.499, HIGH), (0.50, SEVERE), (1.00, SEVERE), (1.01, NO_TRAVEL)]
        for rate, level in cases:
            with self.subTest(rate=rate):
                self.assertEqual(risk.rain_level(rate), level)

    def test_snow_bands_match_the_brief(self):
        cases = [(0, LOW), (0.49, LOW), (0.5, MODERATE), (0.99, MODERATE), (1.0, HIGH),
                 (1.99, HIGH), (2.0, SEVERE), (3.0, SEVERE), (3.01, NO_TRAVEL)]
        for rate, level in cases:
            with self.subTest(rate=rate):
                self.assertEqual(risk.snow_level(rate), level)


class LoadRuleTests(SimpleTestCase):
    def test_55_mph_is_no_travel_for_any_load(self):
        self.assertEqual(risk.loaded_wind_level(55, 0), NO_TRAVEL)

    def test_45_to_54_mph_over_30k_lb_is_no_travel(self):
        self.assertEqual(risk.loaded_wind_level(50, 30_001), NO_TRAVEL)
        self.assertEqual(risk.loaded_wind_level(50, 30_000), SEVERE)  # rule is strictly over 30,000

    def test_35_to_44_mph_over_40k_lb_is_severe(self):
        self.assertEqual(risk.loaded_wind_level(40, 40_001), SEVERE)
        self.assertEqual(risk.loaded_wind_level(40, 40_000), HIGH)

    def test_light_wind_is_not_raised_by_load(self):
        self.assertEqual(risk.loaded_wind_level(30, 80_000), MODERATE)

    def test_overall_level_is_the_worst_condition(self):
        a = risk.assess(wind_mph=10, rain_in_hr=0.3, snow_in_hr=1.2, load_lb=20_000)
        self.assertEqual((a.wind, a.rain, a.snow, a.level), (LOW, HIGH, HIGH, HIGH))

    def test_reason_mentions_the_load_when_it_raised_the_level(self):
        a = risk.assess(40, 0, 0, 42_000)
        self.assertEqual(a.level, SEVERE)
        self.assertIn("42,000 lb", a.reasons[0])


def cp(mile, level):
    return {"mile": mile, "level": level}


class SummaryTests(SimpleTestCase):
    def test_each_stretch_takes_the_worse_of_its_two_ends(self):
        s = risk.summarize([cp(0, LOW), cp(25, SEVERE), cp(50, LOW), cp(60, LOW)], 3600)
        self.assertEqual(s["severe_miles"], 50)  # 0-25 and 25-50 both touch the Severe checkpoint
        self.assertEqual(s["miles_by_level"]["Low"], 10)
        self.assertAlmostEqual(s["avg_risk"], 3 * 50 / 60, places=3)

    def test_single_checkpoint_route_has_zero_miles(self):
        s = risk.summarize([cp(0, HIGH)], 60)
        self.assertEqual(s["avg_risk"], 0)
        self.assertEqual(s["max_level"], "High")


def route(name, no_travel=0, severe=0, high=0, avg=0.0, hours=10):
    return {"name": name, "summary": {"no_travel_miles": no_travel, "severe_miles": severe,
                                      "high_miles": high, "avg_risk": avg, "duration_s": hours * 3600}}


class RankingTests(SimpleTestCase):
    def rank(self, *routes):
        return [r["name"] for r in sorted(routes, key=lambda r: risk.rank_key(r["summary"]))]

    def test_fewest_severe_miles_beats_a_faster_route(self):
        self.assertEqual(self.rank(route("fast", severe=20, hours=8), route("safe", severe=0, hours=11))[0], "safe")

    def test_high_miles_break_a_severe_tie(self):
        self.assertEqual(self.rank(route("a", high=40), route("b", high=10))[0], "b")

    def test_average_risk_breaks_a_high_tie(self):
        self.assertEqual(self.rank(route("a", avg=0.8), route("b", avg=0.4))[0], "b")

    def test_time_decides_when_weather_is_equal(self):
        self.assertEqual(self.rank(route("slow", hours=12), route("quick", hours=9))[0], "quick")

    def test_no_travel_outranks_severe(self):
        self.assertEqual(self.rank(route("blocked", no_travel=5), route("stormy", severe=200))[0], "stormy")

    def test_explanation_names_the_deciding_factor(self):
        best, other = route("Route B", severe=0), route("Route A", severe=30)
        self.assertIn("Severe", risk.explain(best, [other]))
        self.assertIn("faster", risk.explain(route("Route A", hours=9), [route("Route B", hours=10)]))

    def test_explanation_names_a_faster_route_that_lost_on_weather(self):
        fast = route("Route A", hours=8)
        fast["summary"]["miles_by_level"] = {"Low": 400, "Moderate": 50, "High": 0, "Severe": 0, "No Travel": 0}
        fast["summary"]["avg_risk"] = 0.1
        decision = risk.explain(route("Route B", hours=10), [fast, route("Route C", hours=11)])
        self.assertIn("Route B and Route C have equal weather risk, and Route B is 1 h 00 min faster.", decision)
        self.assertIn("Route A is 2 h 00 min faster but crosses 50 mi of Moderate.", decision)

    def test_equal_routes_dont_claim_a_time_saving(self):
        self.assertIn("tie", risk.explain(route("A"), [route("B")]))

    def test_all_routes_blocked_warns_instead_of_recommending_travel(self):
        decision = risk.explain(route("A", no_travel=5), [route("B", no_travel=10)])
        self.assertIn("later departure", decision)


class ScoreTests(SimpleTestCase):
    def test_score_is_continuous_and_floors_at_the_band(self):
        self.assertAlmostEqual(risk.score(12.5, 0, 0, 0), 0.5)
        self.assertEqual(risk.score(40, 0, 0, 42_000), SEVERE)  # load rule raises it
        self.assertEqual(risk.score(80, 0, 0, 0), 4.0)

    def test_score_does_not_round_up_into_a_higher_band(self):
        for wind, rain, snow in [(54.99, 0, 0), (0, 1.0, 0), (0, 0, 3.0)]:
            self.assertEqual(int(risk.score(wind, rain, snow, 0)), SEVERE)
