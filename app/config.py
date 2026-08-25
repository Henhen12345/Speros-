"""Central configuration for the SoCal spearfishing conditions app."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("SPEROS_DATA_DIR", BASE_DIR / "data"))
DB_PATH = DATA_DIR / "speros.db"
SPOTS_FILE = BASE_DIR / "app" / "seed" / "spots.json"

# Demo/offline mode: synthetic data instead of live feeds (SPEROS_DEMO=1)
DEMO_MODE = os.environ.get("SPEROS_DEMO", "0") == "1"

# Rolling history kept in the database (days)
HISTORY_DAYS = 14

# Morning dive window (local PT hours) used for tide scoring
DIVE_WINDOW_START = 6
DIVE_WINDOW_END = 10

# --- SoCal Bight analysis grid (paddy probability / SST / currents) ---
GRID_LAT_MIN = 32.4
GRID_LAT_MAX = 34.6
GRID_LON_MIN = -120.6
GRID_LON_MAX = -117.0
GRID_STEP = 0.05  # degrees (~5.5 km)

# --- Data sources ---
NOAA_TIDES_URL = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
NDBC_REALTIME_URL = "https://www.ndbc.noaa.gov/data/realtime2/{station}.txt"
OPEN_METEO_MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# ERDDAP griddap endpoints (JSON). MUR SST is the CoastWatch-distributed
# satellite SST product; the HFR dataset is the 6 km US West Coast
# surface-current field from the national HF radar network.
ERDDAP_SST_URL = (
    "https://coastwatch.pfeg.noaa.gov/erddap/griddap/jplMURSST41.json"
)
ERDDAP_HFR_URL = (
    "https://coastwatch.pfeg.noaa.gov/erddap/griddap/ucsdHfrW6.json"
)

# NOAA CO-OPS tide stations used by seeded spots
TIDE_STATIONS = {
    "la_jolla": "9410230",
    "los_angeles": "9410660",
    "santa_barbara": "9411340",
    "newport_bay": "9410580",
}

# NDBC buoys (spec 1b)
BUOYS = {
    "46025": {"name": "Santa Monica Basin", "lat": 33.749, "lon": -119.053},
    "46086": {"name": "San Clemente Basin", "lat": 32.499, "lon": -118.052},
    "46222": {"name": "San Pedro", "lat": 33.618, "lon": -118.317},
    "46219": {"name": "San Nicolas Island", "lat": 33.225, "lon": -119.882},
}

# --- Forum scraping (Layer 1e) ---
# Deliberately OFF by default: it is the lowest-trust, highest-risk signal
# and the module is built to be swappable for manual entry.
SCRAPER_ENABLED = os.environ.get("SPEROS_SCRAPER_ENABLED", "0") == "1"
SCRAPER_USER_AGENT = (
    "SperosPaddyBot/0.1 (polite daily conditions scraper; "
    "contact: set SPEROS_CONTACT env var)"
)
SCRAPER_FORUM_URL = "https://www.bdoutdoors.com/forums/forums/fishing-reports.7/"
SCRAPER_MIN_DELAY_S = 5  # between page fetches

# Report time-decay half-life in hours for paddy scoring — paddies drift
# and dissipate, so a report loses half its weight every 36 h.
REPORT_HALF_LIFE_H = 36.0

# Scoring weights (spec 2a)
CONDITION_WEIGHTS = {
    "swell": 0.30,
    "wind": 0.25,
    "tide": 0.20,
    "water_temp": 0.15,
    "runoff": 0.10,
}

# Paddy-zone blend weights (spec 2c)
PADDY_WEIGHTS = {
    "sst_break": 0.45,
    "convergence": 0.35,
    "reports": 0.20,
}

HTTP_TIMEOUT = 30
