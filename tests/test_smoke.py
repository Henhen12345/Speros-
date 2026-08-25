"""Offline smoke tests — no network. Run: python -m pytest or python -m tests.test_smoke"""
import json
import os
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
