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
