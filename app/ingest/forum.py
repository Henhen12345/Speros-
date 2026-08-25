"""Community report ingestion (Layer 1e) — isolated and swappable.

Two paths feed the same `forum_reports` table:

1. Manual entry (always available, via POST /api/reports) — the safe default.
2. A polite scraper for the Bloodydecks fishing-reports forum, OFF unless
   SPEROS_SCRAPER_ENABLED=1. It honors robots.txt, identifies itself in the
   user-agent, fetches once per daily run with delays, and is written so it
   can be deleted without touching the rest of the pipeline. Scraped text is
   treated as *unverified* — it is the lowest-weighted paddy signal.

Keyword extraction is a curated list, not heavy NLP — it covers the
vocabulary these reports actually use.
"""
import json
import logging
import re
import time
import urllib.robotparser
from datetime import datetime, timezone
from typing import Optional

import requests

from .. import config

log = logging.getLogger(__name__)

SPECIES_KEYWORDS = {
    "yellowtail": ["yellowtail", "yt", "tails", "forktail", "mossback"],
    "dorado": ["dorado", "mahi", "dodo"],
    "calico_bass": ["calico", "kelp bass", "checkerboard"],
    "white_seabass": ["white seabass", "wsb", "ghost", "croaker"],
    "halibut": ["halibut", "flattie", "flatty"],
    "sheephead": ["sheephead", "goat"],
    "bonito": ["bonito", "boneheads", "bonita"],
    "bluefin": ["bluefin", "bft"],
}

# place name -> (lat, lon) rough centroid for gridding reports
PLACE_KEYWORDS = {
    "catalina": (33.38, -118.42),
    "san clemente island": (32.90, -118.50),
    "sci": (32.90, -118.50),
    "coronado islands": (32.42, -117.25),
    "la jolla": (32.85, -117.28),
    "point loma": (32.67, -117.26),
    "mission bay": (32.76, -117.25),
    "oceanside": (33.19, -117.42),
    "dana point": (33.45, -117.72),
    "newport": (33.58, -117.90),
    "huntington": (33.63, -118.02),
    "long beach": (33.72, -118.18),
    "san pedro": (33.70, -118.28),
    "palos verdes": (33.74, -118.42),
    "redondo": (33.82, -118.42),
    "santa monica": (33.95, -118.55),
    "malibu": (33.99, -118.75),
    "14 mile bank": (33.47, -118.03),
    "209": (33.55, -118.30),
    "277": (33.35, -117.85),
    "izors": (33.65, -118.25),
    "horseshoe": (33.64, -118.25),
    "santa barbara island": (33.47, -119.04),
    "san nicolas": (33.24, -119.50),
    "cortes bank": (32.45, -119.15),
    "tanner bank": (32.70, -119.13),
    "9 mile bank": (32.62, -117.42),
    "43 fathom": (33.00, -117.55),
}

PADDY_PATTERNS = re.compile(
    r"\bpadd(y|ies)\b|\bkelp\s+(paddy|patch|patties)\b|\bfloating\s+kelp\b",
    re.IGNORECASE,
)


def extract_signals(text: str) -> dict:
    """Pull species, places, and paddy mentions out of free text."""
    low = text.lower()
    species = [
        name for name, kws in SPECIES_KEYWORDS.items()
        if any(re.search(rf"\b{re.escape(kw)}\b", low) for kw in kws)
    ]
    places, latlon = [], None
    for place, coords in PLACE_KEYWORDS.items():
        if place in low:
            places.append(place)
            if latlon is None:
                latlon = coords
    return {
        "species": species,
        "places": places,
        "lat": latlon[0] if latlon else None,
        "lon": latlon[1] if latlon else None,
        "mentions_paddy": bool(PADDY_PATTERNS.search(low)),
    }


def add_report(conn, text: str, source: str = "manual",
               url: Optional[str] = None,
               posted_at: Optional[str] = None,
               lat: Optional[float] = None,
               lon: Optional[float] = None) -> int:
    """Insert a report row, running keyword extraction. Returns row id."""
    sig = extract_signals(text)
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """INSERT INTO forum_reports
           (source, url, posted_at, fetched_at, text, species, places,
            lat, lon, mentions_paddy)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            source, url, posted_at or now, now, text[:4000],
            json.dumps(sig["species"]), json.dumps(sig["places"]),
            lat if lat is not None else sig["lat"],
            lon if lon is not None else sig["lon"],
            int(sig["mentions_paddy"]),
        ),
    )
    conn.commit()
    return cur.lastrowid


def _robots_allow(url: str) -> bool:
    from urllib.parse import urlparse
    parts = urlparse(url)
    rp = urllib.robotparser.RobotFileParser()
    rp.set_url(f"{parts.scheme}://{parts.netloc}/robots.txt")
    try:
        rp.read()
    except Exception:  # noqa: BLE001 - can't verify => don't scrape
        return False
    return rp.can_fetch(config.SCRAPER_USER_AGENT, url)


def scrape_forum(conn, max_threads: int = 10) -> int:
    """Once-daily polite scrape of the BD fishing-reports index page.

    Only ingests thread titles/snippets that mention a paddy/pelagic keyword
    AND a known place. Returns count of new reports; 0 when disabled or
    disallowed.
    """
    if not config.SCRAPER_ENABLED:
        log.info("scraper disabled (SPEROS_SCRAPER_ENABLED != 1)")
        return 0
    if not _robots_allow(config.SCRAPER_FORUM_URL):
        log.warning("robots.txt disallows scraping — skipping")
        return 0
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        log.warning("beautifulsoup4 not installed — skipping scrape")
        return 0

    headers = {"User-Agent": config.SCRAPER_USER_AGENT}
    try:
        r = requests.get(config.SCRAPER_FORUM_URL, headers=headers,
                         timeout=config.HTTP_TIMEOUT)
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001
        log.warning("forum fetch failed: %s", e)
        return 0

    soup = BeautifulSoup(r.text, "html.parser")
    added = 0
    seen_urls = {row["url"] for row in
                 conn.execute("SELECT url FROM forum_reports WHERE url IS NOT NULL")}
    # XenForo thread links; structure may change — fail soft, never hard.
    for a in soup.select("a[href*='/threads/']")[: max_threads * 3]:
        title = a.get_text(" ", strip=True)
        href = a.get("href", "")
        if not title or len(title) < 15:
            continue
        full_url = requests.compat.urljoin(config.SCRAPER_FORUM_URL, href)
        if full_url in seen_urls:
            continue
        sig = extract_signals(title)
        interesting = sig["mentions_paddy"] or (
            sig["species"] and sig["places"])
        if not interesting:
            continue
        add_report(conn, title, source="bloodydecks", url=full_url)
        seen_urls.add(full_url)
        added += 1
        if added >= max_threads:
            break
        time.sleep(config.SCRAPER_MIN_DELAY_S)
    log.info("scraper added %d reports", added)
    return added
