"""Rule-based species likelihood (spec 2b).

Rules blend season, water temp, spot structure, and — for pelagics —
proximity to SST breaks / paddy-probability zones. The rules encode
standard SoCal patterns and are meant to be tuned by the owner; the app
just applies them systematically to live data.
"""
from typing import Optional

# month -> factor; 1.0 peak, 0 effectively out of season
def _season(peak, shoulder):
    d = {m: 0.15 for m in range(1, 13)}
    for m in shoulder:
        d[m] = 0.6
    for m in peak:
        d[m] = 1.0
    return d


SPECIES_RULES = {
    "calico_bass": {
        "label": "Calico Bass",
        "season": _season(peak=[5, 6, 7, 8, 9, 10], shoulder=[3, 4, 11, 12]),
        "temp_f": (58, 74),
        "temp_ideal_f": (62, 70),
        "structures": {"kelp_bed": 1.0, "reef": 0.9, "boiler_rocks": 0.9,
                       "artificial_reef": 0.8, "cobble": 0.6, "deep_reef": 0.5,
                       "pinnacle": 0.6, "sand_edge": 0.3, "dropoff": 0.6},
        "pelagic": False,
    },
    "yellowtail": {
        "label": "Yellowtail",
        "season": _season(peak=[5, 6, 7, 8, 9, 10], shoulder=[4, 11]),
        "temp_f": (62, 78),
        "temp_ideal_f": (66, 74),
        "structures": {"open_water": 1.0, "bank": 1.0, "pinnacle": 0.9,
                       "kelp_bed": 0.7, "dropoff": 0.8, "deep_reef": 0.7,
                       "reef": 0.5, "boiler_rocks": 0.5},
        "pelagic": True,
    },
    "white_seabass": {
        "label": "White Seabass",
        "season": _season(peak=[3, 4, 5, 6], shoulder=[2, 7, 8]),
        "temp_f": (58, 70),
        "temp_ideal_f": (60, 66),
        "structures": {"kelp_bed": 1.0, "deep_reef": 0.9, "dropoff": 0.8,
                       "sand_edge": 0.6, "reef": 0.6, "cobble": 0.6,
                       "artificial_reef": 0.6, "pinnacle": 0.7},
        "pelagic": False,
    },
    "halibut": {
        "label": "California Halibut",
        "season": _season(peak=[3, 4, 5, 6], shoulder=[2, 7, 8, 9]),
        "temp_f": (56, 70),
        "temp_ideal_f": (60, 66),
        "structures": {"sand_edge": 1.0, "artificial_reef": 0.8, "cobble": 0.7,
                       "reef": 0.5, "kelp_bed": 0.4, "deep_reef": 0.4},
        "pelagic": False,
    },
    "sheephead": {
        "label": "California Sheephead",
        "season": _season(peak=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
                          shoulder=[]),
        "temp_f": (54, 74),
        "temp_ideal_f": (58, 70),
        "structures": {"reef": 1.0, "kelp_bed": 0.9, "boiler_rocks": 0.9,
                       "deep_reef": 0.8, "pinnacle": 0.8, "dropoff": 0.7,
                       "artificial_reef": 0.7, "cobble": 0.5},
        "pelagic": False,
    },
    "dorado": {
        "label": "Dorado (Mahi)",
        "season": _season(peak=[8, 9], shoulder=[7, 10]),
        "temp_f": (68, 82),
        "temp_ideal_f": (72, 78),
        "structures": {"open_water": 1.0, "bank": 0.9},
        "pelagic": True,
    },
    "bonito": {
        "label": "Bonito",
        "season": _season(peak=[5, 6, 7, 8, 9, 10], shoulder=[3, 4, 11]),
        "temp_f": (60, 76),
        "temp_ideal_f": (63, 72),
        "structures": {"open_water": 0.9, "kelp_bed": 0.7, "reef": 0.6,
                       "bank": 0.8, "dropoff": 0.7, "artificial_reef": 0.7,
                       "pinnacle": 0.6, "boiler_rocks": 0.5},
        "pelagic": True,
    },
}


def _temp_factor(temp_c: Optional[float], rule) -> tuple:
    if temp_c is None:
        return 0.7, None  # unknown temp: mild haircut, don't zero it
    f = temp_c * 9 / 5 + 32
    lo, hi = rule["temp_f"]
    ilo, ihi = rule["temp_ideal_f"]
    if f < lo or f > hi:
        return 0.05, f
    if ilo <= f <= ihi:
        return 1.0, f
    edge = (ilo - f) / (ilo - lo) if f < ilo else (f - ihi) / (hi - ihi)
    return round(1.0 - 0.7 * edge, 2), f


def score_species(month: int, temp_c: Optional[float], structures: list,
                  paddy_score: float = 0.0) -> dict:
    """Return {species: {"score": 0-100, "reasons": [...]}} for one spot.

    paddy_score is the 0-1 paddy-probability at/near the spot; it boosts
    pelagics only.
    """
    out = {}
    for key, rule in SPECIES_RULES.items():
        season_f = rule["season"][month]
        struct_f = max((rule["structures"].get(s, 0.0) for s in structures),
                       default=0.0)
        temp_f, temp_deg = _temp_factor(temp_c, rule)

        score = 100.0 * season_f * struct_f * temp_f
        reasons = []
        if season_f >= 1.0:
            reasons.append("peak season")
        elif season_f >= 0.6:
            reasons.append("shoulder season")
        else:
            reasons.append("out of season")
        if temp_deg is not None:
            if temp_f >= 1.0:
                reasons.append(f"water temp ideal ({temp_deg:.0f}°F)")
            elif temp_f <= 0.05:
                reasons.append(f"water too {'cold' if temp_deg < rule['temp_f'][0] else 'warm'} ({temp_deg:.0f}°F)")
        if struct_f >= 0.9:
            reasons.append("prime structure here")
        elif struct_f <= 0.3:
            reasons.append("marginal structure for this species")

        if rule["pelagic"] and paddy_score > 0.3:
            boost = 1.0 + 0.35 * paddy_score
            score *= boost
            reasons.append("near an SST break / likely paddy zone")

        out[key] = {
            "label": rule["label"],
            "score": round(min(100.0, score), 1),
            "reasons": reasons,
        }
    return out
