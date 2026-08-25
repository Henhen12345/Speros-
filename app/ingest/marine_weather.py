"""Open-Meteo marine + weather supplement (Layer 1b fallback, runoff input).

Used two ways:
- per-spot marine forecast when the assigned buoy is down or too far away
- past-72h precipitation at the spot, the runoff/viz-degradation input
"""
import logging
from typing import Optional

import requests

from .. import config

log = logging.getLogger(__name__)


def fetch_marine(lat: float, lon: float) -> Optional[dict]:
    """Today's daytime-average wave height/period/direction + SST."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "wave_height,wave_period,wave_direction,sea_surface_temperature",
        "timezone": "America/Los_Angeles",
        "forecast_days": 1,
    }
    try:
        r = requests.get(config.OPEN_METEO_MARINE_URL, params=params,
                         timeout=config.HTTP_TIMEOUT)
        r.raise_for_status()
        h = r.json()["hourly"]
    except Exception as e:  # noqa: BLE001
        log.warning("open-meteo marine failed (%s,%s): %s", lat, lon, e)
        return None

    def day_avg(key):
        vals = [v for v in h.get(key, [])[6:18] if v is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    return {
        "wave_height_m": day_avg("wave_height"),
        "dominant_period_s": day_avg("wave_period"),
        "wave_dir_deg": day_avg("wave_direction"),
        "water_temp_c": day_avg("sea_surface_temperature"),
    }


def fetch_wind_and_rain(lat: float, lon: float) -> Optional[dict]:
    """Morning-window wind + trailing 72 h precipitation for runoff scoring."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "wind_speed_10m,wind_direction_10m,precipitation",
        "timezone": "America/Los_Angeles",
        "past_days": 3,
        "forecast_days": 1,
        "wind_speed_unit": "ms",
    }
    try:
        r = requests.get(config.OPEN_METEO_FORECAST_URL, params=params,
                         timeout=config.HTTP_TIMEOUT)
        r.raise_for_status()
        h = r.json()["hourly"]
    except Exception as e:  # noqa: BLE001
        log.warning("open-meteo forecast failed (%s,%s): %s", lat, lon, e)
        return None

    times = h.get("time", [])
    precip = h.get("precipitation", [])
    wind = h.get("wind_speed_10m", [])
    wdir = h.get("wind_direction_10m", [])

    # last day of the series is today; past 72 h = everything before today
    today_start = len(times) - 24 if len(times) >= 24 else 0
    rain_72h = sum(v for v in precip[:today_start] if v is not None)

    # dive-window wind (today, config window)
    lo = today_start + config.DIVE_WINDOW_START
    hi = today_start + config.DIVE_WINDOW_END
    w_vals = [v for v in wind[lo:hi] if v is not None]
    d_vals = [v for v in wdir[lo:hi] if v is not None]

    return {
        "rain_72h_mm": round(rain_72h, 1),
        "wind_speed_ms": round(sum(w_vals) / len(w_vals), 2) if w_vals else None,
        "wind_dir_deg": round(sum(d_vals) / len(d_vals), 0) if d_vals else None,
    }
