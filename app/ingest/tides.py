"""NOAA CO-OPS tide predictions (Layer 1a). Free, no API key."""
import logging
from typing import Optional

import requests

from .. import config

log = logging.getLogger(__name__)


def fetch_tides(station_id: str, date_yyyymmdd: str) -> Optional[list]:
    """Return today's hi/lo predictions for a station.

    Each item: {"time": "2026-08-25 04:12", "height_ft": 1.3, "type": "L"}
    """
    params = {
        "product": "predictions",
        "application": "speros",
        "begin_date": date_yyyymmdd,
        "end_date": date_yyyymmdd,
        "datum": "MLLW",
        "station": station_id,
        "time_zone": "lst_ldt",
        "units": "english",
        "interval": "hilo",
        "format": "json",
    }
    try:
        r = requests.get(config.NOAA_TIDES_URL, params=params,
                         timeout=config.HTTP_TIMEOUT)
        r.raise_for_status()
        preds = r.json().get("predictions", [])
    except Exception as e:  # noqa: BLE001 - ingest must degrade gracefully
        log.warning("tide fetch failed for %s: %s", station_id, e)
        return None
    return [
        {"time": p["t"], "height_ft": float(p["v"]), "type": p["type"]}
        for p in preds
    ]
