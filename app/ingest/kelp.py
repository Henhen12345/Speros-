"""Detect floating kelp canopy from Sentinel-2 imagery (Layer 1g).

Surface kelp is one of the few things you *can* see directly from orbit:
the canopy floats at the surface and, unlike water, reflects strongly in
the near infrared. So a plain NDVI over water separates kelp from sea
almost trivially — water sits near or below zero, canopy well above it.

Pipeline:
  1. Search the Element84 Earth Search STAC API (free, no key, AWS open
     data) for recent low-cloud Sentinel-2 L2A scenes over the Bight.
  2. Read the red (B04) and NIR (B08) bands as COG overviews — a decimated
     read, so this pulls a few MB, not a few GB.
  3. NDVI = (NIR - Red) / (NIR + Red); keep pixels over water above a
     threshold, which is the canopy.
  4. Label connected components into discrete paddies with a centroid,
     an area, and the scene timestamp.

Detections are *observations with a timestamp*, not current positions —
kelp drifts. app/scoring/drift.py carries them forward to now.

Requires numpy + rasterio; without them (or with the network blocked) this
returns nothing and the rest of the pipeline carries on unchanged.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

from .. import config, geo

log = logging.getLogger(__name__)

STAC_URL = "https://earth-search.aws.element84.com/v1/search"
COLLECTION = "sentinel-2-l2a"

# NDVI over water. Open ocean is strongly negative; canopy is clearly
# positive. 0.10 keeps thin/submerged canopy edges, which matters because
# a paddy is small and we would rather over-detect and let the operator
# judge than miss one.
NDVI_KELP_MIN = 0.10
# Reject anything this bright in NIR — cloud, wake, sun glint, boat.
NIR_GLINT_MAX = 0.28
MIN_PADDY_PIXELS = 2          # at the decimated resolution below
MAX_PADDY_PIXELS = 20000      # bigger than this is a kelp *forest*, not a paddy
DECIMATION = 8                # 10 m native -> ~80 m per sample


def _search_scenes(days_back: int, max_cloud: int, limit: int) -> list:
    """Recent Sentinel-2 scenes over the Bight, newest first."""
    now = datetime.now(timezone.utc)
    body = {
        "collections": [COLLECTION],
        "bbox": [config.GRID_LON_MIN, config.GRID_LAT_MIN,
                 config.GRID_LON_MAX, config.GRID_LAT_MAX],
        "datetime": f"{(now - timedelta(days=days_back)).strftime('%Y-%m-%dT00:00:00Z')}/"
                    f"{now.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "query": {"eo:cloud_cover": {"lt": max_cloud}},
        "limit": limit,
        "sortby": [{"field": "properties.datetime", "direction": "desc"}],
    }
    try:
        r = requests.post(STAC_URL, json=body, timeout=config.HTTP_TIMEOUT * 2)
        r.raise_for_status()
        return r.json().get("features", [])
    except Exception as e:  # noqa: BLE001
        log.warning("STAC search failed: %s", e)
        return []


def _read_band(href: str, decimation: int):
    """Decimated read of a COG band, returned as float reflectance 0-1."""
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling
    with rasterio.open(href) as src:
        h, w = src.height // decimation, src.width // decimation
        arr = src.read(1, out_shape=(1, h, w),
                       resampling=Resampling.average).astype("float32")
        transform = src.transform * src.transform.scale(
            src.width / w, src.height / h)
        return arr / 10000.0, transform, src.crs   # S2 L2A scaling


def _label_clusters(mask):
    """Connected components (4-neighbour) without a scipy dependency."""
    import numpy as np
    h, w = mask.shape
    labels = np.zeros((h, w), dtype="int32")
    current = 0
    for y in range(h):
        for x in range(w):
            if not mask[y, x] or labels[y, x]:
                continue
            current += 1
            stack = [(y, x)]
            labels[y, x] = current
            while stack:
                cy, cx = stack.pop()
                for ny, nx in ((cy-1, cx), (cy+1, cx), (cy, cx-1), (cy, cx+1)):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] \
                            and not labels[ny, nx]:
                        labels[ny, nx] = current
                        stack.append((ny, nx))
    return labels, current


def detect_from_scene(scene: dict) -> list:
    """Return kelp detections for one STAC scene."""
    import numpy as np
    from rasterio.warp import transform as warp_transform

    assets = scene.get("assets", {})
    red_a = assets.get("red") or assets.get("B04")
    nir_a = assets.get("nir") or assets.get("B08")
    if not red_a or not nir_a:
        return []

    try:
        red, tf, crs = _read_band(red_a["href"], DECIMATION)
        nir, _, _ = _read_band(nir_a["href"], DECIMATION)
    except Exception as e:  # noqa: BLE001
        log.warning("band read failed for %s: %s", scene.get("id"), e)
        return []

    with np.errstate(divide="ignore", invalid="ignore"):
        ndvi = (nir - red) / (nir + red)
    ndvi = np.nan_to_num(ndvi, nan=-1.0, posinf=-1.0, neginf=-1.0)

    mask = (ndvi >= NDVI_KELP_MIN) & (nir < NIR_GLINT_MAX) & (nir > 0.0005)
    if not mask.any():
        return []

    labels, n = _label_clusters(mask)
    ts = scene.get("properties", {}).get("datetime")
    cloud = scene.get("properties", {}).get("eo:cloud_cover")
    px_m = abs(tf.a)                       # metres per sample after decimation

    out = []
    for lab in range(1, n + 1):
        ys, xs = np.where(labels == lab)
        size = len(ys)
        if size < MIN_PADDY_PIXELS or size > MAX_PADDY_PIXELS:
            continue
        cy, cx = float(ys.mean()) + 0.5, float(xs.mean()) + 0.5
        east, north = tf * (cx, cy)
        lon, lat = warp_transform(crs, "EPSG:4326", [east], [north])
        lon, lat = float(lon[0]), float(lat[0])
        if geo.is_land(lat, lon):          # canopy detector also likes fields
            continue
        out.append({
            "lat": round(lat, 5), "lon": round(lon, 5),
            "area_m2": round(size * px_m * px_m),
            "ndvi": round(float(ndvi[ys, xs].mean()), 3),
            "observed_at": ts,
            "scene_id": scene.get("id"),
            "cloud_cover": cloud,
        })
    return out


def fetch_kelp_detections(days_back: int = 5, max_cloud: int = 25,
                          max_scenes: int = 3) -> Optional[list]:
    """Detections across the most recent usable scenes, or None if disabled."""
    if not config.KELP_ENABLED:
        log.info("kelp detection disabled (SPEROS_KELP_ENABLED != 1)")
        return None
    try:
        import numpy  # noqa: F401
        import rasterio  # noqa: F401
    except ImportError:
        log.warning("numpy/rasterio not installed — skipping kelp detection")
        return None

    scenes = _search_scenes(days_back, max_cloud, max_scenes * 4)
    if not scenes:
        return []
    found, used = [], 0
    for scene in scenes:
        if used >= max_scenes:
            break
        dets = detect_from_scene(scene)
        if dets:
            found.extend(dets)
            used += 1
        log.info("scene %s -> %d detections", scene.get("id"), len(dets))
    log.info("kelp detection: %d paddies across %d scenes", len(found), used)
    return found
