# Speros — SoCal Spearfishing Conditions & Paddy Tracker

A daily-refresh web app for Southern California spearfishing:

1. **Scores dive spots** by conditions (tide, swell, wind, water temp, runoff/visibility proxy)
2. **Estimates likely species** per spot (calico, yellowtail, white seabass, halibut, sheephead, dorado, bonito) from season + water temp + structure rules
3. **Highlights probable kelp-paddy zones** from SST breaks + HF-radar current convergence + community reports
4. Presents it all on a **map dashboard**, refreshed each morning

> This is a probability/inference tool, not a certainty tool. Visibility is
> estimated, not measured; paddy zones are inferred, never observed.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Run the daily ingest + scoring pipeline once (hits free NOAA/Open-Meteo APIs)
python -m app.pipeline
# ...or try it instantly with realistic synthetic data (no network needed):
SPEROS_DEMO=1 python -m app.pipeline

# Serve API + map dashboard
uvicorn app.api:app --host 0.0.0.0 --port 8000
# open http://localhost:8000
```

Schedule the morning refresh (5am PT):

```cron
CRON_TZ=America/Los_Angeles
0 5 * * * /path/to/Speros-/scripts/run_daily.sh >> /var/log/speros.log 2>&1
```

Run the offline test suite (no network needed):

```bash
python -m unittest tests.test_smoke -v
```

## The dashboard

Map-first, mobile-friendly, dark by default (you open this before dawn) with a
light theme for reading the phone in full sun.

- **Score markers** — every spot prints its 0–100 conditions score right on the
  pin, sized by score. Click for the full breakdown.
- **Tap any water to scout it** — click anywhere in the Bight and the panel
  answers *what's likely swimming here*: paddy probability with its three
  drivers, sea temp, current, and every species ranked with its reasoning.
  Points near a saved spot inherit that spot's structure; open water is scored
  as open water.
- **Color spots by species** — switch the markers from conditions to any one
  species' likelihood and the whole map re-reads as "where are the yellowtail
  today".
- **Overlays** — paddy-probability zones or a sea-temperature field that
  auto-scales to the day's own range so the breaks actually show, each with a
  scale legend.
- **Per-spot detail** — weighted component bars, a wind/swell compass drawn
  against the coastline the spot faces, species likelihoods with reasons,
  today's tide curve with the dive window shaded and *now* marked, and a
  14-day score trend.
- **Sun & moon strip** — civil first light, sunrise/sunset, moon phase, and
  whether you're on spring or neap tides.
- **Community reports** — add what you saw in one box; species and place names
  are extracted automatically and pinned to the map.
- Filters (region, minimum score, search), a table view of every score, `/` to
  search, `Esc` to go back.

### Visual system

Chart and map colors were run through a validator rather than picked by eye,
against this app's own surfaces. Two results shaped the UI:

- The green/red "go vs skip" pair measures **ΔE 4.1 under deuteranopia** — a
  large share of divers cannot separate those two by hue. So the score is
  never encoded by color alone: every marker prints its number, every verdict
  ships the word (`GO` / `MARGINAL` / `SKIP`) and a glyph, and there's a
  **CVD-safe mode** that swaps the scale for a validated single-hue blue ramp.
- A four-band scale failed the normal-vision floor (amber vs salmon at ΔE
  13.6), so the scale is three bands.

Paddy probability uses a validated one-hue amber ramp; sea temperature uses a
cool→warm heat ramp and always ships its scale legend.

## Architecture

```
[Data Ingest] → [Scoring Engine] → [SQLite] → [FastAPI] → [Leaflet dashboard]
```

Daily batch (not streaming) — matches the morning-planning use case and keeps
API usage polite and free.

### Data sources (all free)

| Layer | Source | Module |
|---|---|---|
| Tides | NOAA CO-OPS predictions (La Jolla, LA, Santa Barbara, Newport Bay) | `app/ingest/tides.py` |
| Swell / wind / water temp | NDBC buoys 46025, 46086, 46222, 46219; Open-Meteo Marine as fallback | `app/ingest/buoys.py`, `marine_weather.py` |
| Rain → runoff | Open-Meteo, trailing 72 h precipitation per spot | `app/ingest/marine_weather.py` |
| SST + temp breaks | MUR SST via NOAA CoastWatch ERDDAP, gradient magnitude per 0.05° cell | `app/ingest/sst.py` |
| Surface currents → convergence | 6 km US West Coast HF radar via ERDDAP, divergence field | `app/ingest/currents.py` |
| Community reports | Manual entry (default) or optional polite Bloodydecks scraper | `app/ingest/forum.py` |

### Scoring

- **Conditions (0–100 per spot):** swell 30% · wind 25% · tide 20% · water temp
  15% · runoff 10%. Missing feeds renormalize instead of zeroing a spot.
  Plain-language summary included ("Small swell, light wind, moving tide. Solid morning — go.").
- **Species:** rule tables in `app/scoring/species.py` — season windows, temp
  bands, structure affinities; pelagics get a boost near paddy-probability
  zones. Tune the tables to taste; the pipeline applies them to live data.
- **Paddy grid:** per 0.05° cell, SST-break 0.45 + convergence 0.35 +
  time-decayed report density 0.20 (36 h half-life — a 5-day-old report
  barely counts). Rendered as a probability heatmap, not pins.

### Storage

SQLite (`data/speros.db`), rolling 14-day history: `spots`,
`daily_conditions`, `species_scores`, `forum_reports`, `sst_grid`,
`current_grid`, `paddy_grid`.

### API

- `GET /api/spots` — all spots + today's scores
- `GET /api/spots/{id}` — component breakdown, species likelihoods, tides, 14-day trend
- `GET /api/predict?lat=&lon=` — score an arbitrary patch of water: paddy odds
  and their drivers, SST, current, and ranked species likelihood
- `GET /api/context` — first light, sunrise/sunset, moon phase, spring vs neap
- `GET /api/paddy-heatmap` — paddy-probability cells
- `GET /api/sst-heatmap` — raw SST field
- `GET /api/reports` / `POST /api/reports` — community reports (manual entry works out of the box)
- `POST /api/refresh` — run the pipeline on demand

## Forum scraper — off by default

The Bloodydecks scraper sits in `app/ingest/forum.py` as an isolated,
deletable module. It is **disabled unless** `SPEROS_SCRAPER_ENABLED=1`.
When enabled it checks `robots.txt`, identifies itself in the user-agent,
runs once per daily batch with delays between fetches, and only skims the
report-index page for paddy/pelagic mentions. Scraped text is stored as
*unverified* and is the lowest-weighted paddy signal. Manual entry via
`POST /api/reports` feeds the exact same table, so the scraper can be
removed without touching anything else. Respect the site's ToS — if in
doubt, leave it off and type in what you read.

## Known limitations

- No public feed gives live paddy locations — the heatmap is inference.
- MUR SST lags ~1 day; HFR coverage has gaps far offshore (weights renormalize).
- Visibility is a proxy from swell/wind/runoff, not a measurement.
- Seeded spots include MPA warnings in their notes, but **you** are
  responsible for checking current MPA boundaries and regulations.
- Leaflet is vendored in `frontend/vendor/` rather than loaded from a CDN, so
  the app still opens on a dock with one bar of signal. Basemap tiles do need
  the network; without them you keep the markers, overlays and every panel —
  just no coastline underneath.
