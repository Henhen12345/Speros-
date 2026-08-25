"""SQLite storage layer with a rolling 14-day history."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS spots (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    region TEXT,
    tide_station TEXT,
    buoy TEXT,
    depth_min_ft INTEGER,
    depth_max_ft INTEGER,
    structure TEXT,          -- JSON list
    swell_exposure TEXT,
    runoff_risk REAL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS daily_conditions (
    spot_id TEXT NOT NULL,
    date TEXT NOT NULL,      -- YYYY-MM-DD (PT)
    score REAL,
    summary TEXT,
    components TEXT,         -- JSON breakdown of sub-scores
    raw TEXT,                -- JSON raw inputs (swell, wind, temp, tides)
    created_at TEXT,
    PRIMARY KEY (spot_id, date)
);

CREATE TABLE IF NOT EXISTS species_scores (
    spot_id TEXT NOT NULL,
    date TEXT NOT NULL,
    species TEXT NOT NULL,
    score REAL,
    reasons TEXT,            -- JSON list of plain-language reasons
    PRIMARY KEY (spot_id, date, species)
);

CREATE TABLE IF NOT EXISTS forum_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT,             -- 'manual' | 'bloodydecks' | ...
    url TEXT,
    posted_at TEXT,          -- ISO timestamp
    fetched_at TEXT,
    text TEXT,
    species TEXT,            -- JSON list extracted
    places TEXT,             -- JSON list extracted
    lat REAL,                -- resolved location, nullable
    lon REAL,
    mentions_paddy INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS kelp_detections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scene_id TEXT,
    observed_at TEXT,        -- satellite overpass time (ISO, UTC)
    fetched_at TEXT,
    lat REAL, lon REAL,      -- where the satellite SAW it
    area_m2 REAL,
    ndvi REAL,
    cloud_cover REAL,
    source TEXT,             -- 'sentinel2' | 'demo'
    UNIQUE (scene_id, lat, lon)
);

CREATE TABLE IF NOT EXISTS paddy_drift (
    detection_id INTEGER PRIMARY KEY,
    date TEXT,
    computed_at TEXT,
    age_hours REAL,
    now_lat REAL, now_lon REAL,
    distance_km REAL,
    bearing_deg REAL,
    uncertainty_km REAL,
    track TEXT,              -- JSON [[lat,lon], ...] observed -> now
    forecast TEXT            -- JSON drift record for the next few hours
);

CREATE TABLE IF NOT EXISTS sst_grid (
    date TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    sst_c REAL,
    break_strength REAL,     -- gradient magnitude score 0-1
    PRIMARY KEY (date, lat, lon)
);

CREATE TABLE IF NOT EXISTS current_grid (
    date TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    u REAL,                  -- eastward m/s
    v REAL,                  -- northward m/s
    convergence REAL,        -- 0-1 score (positive = convergent)
    PRIMARY KEY (date, lat, lon)
);

CREATE TABLE IF NOT EXISTS paddy_grid (
    date TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    score REAL,              -- 0-1 paddy probability score
    components TEXT,         -- JSON {sst_break, convergence, reports}
    PRIMARY KEY (date, lat, lon)
);
"""


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def seed_spots(conn: sqlite3.Connection) -> None:
    spots = json.loads(config.SPOTS_FILE.read_text())
    for s in spots:
        conn.execute(
            """INSERT OR REPLACE INTO spots
               (id, name, lat, lon, region, tide_station, buoy,
                depth_min_ft, depth_max_ft, structure, swell_exposure,
                runoff_risk, notes)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                s["id"], s["name"], s["lat"], s["lon"], s.get("region"),
                s.get("tide_station"), s.get("buoy"),
                s["depth_ft"][0], s["depth_ft"][1],
                json.dumps(s.get("structure", [])),
                s.get("swell_exposure"), s.get("runoff_risk", 0.0),
                s.get("notes"),
            ),
        )
    conn.commit()


def purge_history(conn: sqlite3.Connection, days: int = config.HISTORY_DAYS) -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    for table, col in [
        ("daily_conditions", "date"),
        ("species_scores", "date"),
        ("sst_grid", "date"),
        ("current_grid", "date"),
        ("paddy_grid", "date"),
        ("forum_reports", "posted_at"),
        ("kelp_detections", "observed_at"),
        ("paddy_drift", "date"),
    ]:
        conn.execute(f"DELETE FROM {table} WHERE {col} < ?", (cutoff,))
    conn.commit()
