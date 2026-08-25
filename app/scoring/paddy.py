"""Paddy probability grid (spec 2c).

Blends per-cell: SST break strength (0.45), current convergence (0.35),
and time-decayed community-report density (0.20). Missing layers
renormalize rather than zeroing the map. Output is framed as probability,
never as literal paddy locations.
"""
import math
from datetime import datetime, timezone

from .. import config


def _grid_axes():
    lats, lons = [], []
    lat = config.GRID_LAT_MIN
    while lat <= config.GRID_LAT_MAX + 1e-9:
        lats.append(round(lat, 3))
        lat += config.GRID_STEP
    lon = config.GRID_LON_MIN
    while lon <= config.GRID_LON_MAX + 1e-9:
        lons.append(round(lon, 3))
        lon += config.GRID_STEP
    return lats, lons


def _nearest(cells: dict, lat: float, lon: float, max_deg: float = 0.08):
    """Nearest-neighbor lookup into an irregular {(lat,lon): val} dict."""
    if not cells:
        return None
    best, best_d = None, max_deg ** 2
    # coarse prefilter to keep this O(cells) but cheap in the inner loop
    for (clat, clon), val in cells.items():
        d = (clat - lat) ** 2 + (clon - lon) ** 2
        if d < best_d:
            best, best_d = val, d
    return best


def report_weight(posted_at_iso: str, now: datetime = None) -> float:
    """Exponential time decay — half-life from config (paddies drift fast)."""
    now = now or datetime.now(timezone.utc)
    try:
        posted = datetime.fromisoformat(posted_at_iso.replace("Z", "+00:00"))
        if posted.tzinfo is None:
            posted = posted.replace(tzinfo=timezone.utc)
    except ValueError:
        return 0.0
    age_h = max(0.0, (now - posted).total_seconds() / 3600.0)
    return 0.5 ** (age_h / config.REPORT_HALF_LIFE_H)


def report_density(reports: list, lat: float, lon: float,
                   sigma_deg: float = 0.15) -> float:
    """Gaussian-kernel density of decayed reports at a cell, capped at 1.

    Reports mentioning paddies count full weight; other pelagic reports
    count half (they still hint at where warm water and bait sit).
    """
    total = 0.0
    for rep in reports:
        if rep["lat"] is None or rep["lon"] is None:
            continue
        w = report_weight(rep["posted_at"])
        if not rep["mentions_paddy"]:
            w *= 0.5
        d2 = (rep["lat"] - lat) ** 2 + (rep["lon"] - lon) ** 2
        total += w * math.exp(-d2 / (2 * sigma_deg ** 2))
    return min(1.0, total)


def kelp_density(paddies: list, lat: float, lon: float) -> float:
    """Density of drifted satellite detections at a cell.

    Each paddy is spread over its own drift uncertainty rather than a fixed
    kernel — a fresh detection is a tight, confident blob; a two-day-old one
    is a wide, weak smear, which is exactly how the evidence degrades.
    """
    total = 0.0
    for p in paddies:
        age_h = p.get("age_hours", 0.0) or 0.0
        if age_h > config.KELP_MAX_AGE_H:
            continue
        sigma_deg = max(0.02, (p.get("uncertainty_km", 2.0) or 2.0) / 111.0)
        d2 = (p["lat"] - lat) ** 2 + (p["lon"] - lon) ** 2
        # confidence decays with age on top of the spatial spread
        conf = 0.5 ** (age_h / 30.0)
        total += conf * math.exp(-d2 / (2 * sigma_deg ** 2))
    return min(1.0, total)


def build_paddy_grid(sst_breaks: dict, convergence: dict,
                     reports: list, paddies: list = None) -> dict:
    """Return {(lat, lon): {"score": s, "components": {...}}} over the Bight."""
    lats, lons = _grid_axes()
    paddies = paddies or []
    out = {}
    for lat in lats:
        for lon in lons:
            comps = {
                "sst_break": _nearest(sst_breaks, lat, lon),
                "convergence": _nearest(convergence, lat, lon),
                "kelp_sat": kelp_density(paddies, lat, lon) if paddies else None,
                "reports": report_density(reports, lat, lon) if reports else None,
            }
            weights = {
                "sst_break": config.PADDY_WEIGHTS["sst_break"],
                "convergence": config.PADDY_WEIGHTS["convergence"],
                "kelp_sat": config.PADDY_WEIGHTS["kelp_sat"],
                "reports": config.PADDY_WEIGHTS["reports"],
            }
            acc = wsum = 0.0
            for k, w in weights.items():
                if comps[k] is None:
                    continue
                acc += comps[k] * w
                wsum += w
            if wsum == 0:
                continue  # land / no coverage — leave the cell off the map
            out[(lat, lon)] = {
                "score": round(acc / wsum, 3),
                "components": {k: (round(v, 3) if v is not None else None)
                               for k, v in comps.items()},
            }
    return out


def paddy_score_at(paddy_grid: dict, lat: float, lon: float,
                   radius_deg: float = 0.15) -> float:
    """Max paddy score within a radius of a spot (for pelagic boosts)."""
    best = 0.0
    for (clat, clon), cell in paddy_grid.items():
        if abs(clat - lat) <= radius_deg and abs(clon - lon) <= radius_deg:
            best = max(best, cell["score"])
    return best
