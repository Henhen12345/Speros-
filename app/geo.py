"""Land / water geometry for the SoCal Bight.

The analysis grid is a lat-lon box, so roughly a third of its cells fall on
land — the mainland, Catalina, San Clemente and the northern Channel
Islands. Painting paddy probability or SST across a mountain is obviously
wrong, so every grid product is masked through here before it is stored.

Polygons are Natural Earth 1:10m coastline clipped to the Bight (plus Santa
Barbara Island, which is below Natural Earth's size threshold), shipped as
a flat ring list in app/seed/socal_land.json — no runtime dependency and no
network call.
"""
import json
from functools import lru_cache
from pathlib import Path

_LAND_FILE = Path(__file__).resolve().parent / "seed" / "socal_land.json"


@lru_cache(maxsize=1)
def land_rings() -> list:
    """[[ (lon, lat), ... ], ...] — closed rings of land."""
    return [[(float(x), float(y)) for x, y in ring]
            for ring in json.loads(_LAND_FILE.read_text())]


@lru_cache(maxsize=1)
def _ring_boxes() -> list:
    """(ring, minx, miny, maxx, maxy) so most tests fail on a cheap compare."""
    out = []
    for ring in land_rings():
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        out.append((ring, min(xs), min(ys), max(xs), max(ys)))
    return out


def _in_ring(lon: float, lat: float, ring: list) -> bool:
    """Standard ray casting."""
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and \
                lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def is_land(lat: float, lon: float) -> bool:
    for ring, minx, miny, maxx, maxy in _ring_boxes():
        if minx <= lon <= maxx and miny <= lat <= maxy and _in_ring(lon, lat, ring):
            return True
    return False


def is_water(lat: float, lon: float) -> bool:
    return not is_land(lat, lon)


def distance_to_land_km(lat: float, lon: float, max_km: float = 40.0) -> float:
    """Rough great-circle distance to the nearest coastline vertex.

    Used to keep a spot marker off the beach and to sanity-check seeds; it
    measures to polygon *vertices*, so treat it as approximate.
    """
    import math
    best = max_km
    for ring, minx, miny, maxx, maxy in _ring_boxes():
        if (lon < minx - 1 or lon > maxx + 1 or lat < miny - 1 or lat > maxy + 1):
            continue
        for x, y in ring:
            dx = (x - lon) * 111.0 * math.cos(math.radians(lat))
            dy = (y - lat) * 111.0
            d = math.hypot(dx, dy)
            if d < best:
                best = d
    return round(best, 2)


def mask_water_cells(cells: dict) -> dict:
    """Drop every (lat, lon) key that sits on land."""
    return {(lat, lon): v for (lat, lon), v in cells.items() if is_water(lat, lon)}
