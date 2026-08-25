"""Sun and moon context — pure math, no network, no dependencies.

Spearfishing-relevant because: you plan around first light, and the moon
drives both tidal range (spring vs neap) and the squid spawn that white
seabass follow. Displayed as context alongside the scores; it does not
silently alter the conditions or species engines.
"""
import math
from datetime import date, datetime, timedelta, timezone

SYNODIC = 29.530588853  # days between new moons
# Reference new moon: 2000-01-06 18:14 UTC
_NEW_MOON_EPOCH = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)

PHASE_NAMES = [
    (0.0625, "New Moon", "\U0001F311"),
    (0.1875, "Waxing Crescent", "\U0001F312"),
    (0.3125, "First Quarter", "\U0001F313"),
    (0.4375, "Waxing Gibbous", "\U0001F314"),
    (0.5625, "Full Moon", "\U0001F315"),
    (0.6875, "Waning Gibbous", "\U0001F316"),
    (0.8125, "Last Quarter", "\U0001F317"),
    (0.9375, "Waning Crescent", "\U0001F318"),
]


def moon_phase(when: datetime = None) -> dict:
    """Phase fraction 0-1 (0 = new), illumination %, name and emoji."""
    when = when or datetime.now(timezone.utc)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    days = (when - _NEW_MOON_EPOCH).total_seconds() / 86400.0
    frac = (days % SYNODIC) / SYNODIC
    illum = (1 - math.cos(2 * math.pi * frac)) / 2
    name, emoji = PHASE_NAMES[-1][1], PHASE_NAMES[-1][2]
    for edge, nm, em in PHASE_NAMES:
        if frac < edge:
            name, emoji = nm, em
            break
    else:
        name, emoji = "New Moon", "\U0001F311"
    # Spring tides near new/full mean bigger exchanges (more current).
    spring = min(frac, 1 - frac) < 0.12 or abs(frac - 0.5) < 0.12
    return {
        "phase": round(frac, 3),
        "illumination": round(illum * 100, 0),
        "name": name,
        "emoji": emoji,
        "tide_regime": "spring" if spring else "neap",
        "note": ("Spring tides — bigger exchanges, more current and moving water."
                 if spring else
                 "Neap tides — gentler exchanges, less current."),
    }


def _solar_events(lat: float, lon: float, day: date, zenith: float = 90.833):
    """NOAA sunrise/sunset algorithm. Returns (rise_utc_h, set_utc_h) or None."""
    n = day.toordinal() - date(day.year, 1, 1).toordinal() + 1
    lng_hour = lon / 15.0
    out = []
    for is_rise in (True, False):
        t = n + ((6 - lng_hour) / 24 if is_rise else (18 - lng_hour) / 24)
        m = (0.9856 * t) - 3.289                               # mean anomaly
        l = m + (1.916 * math.sin(math.radians(m))) \
              + (0.020 * math.sin(math.radians(2 * m))) + 282.634
        l %= 360
        ra = math.degrees(math.atan(0.91764 * math.tan(math.radians(l)))) % 360
        ra += (l // 90) * 90 - (ra // 90) * 90                 # same quadrant as l
        ra /= 15.0
        sin_dec = 0.39782 * math.sin(math.radians(l))
        cos_dec = math.cos(math.asin(sin_dec))
        cos_h = (math.cos(math.radians(zenith))
                 - (sin_dec * math.sin(math.radians(lat)))) / \
                (cos_dec * math.cos(math.radians(lat)))
        if cos_h > 1 or cos_h < -1:
            return None                                        # never rises/sets
        h = math.degrees(math.acos(cos_h))
        h = (360 - h) / 15.0 if is_rise else h / 15.0
        out.append((h + ra - (0.06571 * t) - 6.622 - lng_hour) % 24)
    return out[0], out[1]


def sun_times(lat: float, lon: float, day: date = None, tz_offset_h: float = -7.0) -> dict:
    """Sunrise, sunset and civil first light in local clock hours."""
    day = day or date.today()
    res = {}
    official = _solar_events(lat, lon, day, 90.833)
    civil = _solar_events(lat, lon, day, 96.0)

    def fmt(h):
        h = (h + tz_offset_h) % 24
        return f"{int(h):02d}:{int(round((h % 1) * 60)) % 60:02d}"

    if official:
        res["sunrise"] = fmt(official[0])
        res["sunset"] = fmt(official[1])
        res["daylight_h"] = round((official[1] - official[0]) % 24, 1)
    if civil:
        res["first_light"] = fmt(civil[0])
        res["last_light"] = fmt(civil[1])
    return res


def context(lat: float = 33.5, lon: float = -118.2, when: datetime = None) -> dict:
    when = when or datetime.now(timezone.utc)
    local = when + timedelta(hours=-7)
    return {"moon": moon_phase(when),
            "sun": sun_times(lat, lon, local.date())}
