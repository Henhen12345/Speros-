"""Offline smoke tests — no network.

Run any of:  python -m unittest tests.test_smoke   |   python -m pytest   |
             python tests/test_smoke.py
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run-from-anywhere
os.environ.setdefault("SPEROS_DATA_DIR", tempfile.mkdtemp(prefix="speros-test-"))

from app import db  # noqa: E402
from app.ingest import forum  # noqa: E402
from app.scoring import conditions, paddy, species  # noqa: E402


class TestConditions(unittest.TestCase):
    def test_swell_small_long_period_scores_high(self):
        self.assertGreater(conditions.score_swell(0.5, 16), 85)

    def test_swell_big_short_period_scores_low(self):
        self.assertLess(conditions.score_swell(2.5, 7), 30)

    def test_wind_onshore_penalty(self):
        calm = conditions.score_wind(3.0, 90, "W")     # offshore
        onshore = conditions.score_wind(3.0, 270, "W")  # straight in
        self.assertGreater(calm, onshore)

    def test_tide_moving_beats_slack(self):
        # low at 7am, high at 1pm -> strong movement mid-window (8am)
        moving = conditions.score_tide([
            {"time": "2026-08-25 05:00", "height_ft": 0.5, "type": "L"},
            {"time": "2026-08-25 11:00", "height_ft": 5.5, "type": "H"},
        ])
        # high right at window midpoint -> slack
        slack = conditions.score_tide([
            {"time": "2026-08-25 08:00", "height_ft": 5.0, "type": "H"},
            {"time": "2026-08-25 14:00", "height_ft": 0.5, "type": "L"},
        ])
        self.assertGreater(moving, slack)

    def test_blend_renormalizes_missing(self):
        full = conditions.blend({"swell": 80, "wind": 80, "tide": 80,
                                 "water_temp": 80, "runoff": 80})
        partial = conditions.blend({"swell": 80, "wind": None, "tide": 80,
                                    "water_temp": None, "runoff": None})
        self.assertEqual(full, 80.0)
        self.assertEqual(partial, 80.0)

    def test_runoff_scales_with_risk(self):
        clean = conditions.score_runoff(10, 0.0)
        dirty = conditions.score_runoff(10, 0.8)
        self.assertGreater(clean, dirty)


class TestSpecies(unittest.TestCase):
    def test_yellowtail_summer_kelp_warm(self):
        out = species.score_species(8, 20.0, ["kelp_bed"], paddy_score=0.0)
        self.assertGreater(out["yellowtail"]["score"], 50)
        # white seabass out of peak in August, cooler-water fish
        self.assertGreater(out["yellowtail"]["score"],
                           out["white_seabass"]["score"])

    def test_paddy_boost_only_for_pelagics(self):
        base = species.score_species(8, 20.0, ["kelp_bed"], paddy_score=0.0)
        boosted = species.score_species(8, 20.0, ["kelp_bed"], paddy_score=0.9)
        self.assertGreater(boosted["yellowtail"]["score"],
                           base["yellowtail"]["score"])
        self.assertEqual(boosted["sheephead"]["score"],
                         base["sheephead"]["score"])

    def test_dorado_needs_open_water(self):
        out = species.score_species(8, 24.0, ["reef"], paddy_score=0.0)
        self.assertEqual(out["dorado"]["score"], 0.0)


class TestPaddy(unittest.TestCase):
    def test_report_decay(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        fresh = paddy.report_weight(now.isoformat(), now)
        old = paddy.report_weight((now - timedelta(days=5)).isoformat(), now)
        self.assertAlmostEqual(fresh, 1.0, places=2)
        self.assertLess(old, 0.11)  # 5 days ago barely counts

    def test_grid_blend_renormalizes(self):
        grid = paddy.build_paddy_grid(
            sst_breaks={(33.0, -118.0): 0.8},
            convergence={}, reports=[])
        cell = grid.get((33.0, -118.0))
        self.assertIsNotNone(cell)
        self.assertAlmostEqual(cell["score"], 0.8, places=2)


class TestForum(unittest.TestCase):
    def test_extract_signals(self):
        sig = forum.extract_signals(
            "Found a big paddy off the 14 mile bank, yellowtail everywhere!")
        self.assertIn("yellowtail", sig["species"])
        self.assertIn("14 mile bank", sig["places"])
        self.assertTrue(sig["mentions_paddy"])
        self.assertAlmostEqual(sig["lat"], 33.47, places=2)

    def test_scraper_disabled_by_default(self):
        conn = db.connect()
        self.assertEqual(forum.scrape_forum(conn), 0)
        conn.close()


class TestDb(unittest.TestCase):
    def test_seed_and_report_roundtrip(self):
        conn = db.connect()
        db.seed_spots(conn)
        n = conn.execute("SELECT COUNT(*) c FROM spots").fetchone()["c"]
        self.assertGreaterEqual(n, 10)
        rid = forum.add_report(conn, "wsb at catalina this morning")
        row = conn.execute("SELECT * FROM forum_reports WHERE id=?",
                           (rid,)).fetchone()
        self.assertIn("white_seabass", json.loads(row["species"]))
        conn.close()



class TestAstro(unittest.TestCase):
    def test_socal_sunrise_is_plausible(self):
        from datetime import date
        from app import astro
        # Late August in San Diego: sunrise ~06:20 PT, ~13 h of daylight
        s = astro.sun_times(32.85, -117.28, date(2026, 8, 25), tz_offset_h=-7)
        h, m = (int(x) for x in s["sunrise"].split(":"))
        self.assertTrue(5 <= h <= 7, s["sunrise"])
        self.assertTrue(12.0 <= s["daylight_h"] <= 14.0, s["daylight_h"])
        self.assertLess(s["first_light"], s["sunrise"])  # civil light comes first

    def test_winter_days_are_shorter_than_summer(self):
        from datetime import date
        from app import astro
        jun = astro.sun_times(33.5, -118.2, date(2026, 6, 21))["daylight_h"]
        dec = astro.sun_times(33.5, -118.2, date(2026, 12, 21))["daylight_h"]
        self.assertGreater(jun, dec + 3)

    def test_moon_cycle_and_spring_tides(self):
        from datetime import datetime, timedelta, timezone
        from app import astro
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        phases = [astro.moon_phase(start + timedelta(days=d))["phase"]
                  for d in range(0, 30)]
        self.assertTrue(max(phases) > 0.9 and min(phases) < 0.1)
        # a full moon is ~100% lit and sits in the spring-tide window
        full = max((astro.moon_phase(start + timedelta(days=d))
                    for d in range(0, 30)), key=lambda m: m["illumination"])
        self.assertGreater(full["illumination"], 95)
        self.assertEqual(full["tide_regime"], "spring")


class TestPredictEndpoint(unittest.TestCase):
    """The tap-anywhere scouting path, exercised through the real app."""

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from app import api, config, pipeline
        config.DEMO_MODE = True
        pipeline.run()
        config.DEMO_MODE = False
        cls.client = TestClient(api.app)

    def test_offshore_point_reads_as_open_water(self):
        r = self.client.get("/api/predict", params={"lat": 33.47, "lon": -118.05})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertIn("open_water", d["structures_assumed"])
        self.assertGreaterEqual(d["paddy_probability"], 0.0)
        top = d["species"][0]
        self.assertIn(top["species"], ("yellowtail", "bonito", "dorado"))

    def test_point_on_a_kelp_spot_borrows_its_structure(self):
        r = self.client.get("/api/predict", params={"lat": 32.691, "lon": -117.265})
        d = r.json()
        self.assertIn("kelp_bed", d["structures_assumed"])
        self.assertEqual(d["nearest_spot"]["id"], "point-loma-kelp")
        names = [s["species"] for s in d["species"][:3]]
        self.assertIn("calico_bass", names)

    def test_out_of_bounds_is_rejected(self):
        r = self.client.get("/api/predict", params={"lat": 10, "lon": -118})
        self.assertEqual(r.status_code, 400)

    def test_context_endpoint(self):
        d = self.client.get("/api/context").json()
        self.assertIn("moon", d)
        self.assertIn("sunrise", d["sun"])

if __name__ == "__main__":
    unittest.main()
