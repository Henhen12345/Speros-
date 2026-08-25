"""Where is that paddy *now*?

A satellite sees a paddy at the moment of overpass. By the time you read
the report it has moved, so a detection is only useful with a drift
forecast attached.

The velocity of a floating kelp mat is modelled as three parts:

  1. **Surface current** — the dominant term, from the HF-radar field.
  2. **Wind leeway** — a paddy floats with most of its mass submerged, so
     it takes only a small fraction of the wind, deflected slightly right
     of downwind in the northern hemisphere. Search-and-rescue leeway
     tables put weakly-exposed floating objects near 1-1.5% of wind speed;
     1.2% with a 10 deg deflection is used here.
  3. **Tidal oscillation** — derived from the rate of change of the tide
     curve, aligned to the local flood/ebb axis. Small offshore, real in
     the channels, and it mostly cancels over a full cycle — but it moves
     the paddy *within* the cycle, which is what matters over a few hours.

Integrated with RK4. Uncertainty grows with time from three sources
(current-field error, leeway spread, and the unresolved tidal term), so
the output is a growing circle, never a pin.
"""
import math
from datetime import datetime, timedelta, timezone

# --- model constants -------------------------------------------------------
LEEWAY_FRACTION = 0.012       # paddy speed as a fraction of wind speed
LEEWAY_DEFLECT_DEG = 10.0     # right of downwind (northern hemisphere)
STOKES_FRACTION = 0.010       # Stokes drift as a fraction of wind speed
TIDAL_MAX_MS = 0.10           # peak tidal contribution offshore, m/s
STEP_MINUTES = 20

# Uncertainty growth, m/s of spread (1 sigma). HFR fields carry roughly
# 5-10 cm/s of error, and leeway is the least certain term.
SIGMA_CURRENT_MS = 0.06
SIGMA_LEEWAY_FRAC = 0.35      # of the leeway contribution itself


def _deg_per_m(lat: float):
    """(dlat, dlon) degrees per metre at this latitude."""
    return 1.0 / 111_320.0, 1.0 / (111_320.0 * max(0.15, math.cos(math.radians(lat))))


def sample_current(grid: dict, lat: float, lon: float, max_deg: float = 0.12):
    """Nearest-neighbour (u, v) in m/s from a {(lat,lon): (u,v)} field."""
    if not grid:
        return (0.0, 0.0)
    best, best_d = None, max_deg ** 2
    for (clat, clon), uv in grid.items():
        d = (clat - lat) ** 2 + (clon - lon) ** 2
        if d < best_d:
            best, best_d = uv, d
    return best or (0.0, 0.0)


def wind_leeway(wind_speed_ms: float, wind_dir_deg: float):
    """(u, v) m/s imparted by the wind.

    wind_dir_deg is meteorological — the direction the wind blows FROM —
    so the drift heads toward dir + 180, deflected slightly right.
    """
    if wind_speed_ms is None or wind_dir_deg is None:
        return (0.0, 0.0)
    speed = (wind_speed_ms * LEEWAY_FRACTION) + (wind_speed_ms * STOKES_FRACTION)
    heading = math.radians((wind_dir_deg + 180.0 + LEEWAY_DEFLECT_DEG) % 360.0)
    return (speed * math.sin(heading), speed * math.cos(heading))


def tide_rate_ft_per_h(tides: list, when: datetime) -> float:
    """Signed rate of change of tide height at `when`, from the hi/lo pairs."""
    if not tides or len(tides) < 2:
        return 0.0
    def hours(t):
        hh, mm = t["time"].split(" ")[1].split(":")
        return int(hh) + int(mm) / 60.0
    pts = sorted(tides, key=hours)
    h = when.hour + when.minute / 60.0
    before = after = None
    for p in pts:
        if hours(p) <= h:
            before = p
        elif after is None:
            after = p
    if before is None or after is None:
        return 0.0
    t0, t1 = hours(before), hours(after)
    if t1 <= t0:
        return 0.0
    amp = (after["height_ft"] - before["height_ft"]) / 2.0
    # d/dt of amp*(1 - cos(pi*(t-t0)/(t1-t0)))
    return amp * math.pi / (t1 - t0) * math.sin(math.pi * (h - t0) / (t1 - t0))


def tidal_current(tides: list, when: datetime, axis_deg: float = 115.0):
    """(u, v) m/s tidal term, oscillating along the local flood/ebb axis.

    Flood (rising tide) runs up-coast; ebb reverses it. The default axis
    is the general SoCal shelf orientation; it is a coarse approximation
    and is deliberately capped small.
    """
    rate = tide_rate_ft_per_h(tides, when)       # ft/h, ~ +/-1.5 at peak
    frac = max(-1.0, min(1.0, rate / 1.5))
    speed = frac * TIDAL_MAX_MS
    a = math.radians(axis_deg)
    return (speed * math.sin(a), speed * math.cos(a))


def velocity_at(lat, lon, when, current_grid, wind, tides):
    """Total (u, v) m/s for a paddy at a place and time."""
    cu, cv = sample_current(current_grid, lat, lon)
    wu, wv = wind_leeway(wind.get("speed_ms"), wind.get("dir_deg"))
    tu, tv = tidal_current(tides, when)
    return (cu + wu + tu, cv + wv + tv)


def advect(lat: float, lon: float, start: datetime, end: datetime,
           current_grid: dict, wind: dict, tides: list,
           step_minutes: int = STEP_MINUTES) -> dict:
    """Carry a paddy from `start` to `end`. RK4 through the velocity field.

    Returns the track, the end position, how far it moved, and a 1-sigma
    uncertainty radius that grows with elapsed time.
    """
    if end <= start:
        return {"track": [[lat, lon]], "lat": lat, "lon": lon,
                "distance_km": 0.0, "bearing_deg": None,
                "uncertainty_km": 0.0, "hours": 0.0}

    dt = step_minutes * 60.0
    steps = max(1, int((end - start).total_seconds() // dt))
    t = start
    track = [[round(lat, 5), round(lon, 5)]]
    leeway_speed = 0.0

    for _ in range(steps):
        dlat_m, dlon_m = _deg_per_m(lat)

        def f(la, lo, tt):
            return velocity_at(la, lo, tt, current_grid, wind, tides)

        k1 = f(lat, lon, t)
        k2 = f(lat + k1[1] * dt / 2 * dlat_m, lon + k1[0] * dt / 2 * dlon_m,
               t + timedelta(seconds=dt / 2))
        k3 = f(lat + k2[1] * dt / 2 * dlat_m, lon + k2[0] * dt / 2 * dlon_m,
               t + timedelta(seconds=dt / 2))
        k4 = f(lat + k3[1] * dt * dlat_m, lon + k3[0] * dt * dlon_m,
               t + timedelta(seconds=dt))

        u = (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0]) / 6.0
        v = (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1]) / 6.0
        lon += u * dt * dlon_m
        lat += v * dt * dlat_m
        t += timedelta(seconds=dt)
        track.append([round(lat, 5), round(lon, 5)])

    wu, wv = wind_leeway(wind.get("speed_ms"), wind.get("dir_deg"))
    leeway_speed = math.hypot(wu, wv)

    hours = (end - start).total_seconds() / 3600.0
    start_lat, start_lon = track[0]
    dy = (lat - start_lat) * 111.32
    dx = (lon - start_lon) * 111.32 * math.cos(math.radians(lat))
    dist_km = math.hypot(dx, dy)
    bearing = (math.degrees(math.atan2(dx, dy)) + 360) % 360 if dist_km > 0.01 else None

    # 1 sigma spread: field error and leeway error both accumulate with time,
    # plus the tidal term we could not resolve.
    sigma_ms = math.hypot(SIGMA_CURRENT_MS, leeway_speed * SIGMA_LEEWAY_FRAC)
    unc_km = (sigma_ms * hours * 3600.0) / 1000.0 + TIDAL_MAX_MS * 1.8 * 3.6 * min(hours, 6) / 10

    return {
        "track": track,
        "lat": round(lat, 5), "lon": round(lon, 5),
        "distance_km": round(dist_km, 2),
        "bearing_deg": round(bearing) if bearing is not None else None,
        "uncertainty_km": round(unc_km, 2),
        "hours": round(hours, 1),
    }


def drift_detection(det: dict, now: datetime, current_grid: dict,
                    wind: dict, tides: list, forecast_hours: float = 0.0) -> dict:
    """Full drift record for one detection: observed → now → optional forecast."""
    try:
        obs = datetime.fromisoformat(det["observed_at"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        return {}
    if obs.tzinfo is None:
        obs = obs.replace(tzinfo=timezone.utc)

    to_now = advect(det["lat"], det["lon"], obs, now, current_grid, wind, tides)
    out = {"observed_at": det["observed_at"], "age_hours": to_now["hours"],
           "origin": [det["lat"], det["lon"]], "now": to_now}
    if forecast_hours > 0:
        out["forecast"] = advect(
            to_now["lat"], to_now["lon"], now,
            now + timedelta(hours=forecast_hours),
            current_grid, wind, tides)
    return out
