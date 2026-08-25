"""HF-radar surface currents + convergence detection (Layer 1d).

Pulls the 6 km US West Coast HFR field from ERDDAP and computes horizontal
divergence; negative divergence (convergence) is where floating debris and
kelp paddies accumulate.
"""
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

from .. import config

log = logging.getLogger(__name__)


def fetch_current_grid(date_utc: Optional[datetime] = None) -> Optional[dict]:
    """Return {"cells": {(lat, lon): (u, v)}, "time": iso} or None.

    Requests a recent hour (HFR is hourly with a few hours of latency).
    Tries a few hours back until one returns data.
    """
    base = date_utc or datetime.now(timezone.utc)
    for hours_back in (3, 6, 12, 24):
        when = (base - timedelta(hours=hours_back)).replace(
            minute=0, second=0, microsecond=0)
        tstamp = when.strftime("%Y-%m-%dT%H:00:00Z")
        query = (
            f"water_u[({tstamp})]"
            f"[({config.GRID_LAT_MIN}):({config.GRID_LAT_MAX})]"
            f"[({config.GRID_LON_MIN}):({config.GRID_LON_MAX})],"
            f"water_v[({tstamp})]"
            f"[({config.GRID_LAT_MIN}):({config.GRID_LAT_MAX})]"
            f"[({config.GRID_LON_MIN}):({config.GRID_LON_MAX})]"
        )
        try:
            r = requests.get(f"{config.ERDDAP_HFR_URL}?{query}",
                             timeout=config.HTTP_TIMEOUT * 2)
            if r.status_code != 200:
                continue
            rows = r.json()["table"]["rows"]
        except Exception as e:  # noqa: BLE001
            log.warning("HFR fetch failed (%s back): %s", hours_back, e)
            continue

        cells = {}
        for row in rows:  # [time, lat, lon, u, v]
            _, lat, lon, u, v = row
            if u is None or v is None:
                continue
            cells[(round(lat, 3), round(lon, 3))] = (u, v)
        if cells:
            return {"cells": cells, "time": tstamp}
    log.warning("HFR: no data found in the last 24 h")
    return None


def compute_convergence(cells: dict) -> dict:
    """Convergence score 0-1 per cell (0 = divergent/neutral).

    div = du/dx + dv/dy; convergence = -div, normalized by 95th pct.
    """
    lats = sorted({k[0] for k in cells})
    lons = sorted({k[1] for k in cells})
    if len(lats) < 3 or len(lons) < 3:
        return {}
    dlat = min(b - a for a, b in zip(lats, lats[1:]) if b - a > 1e-6)
    dlon = min(b - a for a, b in zip(lons, lons[1:]) if b - a > 1e-6)

    conv = {}
    for (lat, lon), (_, _) in cells.items():
        e = cells.get((lat, round(lon + dlon, 3)))
        w = cells.get((lat, round(lon - dlon, 3)))
        n = cells.get((round(lat + dlat, 3), lon))
        s = cells.get((round(lat - dlat, 3), lon))
        if None in (e, w, n, s):
            continue
        dx = 2 * dlon * 111000.0 * math.cos(math.radians(lat))
        dy = 2 * dlat * 111000.0
        div = (e[0] - w[0]) / dx + (n[1] - s[1]) / dy
        conv[(lat, lon)] = -div  # positive = convergent

    if not conv:
        return {}
    pos = sorted(v for v in conv.values() if v > 0)
    if not pos:
        return {k: 0.0 for k in conv}
    p95 = pos[min(len(pos) - 1, int(len(pos) * 0.95))] or 1e-9
    return {k: round(min(1.0, max(0.0, v / p95)), 3) for k, v in conv.items()}
