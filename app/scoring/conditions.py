"""Per-spot daily conditions score (spec 2a).

Weighted blend: swell 30%, wind 25%, tide 20%, water temp 15%, runoff 10%.
Every sub-score is 0-100; missing inputs drop out and the weights
renormalize, so one dead buoy doesn't zero a spot.
"""
import math
from datetime import datetime
from typing import Optional

from .. import config

M_TO_FT = 3.28084
MS_TO_KT = 1.94384

# Compass letter -> degrees the spot faces (wind FROM this direction is onshore)
FACING_DEG = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180,
              "SW": 225, "W": 270, "NW": 315}


def score_swell(height_m: Optional[float], period_s: Optional[float]) -> Optional[float]:
    """Smaller swell + longer period = better visibility."""
    if height_m is None:
        return None
    ft = height_m * M_TO_FT
    # 1 ft or less ~ 100, fades to 0 by 8 ft
    base = max(0.0, min(100.0, 100.0 * (1 - (ft - 1.0) / 7.0)))
    if period_s:
        if period_s >= 14:      # long-period groundswell moves less water column
            base = min(100.0, base + 10)
        elif period_s <= 8:     # short wind swell churns the shallows
            base = max(0.0, base - 15)
    return round(base, 1)


def score_wind(speed_ms: Optional[float], dir_deg: Optional[float],
               exposure: Optional[str]) -> Optional[float]:
    """Lower wind = better; onshore wind gets an extra penalty."""
    if speed_ms is None:
        return None
    kt = speed_ms * MS_TO_KT
    base = max(0.0, min(100.0, 100.0 * (1 - (kt - 4.0) / 14.0)))  # calm<=4kt, dead>=18kt
    if dir_deg is not None and exposure in FACING_DEG:
        diff = abs((dir_deg - FACING_DEG[exposure] + 180) % 360 - 180)
        if diff <= 60:  # blowing straight at the spot
            base *= 0.7
    return round(base, 1)


def score_tide(tides: Optional[list], window=(config.DIVE_WINDOW_START,
                                              config.DIVE_WINDOW_END)) -> Optional[float]:
    """Moving water in the morning window scores high; slack scores low.

    Approximates tide rate at the window midpoint from the bracketing
    hi/lo pair using the standard sinusoidal interpolation.
    """
    if not tides or len(tides) < 2:
        return None
    mid_h = (window[0] + window[1]) / 2.0

    def hours(t):
        dt = datetime.strptime(t, "%Y-%m-%d %H:%M")
        return dt.hour + dt.minute / 60.0

    events = sorted(tides, key=lambda e: hours(e["time"]))
    before = after = None
    for e in events:
        if hours(e["time"]) <= mid_h:
            before = e
        elif after is None:
            after = e
    if before is None or after is None:
        # window falls outside today's hi/lo pairs; use first pair as proxy
        before, after = events[0], events[1]

    t0, t1 = hours(before["time"]), hours(after["time"])
    h0, h1 = before["height_ft"], after["height_ft"]
    if t1 == t0:
        return None
    # height(t) = mid + amp*cos(pi*(t-t0)/(t1-t0)); rate peaks mid-cycle
    phase = math.pi * (mid_h - t0) / (t1 - t0)
    rate = abs((h1 - h0) / 2 * math.pi / (t1 - t0) * math.sin(phase))  # ft/hr
    # ~1.2 ft/hr of movement is a solid exchange -> 100
    return round(min(100.0, rate / 1.2 * 100.0), 1)


def score_water_temp(temp_c: Optional[float]) -> Optional[float]:
    """General diveability band; species preferences are scored separately."""
    if temp_c is None:
        return None
    f = temp_c * 9 / 5 + 32
    if 64 <= f <= 72:
        return 100.0
    if f < 64:
        return round(max(0.0, 100 - (64 - f) * 8), 1)   # cold: thick suit, less life
    return round(max(0.0, 100 - (f - 72) * 6), 1)       # very warm: viz can drop


def score_runoff(rain_72h_mm: Optional[float], runoff_risk: float) -> Optional[float]:
    """Recent rain degrades viz near river mouths and harbors."""
    if rain_72h_mm is None:
        return None
    penalty = rain_72h_mm * 6.0 * (0.4 + runoff_risk)
    return round(max(0.0, 100.0 - penalty), 1)


def blend(components: dict) -> Optional[float]:
    """Weighted blend; missing components renormalize the weights."""
    total_w = 0.0
    acc = 0.0
    for key, weight in config.CONDITION_WEIGHTS.items():
        val = components.get(key)
        if val is None:
            continue
        acc += val * weight
        total_w += weight
    if total_w == 0:
        return None
    return round(acc / total_w, 1)


def summarize(components: dict, raw: dict) -> str:
    """Plain-language morning summary."""
    bits = []
    sw = components.get("swell")
    if sw is not None:
        h = raw.get("wave_height_m")
        ft = f"{h * M_TO_FT:.1f} ft" if h is not None else "unknown"
        bits.append("small swell" if sw >= 70 else
                    "moderate swell" if sw >= 40 else f"big swell ({ft})")
    wd = components.get("wind")
    if wd is not None:
        bits.append("light wind" if wd >= 70 else
                    "breezy" if wd >= 40 else "windy — expect chop")
    td = components.get("tide")
    if td is not None:
        bits.append("moving tide" if td >= 60 else "near slack tide")
    tp = raw.get("water_temp_c")
    if tp is not None:
        bits.append(f"{tp * 9 / 5 + 32:.0f}°F water")
    ro = components.get("runoff")
    if ro is not None and ro < 60:
        bits.append("runoff likely hurting viz")

    score = blend(components)
    if score is None:
        return "No data available for this spot today."
    verdict = ("Solid morning — go." if score >= 70 else
               "Fishable, manage expectations." if score >= 45 else
               "Rough call — probably skip it.")
    joined = ", ".join(bits)
    joined = joined[0].upper() + joined[1:] if joined else "No detail"
    return f"{joined}. {verdict}"
