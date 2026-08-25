"""Satellite SST + temperature-break detection (Layer 1c).

Pulls the MUR SST analysis over the SoCal Bight from NOAA CoastWatch
ERDDAP at ~0.05 deg (native 0.01 deg, stride 5), then computes the local
temperature-gradient magnitude per cell. Strong gradients (temp breaks)
are where paddies, bait, and pelagics concentrate.
"""
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

from .. import config

log = logging.getLogger(__name__)

STRIDE = 5  # 0.01 deg native -> 0.05 deg


def fetch_sst_grid(date_utc: Optional[datetime] = None) -> Optional[dict]:
    """Return {"cells": {(lat, lon): sst_c}, "time": iso} or None.

    MUR publishes with ~1 day latency, so we request yesterday's analysis.
    """
    when = (date_utc or datetime.now(timezone.utc)) - timedelta(days=1)
    tstamp = when.strftime("%Y-%m-%dT09:00:00Z")
    query = (
        f"analysed_sst[({tstamp})]"
        f"[({config.GRID_LAT_MIN}):{STRIDE}:({config.GRID_LAT_MAX})]"
        f"[({config.GRID_LON_MIN}):{STRIDE}:({config.GRID_LON_MAX})]"
    )
    try:
        r = requests.get(f"{config.ERDDAP_SST_URL}?{query}",
                         timeout=config.HTTP_TIMEOUT * 2)
        r.raise_for_status()
        rows = r.json()["table"]["rows"]
    except Exception as e:  # noqa: BLE001
        log.warning("SST fetch failed: %s", e)
        return None

    cells = {}
    for row in rows:  # [time, lat, lon, analysed_sst(K or C depending on dataset)]
        _, lat, lon, sst = row
        if sst is None:
            continue
        sst_c = sst - 273.15 if sst > 200 else sst  # MUR reports Kelvin
        cells[(round(lat, 3), round(lon, 3))] = round(sst_c, 2)
    if not cells:
        return None
    return {"cells": cells, "time": tstamp}


def compute_break_strength(cells: dict) -> dict:
    """Gradient magnitude per cell, normalized 0-1 across the region.

    Gradient is deg-C per km using central differences on the 0.05-deg grid.
    """
    lats = sorted({k[0] for k in cells})
    lons = sorted({k[1] for k in cells})
    if len(lats) < 3 or len(lons) < 3:
        return {}
    dlat = lats[1] - lats[0]
    dlon = lons[1] - lons[0]

    grads = {}
    for (lat, lon), sst in cells.items():
        n = cells.get((round(lat + dlat, 3), lon))
        s = cells.get((round(lat - dlat, 3), lon))
        e = cells.get((lat, round(lon + dlon, 3)))
        w = cells.get((lat, round(lon - dlon, 3)))
        if None in (n, s, e, w):
            continue
        km_lat = dlat * 111.0
        km_lon = dlon * 111.0 * math.cos(math.radians(lat))
        gy = (n - s) / (2 * km_lat)
        gx = (e - w) / (2 * km_lon)
        grads[(lat, lon)] = math.hypot(gx, gy)

    if not grads:
        return {}
    # Normalize against the 95th percentile so one hot pixel doesn't
    # flatten the rest of the map.
    vals = sorted(grads.values())
    p95 = vals[min(len(vals) - 1, int(len(vals) * 0.95))] or 1e-9
    return {k: round(min(1.0, v / p95), 3) for k, v in grads.items()}
