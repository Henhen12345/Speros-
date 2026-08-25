"""NDBC realtime buoy observations (Layer 1b).

Parses the fixed-width realtime2 text feed. Returns a recent-hours average
of wave height, dominant period, wave direction, wind, and water temp.
"""
import logging
from typing import Optional

import requests

from .. import config

log = logging.getLogger(__name__)

# realtime2 columns:
# YY MM DD hh mm WDIR WSPD GST WVHT DPD APD MWD PRES ATMP WTMP DEWP VIS PTDY TIDE
FIELDS = ["WDIR", "WSPD", "GST", "WVHT", "DPD", "APD", "MWD", "PRES",
          "ATMP", "WTMP", "DEWP", "VIS", "PTDY", "TIDE"]


def _num(tok: str) -> Optional[float]:
    if tok in ("MM", ""):
        return None
    try:
        return float(tok)
    except ValueError:
        return None


def fetch_buoy(station: str, hours: int = 6) -> Optional[dict]:
    """Average the most recent `hours` of observations for a buoy.

    Returns metric units as reported by NDBC:
    wave_height_m, dominant_period_s, wave_dir_deg, wind_speed_ms,
    wind_dir_deg, water_temp_c — any of which may be None if the sensor
    is down.
    """
    url = config.NDBC_REALTIME_URL.format(station=station)
    try:
        r = requests.get(url, timeout=config.HTTP_TIMEOUT)
        r.raise_for_status()
        lines = r.text.splitlines()
    except Exception as e:  # noqa: BLE001
        log.warning("buoy fetch failed for %s: %s", station, e)
        return None

    rows = []
    for line in lines:
        if line.startswith("#"):
            continue
        toks = line.split()
        if len(toks) < 15:
            continue
        row = dict(zip(FIELDS, toks[5:]))
        rows.append(row)
        if len(rows) >= hours * 2:  # feed is roughly half-hourly
            break
    if not rows:
        return None

    def avg(key):
        vals = [v for v in (_num(r.get(key, "MM")) for r in rows) if v is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    def circ_avg(key):
        # simple circular mean for directions
        import math
        vals = [v for v in (_num(r.get(key, "MM")) for r in rows) if v is not None]
        if not vals:
            return None
        x = sum(math.cos(math.radians(v)) for v in vals)
        y = sum(math.sin(math.radians(v)) for v in vals)
        return round(math.degrees(math.atan2(y, x)) % 360, 0)

    return {
        "station": station,
        "wave_height_m": avg("WVHT"),
        "dominant_period_s": avg("DPD"),
        "wave_dir_deg": circ_avg("MWD"),
        "wind_speed_ms": avg("WSPD"),
        "wind_gust_ms": avg("GST"),
        "wind_dir_deg": circ_avg("WDIR"),
        "water_temp_c": avg("WTMP"),
        "samples": len(rows),
    }
