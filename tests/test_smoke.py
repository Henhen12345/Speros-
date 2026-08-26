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

    def test_land_tap_is_rejected(self):
        r = self.client.get("/api/predict", params={"lat": 33.39, "lon": -118.42})
        self.assertEqual(r.status_code, 400)
        self.assertIn("land", r.json()["detail"])

    def test_paddies_carry_a_drift_solution(self):
        d = self.client.get("/api/paddies").json()
        self.assertTrue(d["paddies"], "demo run should produce paddies")
        p = d["paddies"][0]
        for key in ("observed", "now", "track", "age_hours"):
            self.assertIn(key, p)
        self.assertGreaterEqual(p["now"]["uncertainty_km"], 0)
        self.assertGreaterEqual(len(p["track"]), 2)

    def test_grid_endpoints_contain_no_land_cells(self):
        from app import geo
        for path, idx in (("/api/paddy-heatmap", None), ("/api/sst-heatmap", None)):
            cells = self.client.get(path).json()["cells"]
            self.assertTrue(cells, path)
            on_land = [c for c in cells if geo.is_land(c[0], c[1])]
            self.assertEqual(on_land, [], f"{path} has {len(on_land)} land cells")

    def test_coastline_endpoint(self):
        d = self.client.get("/api/coastline").json()
        self.assertGreaterEqual(len(d["rings"]), 5)
        self.assertGreaterEqual(len(d["rings"][0]), 4)


class TestLandMask(unittest.TestCase):
    """Overlays and spots must never land on dry ground."""

    def test_known_land_and_water_points(self):
        from app import geo
        land = [(33.39, -118.42, "Catalina interior"),
                (33.44, -118.50, "Catalina isthmus"),
                (32.90, -118.50, "San Clemente Island"),
                (34.05, -118.24, "downtown LA"),
                (34.01, -119.75, "Santa Cruz Island"),
                (33.475, -119.037, "Santa Barbara Island")]
        water = [(33.55, -118.20, "Catalina channel"),
                 (33.47, -118.03, "14 Mile Bank"),
                 (32.691, -117.265, "Point Loma kelp"),
                 (32.80, -118.60, "open ocean")]
        for lat, lon, name in land:
            self.assertTrue(geo.is_land(lat, lon), f"{name} should be land")
        for lat, lon, name in water:
            self.assertTrue(geo.is_water(lat, lon), f"{name} should be water")

    def test_no_seeded_spot_sits_on_land(self):
        from app import config, geo
        spots = json.loads(config.SPOTS_FILE.read_text())
        on_land = [s["id"] for s in spots if geo.is_land(s["lat"], s["lon"])]
        self.assertEqual(on_land, [], f"spots on land: {on_land}")

    def test_seeded_spots_are_actually_offshore(self):
        from app import config, geo
        spots = json.loads(config.SPOTS_FILE.read_text())
        beached = [(s["id"], geo.distance_to_land_km(s["lat"], s["lon"]))
                   for s in spots
                   if geo.distance_to_land_km(s["lat"], s["lon"]) < 0.2]
        self.assertEqual(beached, [], f"spots on the beach: {beached}")

    def test_mask_water_cells_drops_land(self):
        from app import geo
        cells = {(33.39, -118.42): 1.0, (33.55, -118.20): 2.0}
        kept = geo.mask_water_cells(cells)
        self.assertEqual(list(kept), [(33.55, -118.20)])


class TestDrift(unittest.TestCase):
    """The paddy drift physics, checked against hand-computable cases."""

    def setUp(self):
        from datetime import datetime, timezone
        self.t0 = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)
        self.no_wind = {"speed_ms": None, "dir_deg": None}

    def test_pure_current_moves_the_expected_distance(self):
        from datetime import timedelta
        from app.scoring import drift
        # 0.5 m/s east for 6 h = 10.8 km
        grid = {(33.5, round(-118.5 + i*0.1, 3)): (0.5, 0.0) for i in range(8)}
        r = drift.advect(33.5, -118.5, self.t0, self.t0 + timedelta(hours=6),
                         grid, self.no_wind, [])
        self.assertAlmostEqual(r["distance_km"], 10.8, delta=0.3)
        self.assertAlmostEqual(r["bearing_deg"], 90, delta=3)

    def test_wind_leeway_pushes_downwind_and_right(self):
        from datetime import timedelta
        from app.scoring import drift
        # wind FROM the west -> paddy goes east, deflected right of downwind
        r = drift.advect(33.5, -118.5, self.t0, self.t0 + timedelta(hours=6),
                         {}, {"speed_ms": 10.0, "dir_deg": 270.0}, [])
        self.assertGreater(r["distance_km"], 3.0)
        self.assertAlmostEqual(r["bearing_deg"], 100, delta=6)

    def test_tide_alone_cancels_over_a_full_cycle(self):
        from datetime import datetime, timezone
        from app.scoring import drift
        tides = [{"time": "2026-08-25 00:00", "height_ft": 0.5, "type": "L"},
                 {"time": "2026-08-25 06:00", "height_ft": 5.5, "type": "H"},
                 {"time": "2026-08-25 12:00", "height_ft": 0.5, "type": "L"}]
        r = drift.advect(
            33.5, -118.5,
            datetime(2026, 8, 25, 0, 0, tzinfo=timezone.utc),
            datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc),
            {}, self.no_wind, tides)
        self.assertLess(r["distance_km"], 0.5)

    def test_uncertainty_grows_with_age(self):
        from datetime import timedelta
        from app.scoring import drift
        grid = {(33.5, -118.5): (0.2, 0.1)}
        short = drift.advect(33.5, -118.5, self.t0, self.t0+timedelta(hours=2),
                             grid, {"speed_ms": 6.0, "dir_deg": 270.0}, [])
        long_ = drift.advect(33.5, -118.5, self.t0, self.t0+timedelta(hours=24),
                             grid, {"speed_ms": 6.0, "dir_deg": 270.0}, [])
        self.assertGreater(long_["uncertainty_km"], short["uncertainty_km"] * 3)

    def test_stationary_when_nothing_is_moving(self):
        from datetime import timedelta
        from app.scoring import drift
        r = drift.advect(33.5, -118.5, self.t0, self.t0+timedelta(hours=6),
                         {}, self.no_wind, [])
        self.assertEqual(r["distance_km"], 0.0)


class TestKelpScoring(unittest.TestCase):
    def test_fresh_detection_outweighs_a_stale_one(self):
        from app.scoring import paddy
        fresh = [{"lat": 33.4, "lon": -118.1, "age_hours": 2, "uncertainty_km": 1.0}]
        stale = [{"lat": 33.4, "lon": -118.1, "age_hours": 60, "uncertainty_km": 12.0}]
        self.assertGreater(paddy.kelp_density(fresh, 33.4, -118.1),
                           paddy.kelp_density(stale, 33.4, -118.1))

    def test_detection_past_max_age_is_ignored(self):
        from app import config
        from app.scoring import paddy
        old = [{"lat": 33.4, "lon": -118.1,
                "age_hours": config.KELP_MAX_AGE_H + 5, "uncertainty_km": 2.0}]
        self.assertEqual(paddy.kelp_density(old, 33.4, -118.1), 0.0)

    def test_kelp_term_participates_in_the_blend(self):
        from app.scoring import paddy
        without = paddy.build_paddy_grid({(33.4, -118.1): 0.2}, {}, [], [])
        with_ = paddy.build_paddy_grid(
            {(33.4, -118.1): 0.2}, {}, [],
            [{"lat": 33.4, "lon": -118.1, "age_hours": 1, "uncertainty_km": 1.0}])
        self.assertGreater(with_[(33.4, -118.1)]["score"],
                           without[(33.4, -118.1)]["score"])


class TestStaticBuild(unittest.TestCase):
    """The published build must be able to stand on its own."""

    @classmethod
    def setUpClass(cls):
        import tempfile as _tf
        from app import config, pipeline
        from scripts import build_static
        config.DEMO_MODE = True
        pipeline.run()
        config.DEMO_MODE = False
        cls.out = Path(_tf.mkdtemp(prefix="speros-dist-"))
        build_static.build(cls.out)

    def _json(self, name):
        return json.loads((self.out / "data" / name).read_text())

    def test_shell_files_exist(self):
        for f in ("index.html", "404.html", ".nojekyll"):
            self.assertTrue((self.out / f).exists(), f)
        self.assertTrue((self.out / "vendor" / "leaflet.js").exists())

    def test_static_flag_is_injected_and_paths_are_relative(self):
        html = (self.out / "index.html").read_text()
        self.assertIn("window.SPEROS_STATIC = true", html)
        self.assertIn('src="vendor/leaflet.js"', html)
        self.assertNotIn('src="/static/vendor/leaflet.js"', html)

    def test_every_endpoint_the_client_calls_is_baked(self):
        required = ["spots.json", "paddy-heatmap.json", "sst-heatmap.json",
                    "current-grid.json", "paddies.json", "coastline.json",
                    "context.json", "reports.json", "species-rules.json",
                    "build.json"]
        for name in required:
            self.assertTrue((self.out / "data" / name).exists(), name)
            self._json(name)                      # must parse

    def test_a_detail_file_exists_for_every_spot(self):
        for s in self._json("spots.json")["spots"]:
            d = self._json(f"spot-{s['id']}.json")
            self.assertEqual(d["id"], s["id"])
            self.assertTrue(d["species"])

    def test_exported_rules_match_the_engine(self):
        from app.scoring import species as sp
        exported = self._json("species-rules.json")
        self.assertEqual(set(exported), set(sp.SPECIES_RULES))
        for key, rule in sp.SPECIES_RULES.items():
            e = exported[key]
            self.assertEqual(e["label"], rule["label"])
            self.assertEqual(tuple(e["temp_f"]), rule["temp_f"])
            self.assertEqual(tuple(e["temp_ideal_f"]), rule["temp_ideal_f"])
            self.assertEqual(e["structures"], rule["structures"])
            self.assertEqual(e["pelagic"], rule["pelagic"])
            for m in range(1, 13):
                self.assertEqual(e["season"][str(m)], rule["season"][m])

    def test_baked_grids_have_no_land_cells(self):
        from app import geo
        for name in ("paddy-heatmap.json", "sst-heatmap.json", "current-grid.json"):
            cells = self._json(name)["cells"]
            self.assertTrue(cells, name)
            self.assertFalse([c for c in cells if geo.is_land(c[0], c[1])], name)


if __name__ == "__main__":
    unittest.main()
