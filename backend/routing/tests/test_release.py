from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase


class ReleaseTests(SimpleTestCase):
    def test_example_shows_the_cost_of_avoiding_rough_weather(self):
        plan = self.client.get("/api/example").json()
        routes = plan["routes"]
        self.assertEqual(len(routes), 3)
        self.assertTrue(all(r["engine"] == "example" for r in routes))
        fastest = min(routes, key=lambda r: r["duration_s"])
        winner = next(r for r in routes if r["recommended"])
        self.assertGreater(fastest["summary"]["severe_miles"], 0)
        self.assertLess(fastest["duration_s"], winner["duration_s"])
        self.assertEqual(winner["summary"]["max_level"], "Low")
        self.assertTrue(any(len(set(p["risk"])) > 1 for p in plan["heatmap"]["points"]))

    @skipUnless(settings.FRONTEND_DIST.is_dir(), "Run npm run build for the release check")
    def test_django_serves_production_app_and_map_worker(self):
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        html = b"".join(home.streaming_content).decode()
        assets = settings.FRONTEND_DIST / "assets"
        worker, = assets.glob("maplibre-gl-worker-*.mjs")
        bundle, = assets.glob("index-*.js")
        self.assertIn(bundle.name, html)
        self.assertIn(worker.name, bundle.read_text())
        for file in (bundle, worker):
            response = self.client.get(f"/assets/{file.name}")
            self.assertEqual(response.status_code, 200)
            self.assertIn("javascript", response["Content-Type"])
            response.close()
