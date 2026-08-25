"""Daily batch job: ingest → score → store. Run each morning (~5am PT).

Usage: python -m app.pipeline
Every stage degrades gracefully — a dead feed logs a warning and the rest
of the run continues with renormalized weights.
"""
import json
import logging
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import config, db, demo, geo
from .ingest import buoys, currents, forum, kelp, marine_weather, sst, tides
from .scoring import conditions, drift, paddy, species

log = logging.getLogger("pipeline")
PT = ZoneInfo("America/Los_Angeles")


def circular_mean(degrees: list):
    """Mean of compass bearings — a plain average of 350 and 10 is not 0."""
    import math
    if not degrees:
        return None
    x = sum(math.cos(math.radians(d)) for d in degrees)
    y = sum(math.sin(math.radians(d)) for d in degrees)
    return round(math.degrees(math.atan2(y, x)) % 360, 1)


def run(conn=None) -> dict:
    own_conn = conn is None
    conn = conn or db.connect()
    db.seed_spots(conn)

    now_pt = datetime.now(PT)
    date_str = now_pt.strftime("%Y-%m-%d")
    date_compact = now_pt.strftime("%Y%m%d")
    month = now_pt.month
    stats = {"date": date_str, "spots": 0, "grid_cells": 0, "reports": 0,
             "feeds": {}}

    if config.DEMO_MODE:
        log.warning("DEMO MODE — using synthetic data, not live feeds")
        stats["demo"] = True

    # --- Shared ingests (one call per station, reused across spots) ---
    tide_fetch = demo.demo_tides if config.DEMO_MODE else tides.fetch_tides
    tide_data = {}
    for key, station_id in config.TIDE_STATIONS.items():
        tide_data[key] = tide_fetch(station_id, date_compact)
    stats["feeds"]["tides"] = sum(1 for v in tide_data.values() if v)

    buoy_fetch = demo.demo_buoy if config.DEMO_MODE else buoys.fetch_buoy
    buoy_data = {}
    for station in config.BUOYS:
        buoy_data[station] = buoy_fetch(station)
    stats["feeds"]["buoys"] = sum(1 for v in buoy_data.values() if v)

    # --- Regional grids ---
    sst_raw = demo.demo_sst_grid() if config.DEMO_MODE else sst.fetch_sst_grid()
    sst_breaks, sst_cells = {}, {}
    if sst_raw:
        # Break strength is computed on the full field so gradients at the
        # coast are still correct, then land is dropped before storage —
        # a temperature break painted across Catalina helps nobody.
        sst_breaks = geo.mask_water_cells(
            sst.compute_break_strength(sst_raw["cells"]))
        sst_cells = geo.mask_water_cells(sst_raw["cells"])
    stats["feeds"]["sst_cells"] = len(sst_cells)

    cur_raw = (demo.demo_current_grid() if config.DEMO_MODE
               else currents.fetch_current_grid())
    convergence, cur_cells = {}, {}
    if cur_raw:
        convergence = geo.mask_water_cells(
            currents.compute_convergence(cur_raw["cells"]))
        cur_cells = geo.mask_water_cells(cur_raw["cells"])
    stats["feeds"]["current_cells"] = len(cur_cells)

    # --- Community reports (scrape only if explicitly enabled) ---
    if config.DEMO_MODE:
        stats["reports"] = demo.seed_demo_reports(conn)
    else:
        stats["reports"] = forum.scrape_forum(conn)
    report_rows = [dict(r) for r in conn.execute(
        "SELECT posted_at, lat, lon, mentions_paddy FROM forum_reports")]

    # --- Satellite kelp detections, then drift them to now ---
    detections = (demo.demo_kelp_detections() if config.DEMO_MODE
                  else kelp.fetch_kelp_detections(
                      days_back=config.KELP_LOOKBACK_DAYS,
                      max_cloud=config.KELP_MAX_CLOUD,
                      max_scenes=config.KELP_MAX_SCENES))
    now_utc = datetime.now(timezone.utc)
    src = "demo" if config.DEMO_MODE else "sentinel2"
    for det in (detections or []):
        conn.execute(
            """INSERT OR IGNORE INTO kelp_detections
               (scene_id, observed_at, fetched_at, lat, lon, area_m2,
                ndvi, cloud_cover, source)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (det.get("scene_id"), det.get("observed_at"), now_utc.isoformat(),
             det["lat"], det["lon"], det.get("area_m2"), det.get("ndvi"),
             det.get("cloud_cover"), src),
        )
    conn.commit()
    stats["kelp_detections"] = len(detections or [])

    # The wind that pushes a paddy: the Bight-wide average of the buoys we
    # actually got, since a paddy is nowhere near any one spot.
    winds = [b for b in buoy_data.values() if b and b.get("wind_speed_ms")]
    mean_wind = {
        "speed_ms": (sum(b["wind_speed_ms"] for b in winds) / len(winds)
                     if winds else None),
        "dir_deg": (circular_mean([b["wind_dir_deg"] for b in winds
                                   if b.get("wind_dir_deg") is not None])
                    if winds else None),
    }
    ref_tides = tide_data.get("los_angeles") or next(
        (t for t in tide_data.values() if t), None)

    drifted = []
    conn.execute("DELETE FROM paddy_drift WHERE date=?", (date_str,))
    rows = conn.execute(
        """SELECT id, lat, lon, observed_at, area_m2 FROM kelp_detections
           ORDER BY observed_at DESC""").fetchall()
    for row in rows:
        d = drift.drift_detection(
            {"lat": row["lat"], "lon": row["lon"],
             "observed_at": row["observed_at"]},
            now_utc, cur_cells, mean_wind, ref_tides,
            forecast_hours=config.DRIFT_FORECAST_H)
        if not d or d["age_hours"] > config.KELP_MAX_AGE_H:
            continue
        n = d["now"]
        if geo.is_land(n["lat"], n["lon"]):
            continue                      # drifted ashore — it is not a paddy now
        conn.execute(
            """INSERT OR REPLACE INTO paddy_drift VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (row["id"], date_str, now_utc.isoformat(), d["age_hours"],
             n["lat"], n["lon"], n["distance_km"], n["bearing_deg"],
             n["uncertainty_km"], json.dumps(n["track"]),
             json.dumps(d.get("forecast"))),
        )
        drifted.append({"lat": n["lat"], "lon": n["lon"],
                        "age_hours": d["age_hours"],
                        "uncertainty_km": n["uncertainty_km"],
                        "area_m2": row["area_m2"]})
    conn.commit()
    stats["paddies_drifted"] = len(drifted)

    # --- Paddy probability grid ---
    paddy_grid = geo.mask_water_cells(
        paddy.build_paddy_grid(sst_breaks, convergence, report_rows, drifted))
    stats["grid_cells"] = len(paddy_grid)

    # --- Persist grids ---
    conn.execute("DELETE FROM sst_grid WHERE date=?", (date_str,))
    conn.executemany(
        "INSERT OR REPLACE INTO sst_grid VALUES (?,?,?,?,?)",
        [(date_str, lat, lon, sst_cells.get((lat, lon)),
          sst_breaks.get((lat, lon), 0.0))
         for (lat, lon) in sst_cells],
    )
    conn.execute("DELETE FROM current_grid WHERE date=?", (date_str,))
    conn.executemany(
        "INSERT OR REPLACE INTO current_grid VALUES (?,?,?,?,?,?)",
        [(date_str, lat, lon, uv[0], uv[1], convergence.get((lat, lon), 0.0))
         for (lat, lon), uv in cur_cells.items()],
    )
    conn.execute("DELETE FROM paddy_grid WHERE date=?", (date_str,))
    conn.executemany(
        "INSERT OR REPLACE INTO paddy_grid VALUES (?,?,?,?,?)",
        [(date_str, lat, lon, cell["score"], json.dumps(cell["components"]))
         for (lat, lon), cell in paddy_grid.items()],
    )

    # --- Per-spot scoring ---
    for spot in conn.execute("SELECT * FROM spots"):
        spot = dict(spot)
        structures = json.loads(spot["structure"] or "[]")

        buoy = buoy_data.get(spot["buoy"]) or {}
        if config.DEMO_MODE:
            om = demo.demo_wind_and_rain(spot["lat"], spot["lon"])
        else:
            om = marine_weather.fetch_wind_and_rain(spot["lat"], spot["lon"]) or {}
        marine = {}
        if buoy.get("wave_height_m") is None and not config.DEMO_MODE:
            marine = marine_weather.fetch_marine(spot["lat"], spot["lon"]) or {}

        wave_h = buoy.get("wave_height_m") or marine.get("wave_height_m")
        period = buoy.get("dominant_period_s") or marine.get("dominant_period_s")
        wave_dir = buoy.get("wave_dir_deg") or marine.get("wave_dir_deg")
        wind_ms = buoy.get("wind_speed_ms") or om.get("wind_speed_ms")
        wind_dir = buoy.get("wind_dir_deg") or om.get("wind_dir_deg")
        temp_c = buoy.get("water_temp_c") or marine.get("water_temp_c")
        # satellite SST as last-resort temp
        if temp_c is None and sst_cells:
            temp_c = paddy._nearest(sst_cells, spot["lat"], spot["lon"],
                                    max_deg=0.2)

        spot_tides = tide_data.get(spot["tide_station"])

        comps = {
            "swell": conditions.score_swell(wave_h, period),
            "wind": conditions.score_wind(wind_ms, wind_dir,
                                          spot["swell_exposure"]),
            "tide": conditions.score_tide(spot_tides),
            "water_temp": conditions.score_water_temp(temp_c),
            "runoff": conditions.score_runoff(om.get("rain_72h_mm"),
                                              spot["runoff_risk"] or 0.0),
        }
        raw = {
            "wave_height_m": wave_h, "dominant_period_s": period,
            "wave_dir_deg": wave_dir, "wind_speed_ms": wind_ms, "wind_dir_deg": wind_dir,
            "water_temp_c": temp_c, "rain_72h_mm": om.get("rain_72h_mm"),
            "tides": spot_tides, "buoy": spot["buoy"],
        }
        score = conditions.blend(comps)
        summary = conditions.summarize(comps, raw)
        conn.execute(
            """INSERT OR REPLACE INTO daily_conditions
               VALUES (?,?,?,?,?,?,?)""",
            (spot["id"], date_str, score, summary, json.dumps(comps),
             json.dumps(raw), datetime.now(timezone.utc).isoformat()),
        )

        # species likelihood
        p_score = paddy.paddy_score_at(paddy_grid, spot["lat"], spot["lon"])
        sp = species.score_species(month, temp_c, structures, p_score)
        for key, val in sp.items():
            conn.execute(
                "INSERT OR REPLACE INTO species_scores VALUES (?,?,?,?,?)",
                (spot["id"], date_str, key, val["score"],
                 json.dumps({"label": val["label"],
                             "reasons": val["reasons"]})),
            )
        stats["spots"] += 1

    conn.commit()
    db.purge_history(conn)
    if own_conn:
        conn.close()
    log.info("pipeline done: %s", stats)
    return stats


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    result = run()
    print(json.dumps(result, indent=2))
    sys.exit(0)
