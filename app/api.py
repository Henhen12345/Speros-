"""FastAPI backend (Layer 4).

Endpoints:
  GET  /api/spots           — all spots with today's conditions score
  GET  /api/spots/{id}      — detail: components, raw data, species breakdown
  GET  /api/paddy-heatmap   — paddy-probability grid for the map overlay
  GET  /api/sst-heatmap     — raw SST field (togglable layer)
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

from . import db, pipeline
from .ingest import forum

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
