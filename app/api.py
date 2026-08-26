"""FastAPI backend (Layer 4).

Endpoints:
  GET  /api/spots           — all spots with today's conditions score
  GET  /api/spots/{id}      — detail: components, raw data, species breakdown
  GET  /api/paddy-heatmap   — paddy-probability grid for the map overlay
  GET  /api/sst-heatmap     — raw SST field (togglable layer)
  GET  /api/predict         — score an arbitrary lat/lon: paddy odds + species
  GET  /api/paddies         — satellite kelp detections drifted to now
  GET  /api/current-grid    — surface current field (static build uses it)
  GET  /api/context         — sun (first light / sunrise) + moon phase
  GET  /api/reports         — recent community reports (raw, for review)
  POST /api/reports         — manual report entry (the scraper-free path)
  POST /api/refresh         — run the daily pipeline on demand
Serves the frontend from / (static).

Run: uvicorn app.api:app --host 0.0.0.0 --port 8000
"""
import json
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import astro, db, geo, pipeline
from .ingest import forum
from .scoring import species as species_rules

app = FastAPI(title="Speros — SoCal Spearfishing Conditions")
FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
PT = ZoneInfo("America/Los_Angeles")


def _today() -> str:
    return datetime.now(PT).strftime("%Y-%m-%d")


def _latest_date(conn, table: str) -> Optional[str]:
    row = conn.execute(f"SELECT MAX(date) AS d FROM {table}").fetchone()
    return row["d"]


@app.get("/api/spots")
def list_spots():
    conn = db.connect()
    try:
        db.seed_spots(conn)
        date = _latest_date(conn, "daily_conditions")
        rows = conn.execute(
            """SELECT s.*, c.score, c.summary, c.date AS score_date
               FROM spots s
               LEFT JOIN daily_conditions c
                 ON c.spot_id = s.id AND c.date = ?""",
            (date or _today(),),
        ).fetchall()
        return {
            "date": date,
            "spots": [
                {
                    "id": r["id"], "name": r["name"], "lat": r["lat"],
                    "lon": r["lon"], "region": r["region"],
                    "structure": json.loads(r["structure"] or "[]"),
                    "depth_ft": [r["depth_min_ft"], r["depth_max_ft"]],
                    "score": r["score"], "summary": r["summary"],
                    "notes": r["notes"],
                }
                for r in rows
            ],
        }
    finally:
        conn.close()


@app.get("/api/spots/{spot_id}")
def spot_detail(spot_id: str):
    conn = db.connect()
    try:
        spot = conn.execute("SELECT * FROM spots WHERE id=?",
                            (spot_id,)).fetchone()
        if not spot:
            raise HTTPException(404, "unknown spot")
        date = _latest_date(conn, "daily_conditions")
        cond = conn.execute(
            "SELECT * FROM daily_conditions WHERE spot_id=? AND date=?",
            (spot_id, date),
        ).fetchone()
        sp_rows = conn.execute(
            """SELECT species, score, reasons FROM species_scores
               WHERE spot_id=? AND date=? ORDER BY score DESC""",
            (spot_id, date),
        ).fetchall()
        history = conn.execute(
            """SELECT date, score FROM daily_conditions
               WHERE spot_id=? ORDER BY date""",
            (spot_id,),
        ).fetchall()
        return {
            "id": spot["id"], "name": spot["name"],
            "lat": spot["lat"], "lon": spot["lon"],
            "region": spot["region"], "notes": spot["notes"],
            "swell_exposure": spot["swell_exposure"],
            "structure": json.loads(spot["structure"] or "[]"),
            "depth_ft": [spot["depth_min_ft"], spot["depth_max_ft"]],
            "date": date,
            "score": cond["score"] if cond else None,
            "summary": cond["summary"] if cond else None,
            "components": json.loads(cond["components"]) if cond else None,
            "raw": json.loads(cond["raw"]) if cond else None,
            "species": [
                {"species": r["species"], "score": r["score"],
                 **json.loads(r["reasons"] or "{}")}
                for r in sp_rows
            ],
            "history": [{"date": r["date"], "score": r["score"]}
                        for r in history],
        }
    finally:
        conn.close()


@app.get("/api/paddy-heatmap")
def paddy_heatmap():
    conn = db.connect()
    try:
        date = _latest_date(conn, "paddy_grid")
        rows = conn.execute(
            "SELECT lat, lon, score FROM paddy_grid WHERE date=?",
            (date,),
        ).fetchall()
        return {
            "date": date,
            "note": ("Probability inference from SST breaks, current "
                     "convergence, and community reports — not observed "
                     "paddy locations."),
            "cells": [[r["lat"], r["lon"], r["score"]] for r in rows],
        }
    finally:
        conn.close()


@app.get("/api/sst-heatmap")
def sst_heatmap():
    conn = db.connect()
    try:
        date = _latest_date(conn, "sst_grid")
        rows = conn.execute(
            "SELECT lat, lon, sst_c, break_strength FROM sst_grid WHERE date=?",
            (date,),
        ).fetchall()
        return {
            "date": date,
            "cells": [[r["lat"], r["lon"], r["sst_c"], r["break_strength"]]
                      for r in rows],
        }
    finally:
        conn.close()


@app.get("/api/current-grid")
def current_grid():
    """Surface current field. Served so the static build can run the
    tap-anywhere scoring in the browser with the same numbers."""
    conn = db.connect()
    try:
        date = _latest_date(conn, "current_grid")
        rows = conn.execute(
            "SELECT lat, lon, u, v, convergence FROM current_grid WHERE date=?",
            (date,),
        ).fetchall()
        return {"date": date,
                "cells": [[r["lat"], r["lon"], r["u"], r["v"], r["convergence"]]
                          for r in rows]}
    finally:
        conn.close()


@app.get("/api/paddies")
def paddies():
    """Satellite kelp detections, each carried forward to now by the drift model.

    `observed` is where the satellite actually saw the mat; `now` is the
    model's estimate of where it is at this moment, with a 1-sigma radius;
    `forecast` projects it a few hours further for planning the run out.
    """
    conn = db.connect()
    try:
        rows = conn.execute(
            """SELECT k.id, k.lat AS obs_lat, k.lon AS obs_lon, k.observed_at,
                      k.area_m2, k.ndvi, k.source, k.scene_id, k.cloud_cover,
                      d.age_hours, d.now_lat, d.now_lon, d.distance_km,
                      d.bearing_deg, d.uncertainty_km, d.track, d.forecast
               FROM kelp_detections k
               JOIN paddy_drift d ON d.detection_id = k.id
               ORDER BY d.age_hours"""
        ).fetchall()
        return {
            "note": ("Kelp canopy seen from orbit (Sentinel-2 NDVI over water), "
                     "then advected by surface current, wind leeway and tide. "
                     "The circle is 1-sigma drift uncertainty — search it, "
                     "don't drive to the pin."),
            "paddies": [
                {
                    "id": r["id"],
                    "observed": {"lat": r["obs_lat"], "lon": r["obs_lon"],
                                 "at": r["observed_at"]},
                    "area_m2": r["area_m2"], "ndvi": r["ndvi"],
                    "source": r["source"], "scene_id": r["scene_id"],
                    "cloud_cover": r["cloud_cover"],
                    "age_hours": r["age_hours"],
                    "now": {"lat": r["now_lat"], "lon": r["now_lon"],
                            "distance_km": r["distance_km"],
                            "bearing_deg": r["bearing_deg"],
                            "uncertainty_km": r["uncertainty_km"]},
                    "track": json.loads(r["track"] or "[]"),
                    "forecast": json.loads(r["forecast"] or "null"),
                }
                for r in rows
            ],
        }
    finally:
        conn.close()


@app.get("/api/coastline")
def coastline():
    """Land polygons for the Bight, so the client can mask overlays.

    The analysis grid is 0.05 deg (~5.5 km); Catalina's isthmus is under a
    kilometre wide, so masking at grid resolution paints straight over it.
    The client rasterises these rings at render resolution instead.
    """
    return {"rings": [[[round(x, 4), round(y, 4)] for x, y in ring]
                      for ring in geo.land_rings()]}


@app.get("/api/context")
def daily_context():
    """Sun and moon context for the day — first light, sunrise, moon phase."""
    return astro.context()


@app.get("/api/predict")
def predict(lat: float, lon: float):
    """Score an arbitrary patch of water — what you get when you tap the map.

    Returns paddy probability, SST and break strength, current convergence,
    and species likelihood for that water, plus the nearest saved spot.
    """
    if not (31.5 <= lat <= 35.5 and -122.0 <= lon <= -116.0):
        raise HTTPException(400, "point is outside the SoCal Bight coverage area")
    if geo.is_land(lat, lon):
        raise HTTPException(400, "that point is on land — tap the water")
    conn = db.connect()
    try:
        db.seed_spots(conn)
        date = _latest_date(conn, "paddy_grid") or _latest_date(conn, "daily_conditions")

        def nearest_cell(table, cols):
            row = conn.execute(
                f"""SELECT {cols}, ((lat-?)*(lat-?) + (lon-?)*(lon-?)) AS d2
                    FROM {table} WHERE date=? ORDER BY d2 LIMIT 1""",
                (lat, lat, lon, lon, date),
            ).fetchone()
            return dict(row) if row else None

        paddy_cell = nearest_cell("paddy_grid", "lat, lon, score, components")
        sst_cell = nearest_cell("sst_grid", "lat, lon, sst_c, break_strength")
        cur_cell = nearest_cell("current_grid", "lat, lon, u, v, convergence")

        # Nearest saved spot — borrows its structure if you tapped right on it.
        spot_row = conn.execute(
            """SELECT *, ((lat-?)*(lat-?) + (lon-?)*(lon-?)) AS d2
               FROM spots ORDER BY d2 LIMIT 1""",
            (lat, lat, lon, lon),
        ).fetchone()
        nearest_spot, structures = None, ["open_water"]
        if spot_row:
            import math as _m
            dist_km = _m.sqrt(spot_row["d2"]) * 111.0
            cond = conn.execute(
                "SELECT score, summary FROM daily_conditions WHERE spot_id=? AND date=?",
                (spot_row["id"], _latest_date(conn, "daily_conditions")),
            ).fetchone()
            nearest_spot = {
                "id": spot_row["id"], "name": spot_row["name"],
                "distance_km": round(dist_km, 1),
                "score": cond["score"] if cond else None,
                "summary": cond["summary"] if cond else None,
            }
            if dist_km <= 4.0:
                structures = json.loads(spot_row["structure"] or "[]") or structures

        paddy_score = paddy_cell["score"] if paddy_cell else 0.0
        temp_c = sst_cell["sst_c"] if sst_cell else None
        month = datetime.now(PT).month
        sp = species_rules.score_species(month, temp_c, structures, paddy_score)

        return {
            "date": date,
            "lat": round(lat, 4), "lon": round(lon, 4),
            "paddy_probability": paddy_score,
            "paddy_components": (json.loads(paddy_cell["components"])
                                 if paddy_cell and paddy_cell["components"] else None),
            "sst_c": temp_c,
            "sst_break_strength": sst_cell["break_strength"] if sst_cell else None,
            "convergence": cur_cell["convergence"] if cur_cell else None,
            "current_u": cur_cell["u"] if cur_cell else None,
            "current_v": cur_cell["v"] if cur_cell else None,
            "structures_assumed": structures,
            "nearest_spot": nearest_spot,
            "species": sorted(
                [{"species": k, **v} for k, v in sp.items()],
                key=lambda x: -x["score"]),
        }
    finally:
        conn.close()


@app.get("/api/reports")
def list_reports(limit: int = 50):
    conn = db.connect()
    try:
        rows = conn.execute(
            """SELECT * FROM forum_reports
               ORDER BY posted_at DESC LIMIT ?""", (min(limit, 200),),
        ).fetchall()
        return {
            "reports": [
                {
                    "id": r["id"], "source": r["source"], "url": r["url"],
                    "posted_at": r["posted_at"], "text": r["text"],
                    "species": json.loads(r["species"] or "[]"),
                    "places": json.loads(r["places"] or "[]"),
                    "lat": r["lat"], "lon": r["lon"],
                    "mentions_paddy": bool(r["mentions_paddy"]),
                }
                for r in rows
            ]
        }
    finally:
        conn.close()


class ReportIn(BaseModel):
    text: str = Field(min_length=5, max_length=4000)
    lat: Optional[float] = None
    lon: Optional[float] = None
    posted_at: Optional[str] = None


@app.post("/api/reports")
def add_report(report: ReportIn):
    conn = db.connect()
    try:
        rid = forum.add_report(conn, report.text, source="manual",
                               posted_at=report.posted_at,
                               lat=report.lat, lon=report.lon)
        return {"id": rid, "status": "ok"}
    finally:
        conn.close()


@app.post("/api/refresh")
def refresh():
    """Run the full daily pipeline now (also wired to cron)."""
    return pipeline.run()


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
