"""Synthetic-data providers for demo/offline mode (SPEROS_DEMO=1).

Generates a plausible late-summer SoCal day: light morning wind, small SW
swell, 68-70°F water, a warm offshore eddy with an SST break, a current
convergence line near the 14 Mile Bank, and a couple of paddy reports.
Useful for developing the frontend and for environments without network.
"""
import math
import random
from datetime import datetime, timedelta, timezone

from . import config


def demo_tides(station_id: str, date_yyyymmdd: str) -> list:
    d = f"{date_yyyymmdd[:4]}-{date_yyyymmdd[4:6]}-{date_yyyymmdd[6:]}"
    rnd = random.Random(station_id)
    shift = rnd.randint(-40, 40)

    def t(hhmm):
        h, m = divmod(hhmm + shift, 60)
        return f"{d} {h % 24:02d}:{m:02d}"
    return [
        {"time": t(3 * 60 + 40), "height_ft": 0.4, "type": "L"},
        {"time": t(10 * 60 + 5), "height_ft": 4.9, "type": "H"},
        {"time": t(15 * 60 + 30), "height_ft": 1.8, "type": "L"},
        {"time": t(21 * 60 + 45), "height_ft": 6.1, "type": "H"},
    ]


def demo_buoy(station: str) -> dict:
    rnd = random.Random(station)
    return {
        "station": station,
        "wave_height_m": round(0.5 + rnd.random() * 0.6, 2),
        "dominant_period_s": round(12 + rnd.random() * 5, 1),
        "wave_dir_deg": 210.0,
        "wind_speed_ms": round(1.5 + rnd.random() * 2.5, 2),
        "wind_gust_ms": 5.0,
        "wind_dir_deg": 250.0,
        "water_temp_c": round(19.0 + rnd.random() * 1.8, 2),
        "samples": 12,
    }


def demo_wind_and_rain(lat: float, lon: float) -> dict:
    rnd = random.Random(f"{lat:.2f}{lon:.2f}")
    return {
        "rain_72h_mm": 0.0 if rnd.random() < 0.8 else round(rnd.random() * 6, 1),
        "wind_speed_ms": round(1.0 + rnd.random() * 3.0, 2),
        "wind_dir_deg": 245.0,
    }


def demo_sst_grid() -> dict:
    """Cool coastal water, a warm offshore eddy, and mesoscale texture.

    A single smooth Gaussian produces one clean gradient ring, which paints
    the paddy layer as a solid blob and looks nothing like a real SST scene.
    Satellite SST has filaments and streamers at 10-40 km, so the eddy is
    perturbed by two harmonics plus a deterministic value-noise field.
    """
    def noise(x, y):
        # cheap deterministic value noise, smooth in both axes
        n = math.sin(x * 12.9898 + y * 78.233) * 43758.5453
        return (n - math.floor(n)) - 0.5

    cells = {}
    lat = config.GRID_LAT_MIN
    while lat <= config.GRID_LAT_MAX + 1e-9:
        lon = config.GRID_LON_MIN
        while lon <= config.GRID_LON_MAX + 1e-9:
            base = 18.5 + 0.8 * (config.GRID_LAT_MAX - lat)   # cooler north
            # eddy core, squeezed into a filament by a low-order harmonic
            warp = 0.18 * math.sin((lat - 32.4) * 5.5) + 0.12 * math.cos((lon + 119) * 4.2)
            eddy = 3.2 * math.exp(-(((lat - 33.1 + warp) / 0.32) ** 2 +
                                    ((lon + 118.6 - warp) / 0.46) ** 2))
            # upwelling streamers off the points
            streamer = -0.6 * math.exp(-(((lat - 34.0) / 0.5) ** 2 +
                                         ((lon + 120.0) / 0.6) ** 2))
            texture = (0.55 * noise(round(lat * 8, 4), round(lon * 8, 4))
                       + 0.25 * noise(round(lat * 21, 4), round(lon * 21, 4)))
            cells[(round(lat, 3), round(lon, 3))] = round(
                base + eddy + streamer + texture, 2)
            lon += config.GRID_STEP
        lat += config.GRID_STEP
    now = datetime.now(timezone.utc)
    return {"cells": cells, "time": now.strftime("%Y-%m-%dT09:00:00Z")}


def demo_current_grid() -> dict:
    """Southbound coastal flow meeting a northbound eddy return flow —
    convergence line roughly along lon -118.2 offshore."""
    cells = {}
    lat = config.GRID_LAT_MIN
    while lat <= config.GRID_LAT_MAX + 1e-9:
        lon = config.GRID_LON_MIN
        while lon <= config.GRID_LON_MAX + 1e-9:
            # coastal flow meeting an eddy return flow, meandering north-south
            axis = -118.2 + 0.22 * math.sin((lat - 32.4) * 2.1)
            u = 0.15 * math.tanh((axis - lon) / 0.28)
            v = -0.08 + 0.06 * math.sin((lat - 32.4) * 3) \
                + 0.04 * math.cos((lon + 118.5) * 5)
            cells[(round(lat, 3), round(lon, 3))] = (round(u, 3), round(v, 3))
            lon += config.GRID_STEP
        lat += config.GRID_STEP
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return {"cells": cells, "time": now.strftime("%Y-%m-%dT%H:00:00Z")}


def demo_kelp_detections() -> list:
    """Synthetic Sentinel-2 detections along the convergence line.

    Placed where the demo eddy meets the return flow, at three different
    overpass ages so the drift model has something to actually carry.
    """
    now = datetime.now(timezone.utc)
    seeds = [
        (33.462, -118.118, 4200, 5.5),    # fresh, near the 14 Mile Bank
        (33.388, -118.052, 1800, 9.0),
        (33.205, -118.402, 6400, 22.0),   # yesterday's pass, big mat
        (32.944, -118.183, 2600, 30.0),
        (33.612, -118.492, 3100, 46.0),   # getting stale
    ]
    out = []
    for i, (lat, lon, area, age_h) in enumerate(seeds):
        out.append({
            "lat": lat, "lon": lon, "area_m2": area,
            "ndvi": round(0.18 + 0.04 * (i % 3), 3),
            "observed_at": (now - timedelta(hours=age_h)).isoformat(),
            "scene_id": f"DEMO_S2_{i:02d}",
            "cloud_cover": 3 + i,
        })
    return out


DEMO_REPORTS = [
    ("Kelp paddy loaded with yellowtail off the 14 mile bank this morning",
     6),
    ("Slow day at catalina, few calico in the kelp, water 69",
     20),
    ("Paddy hopping between the 209 and the horseshoe — dorado on two of them",
     30),
]


def seed_demo_reports(conn):
    from .ingest import forum
    existing = conn.execute(
        "SELECT COUNT(*) c FROM forum_reports WHERE source='demo'"
    ).fetchone()["c"]
    if existing:
        return 0
    now = datetime.now(timezone.utc)
    for text, hours_ago in DEMO_REPORTS:
        forum.add_report(conn, text, source="demo",
                         posted_at=(now - timedelta(hours=hours_ago)).isoformat())
    return len(DEMO_REPORTS)
