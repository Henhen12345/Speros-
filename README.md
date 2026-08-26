# Speros — SoCal Spearfishing Conditions & Paddy Tracker

A daily-refresh web app for Southern California spearfishing:

1. **Scores dive spots** by conditions (tide, swell, wind, water temp, runoff/visibility proxy)
2. **Estimates likely species** per spot (calico, yellowtail, white seabass, halibut, sheephead, dorado, bonito) from season + water temp + structure rules
3. **Finds kelp paddies in satellite imagery** and drifts them forward with
   current, wind and tide to where they probably are *now*
4. **Highlights probable kelp-paddy zones** from SST breaks + current
   convergence + satellite detections + community reports
5. Presents it all on a **map dashboard**, refreshed each morning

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
pip install -r requirements-dev.txt   # test-only deps (starlette's TestClient)
python -m unittest tests.test_smoke -v
```

Plus the browser/server scoring parity check (needs Node + Playwright, and
`dist/` being served):

```bash
node scripts/check_parity.mjs http://localhost:8000
```

## The dashboard

Map-first, mobile-friendly, dark by default (you open this before dawn) with a
light theme for reading the phone in full sun.

- **Real basemaps** — satellite imagery, a bathymetry chart (depth contours,
  the one basemap that tells a diver something), streets, or dark. Esri and
  OSM rather than Google, whose tiles are not licensed for use outside the
  Google Maps API.
- **Score markers** — every spot prints its 0–100 conditions score right on the
  pin, sized by score. Click for the full breakdown.
- **Species mix on every spot** — a composition bar showing what share of the
  likely encounter each species makes up ("23% calico, 18% yellowtail…"),
  with the raw likelihood scores and their reasoning underneath. Colors are
  bound to the species, so they stay put as you move between spots.
- **Kelp paddies, drifted to now** — each satellite detection draws a hollow
  ring where the satellite saw it, a dashed track for the modelled drift, a
  filled mark at the estimated current position, and a circle for the search
  radius. Click one for the full drift solution.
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
  scale legend. Rendered as a smooth continuous field (a Mercator-correct
  canvas overlay), not per-cell squares, and cut off at the real coastline.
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

## Putting it on your phone

Speros recomputes once a morning and is read-only after that, so it does not
need a running server: every endpoint's response can be a file on a CDN.
`scripts/build_static.py` bakes the whole app into `dist/` — about 240 KB of
JSON plus the shell.

```bash
python -m app.pipeline                       # or --demo for synthetic data
python -m scripts.build_static --out dist
cd dist && python -m http.server 8000        # try it locally
```

In the static build the two dynamic endpoints move to the device:
tap-anywhere scoring runs in the browser against the same baked grids and
the exported species rules, and a community report is saved on the device
only (there is no server to send it to, and the UI says so).

Two implementations of one rule set can drift, so `scripts/check_parity.mjs`
scores 756 combinations of month, temperature, structure and paddy score in
both and asserts they agree to the digit. They currently match exactly on
all 5,292 values.

It is also a PWA — add it to your home screen and it opens full-screen and
works offline with the last data it saw, which is the state you are in at a
ramp before dawn.

### Deploying

**GitHub Pages** — `.github/workflows/daily.yml` is committed and ready. It
runs the tests, runs the pipeline, builds the site and deploys, every
morning at 05:00 PT plus on every push. One setting has to be flipped by
hand once: **Settings → Pages → Source → GitHub Actions**. After that the
site lives at `https://<user>.github.io/<repo>/`.

**Vercel** — `vercel.json` is committed. Import the repo at
vercel.com/new; it will pick up the build command and output directory.
Vercel's cron needs a Pro plan, so leave the daily rebuild to the GitHub
Actions workflow (it can call a Vercel deploy hook).

**Netlify** — `netlify.toml` is committed. Import the repo at
app.netlify.com/start. Same note on scheduling: drive the daily rebuild
from GitHub Actions via a build hook.

> **A published site is public.** Anyone with the URL can read your spot
> list, and on a public repo `app/seed/spots.json` is readable anyway. If
> that matters, either trim the seeded spots to ones you do not mind
> sharing, make the repo private (Pages from a private repo still serves
> publicly unless you are on Enterprise), or use Netlify/Vercel password
> protection on a paid plan.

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
| Kelp canopy | Sentinel-2 L2A via Earth Search STAC (free, no key); NDVI over water | `app/ingest/kelp.py` |
| Community reports | Manual entry (default) or optional polite Bloodydecks scraper | `app/ingest/forum.py` |
| Coastline | Natural Earth 1:10m, clipped and shipped locally | `app/geo.py` |

### Scoring

- **Conditions (0–100 per spot):** swell 30% · wind 25% · tide 20% · water temp
  15% · runoff 10%. Missing feeds renormalize instead of zeroing a spot.
  Plain-language summary included ("Small swell, light wind, moving tide. Solid morning — go.").
- **Species:** rule tables in `app/scoring/species.py` — season windows, temp
  bands, structure affinities; pelagics get a boost near paddy-probability
  zones. Tune the tables to taste; the pipeline applies them to live data.
- **Paddy grid:** per 0.05° cell, SST-break 0.30 + convergence 0.25 +
  drifted satellite detections 0.30 + time-decayed report density 0.15.
  A detection spreads over its own drift uncertainty, so a fresh one is a
  tight confident blob and a two-day-old one is a wide weak smear.
  Rendered as a probability field, not pins.

### Finding kelp paddies in satellite imagery

Surface kelp is one of the few things you can see directly from orbit: the
canopy floats and reflects strongly in the near infrared, so a plain NDVI
over water separates it from sea almost trivially. `app/ingest/kelp.py`
searches the Earth Search STAC API for recent low-cloud Sentinel-2 scenes,
reads the red and NIR bands as decimated COG overviews (a few MB, not a few
GB), thresholds NDVI over water, rejects glint and cloud, and labels the
connected components into discrete paddies with a centroid, an area and the
overpass time.

Enable it with `SPEROS_KELP_ENABLED=1` (needs numpy + rasterio).

### Drifting a paddy to now

A detection is a sighting with a timestamp, and kelp moves — so a raw
detection is close to useless by the time you read it. `app/scoring/drift.py`
integrates it forward:

| Term | Model |
|---|---|
| Surface current | HF-radar field, sampled along the track — the dominant term |
| Wind leeway | 1.2% of wind speed, deflected 10° right of downwind (a paddy floats mostly submerged, so it takes little wind) |
| Stokes drift | a further 1% of wind speed |
| Tide | from the rate of change of the tide curve, oscillating along the local flood/ebb axis; mostly cancels over a cycle but moves the mat *within* one |

RK4 integration at 20-minute steps, from the overpass to now, then a further
six hours ahead for planning. Uncertainty grows with elapsed time from
current-field error and leeway spread, so the output is always a **search
circle, not a pin** — a fresh detection lands inside ±1.5 km, a two-day-old
one inside ±11 km.

### Keeping everything off dry land

The analysis grid is a lat-lon box, so about a third of its cells fall on
land. `app/geo.py` carries the clipped Natural Earth coastline and masks
every grid product before storage, `/api/predict` refuses taps on land, and
the map masks the overlay a second time at *render* resolution — the
0.05° grid is coarser than Catalina's isthmus, so grid-level masking alone
paints straight across it. A test asserts no seeded spot sits on land or on
the beach.

### Storage

SQLite (`data/speros.db`), rolling 14-day history: `spots`,
`daily_conditions`, `species_scores`, `forum_reports`, `sst_grid`,
`current_grid`, `paddy_grid`.

### API

- `GET /api/spots` — all spots + today's scores
- `GET /api/spots/{id}` — component breakdown, species likelihoods, tides, 14-day trend
- `GET /api/predict?lat=&lon=` — score an arbitrary patch of water: paddy odds
  and their drivers, SST, current, and ranked species likelihood
- `GET /api/paddies` — satellite kelp detections with their drift solutions
- `GET /api/coastline` — land rings, for client-side overlay masking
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

- Satellite kelp detection only sees the water on days with a recent,
  low-cloud overpass. Sentinel-2 revisits every ~5 days; marine layer is
  common in the mornings. No detection does not mean no kelp.
- Drift is a model, not a track. It assumes the mat stays intact and that the
  current near it resembles the last HF-radar analysis. Both assumptions get
  weaker with age, which is what the growing search radius represents.
- NDVI over water also likes boat wakes, sun glint and dense surface algae.
  Glint and cloud are filtered, but treat a lone detection as a lead.
- The paddy-probability field is still inference — the heatmap and the
  detections are different things and are drawn differently on purpose.
- MUR SST lags ~1 day; HFR coverage has gaps far offshore (weights renormalize).
- Visibility is a proxy from swell/wind/runoff, not a measurement.
- Seeded spots include MPA warnings in their notes, but **you** are
  responsible for checking current MPA boundaries and regulations.
- Leaflet is vendored in `frontend/vendor/` rather than loaded from a CDN, so
  the app still opens on a dock with one bar of signal. Basemap tiles do need
  the network; without them you keep the markers, overlays and every panel —
  just no coastline underneath.
