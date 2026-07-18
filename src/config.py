"""Configuration — loaded from .env + defaults."""
import os
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# ── Kalshi ────────────────────────────────────────────────────
KALSHI_API_KEY_ID = os.getenv("KALSHI_API_KEY_ID", "")
KALSHI_PRIVATE_KEY_PATH = os.getenv(
    "KALSHI_PRIVATE_KEY_PATH",
    str(PROJECT_ROOT / "kalshi_private_key.pem"),
)
KALSHI_BASE_URL = os.getenv(
    "KALSHI_BASE_URL",
    "https://api.elections.kalshi.com/trade-api/v2",
)

# ── Bot mode ──────────────────────────────────────────────────
BOT_MODE = os.getenv("BOT_MODE", "paper").lower()  # "paper" or "live"
PAPER_MODE = BOT_MODE == "paper"

# ── Bankroll ──────────────────────────────────────────────────
BANKROLL_FALLBACK = float(os.getenv("BANKROLL", "24.00"))

# ── Cities (start narrow) ─────────────────────────────────────
CITIES = ["nyc", "chicago"]

# Kalshi series tickers per city
CITY_SERIES = {
    "nyc": "KXHIGHNY",
    "chicago": "KXHIGHCHI",
    "miami": "KXHIGHMIA",
    "los_angeles": "KXHIGHLAX",
    "denver": "KXHIGHDEN",
}

# City lat/lon for Open-Meteo
CITY_COORDS = {
    "nyc": (40.7128, -74.0060),
    "chicago": (41.8781, -87.6298),
    "miami": (25.7617, -80.1918),
    "los_angeles": (34.0522, -118.2437),
    "denver": (39.7392, -104.9903),
}

CITY_NAMES = {
    "nyc": "New York",
    "chicago": "Chicago",
    "miami": "Miami",
    "los_angeles": "Los Angeles",
    "denver": "Denver",
}

# ── Risk parameters ($24 bankroll calibration) ───────────────
MAX_TRADE_USD = 2.00            # 8% per trade
MAX_POSITIONS = 4               # simultaneous positions
MIN_EDGE = 0.10                 # 10% probability differential
MIN_CONFIDENCE = 0.55           # loosened for brackets (see NOTE)
PRICE_BAND_MIN = 0.10           # allow mild tails (see NOTE)
PRICE_BAND_MAX = 0.90
# NOTE: Initial design used 0.70 confidence + [0.20, 0.80] price band,
# which filtered out ALL between-brackets (confidence metric = "agreement
# fraction" works for tails but not for middle-of-distribution brackets
# where a 48% model prob can be an HIGH-information prediction with narrow
# ensemble std). Loosened thresholds to get enough Phase 1 validation data.
# Edge filter (>=10%) remains strict — that's what catches noise.
STOP_LOSS_DRAWDOWN = 0.40       # halt at -40% drawdown
KELLY_FRACTION = 0.25           # quarter-Kelly
DEDUP_BY_EVENT = True           # no YES+NO on same event
MIN_DAYS_TO_SETTLE = 1.0        # only trade tomorrow+ (GFS edge fades same-day)

# ── Calibration ──────────────────────────────────────────────
CALIBRATION_WINDOW_DAYS = 90    # rolling window
PROBABILITY_CLIP_MIN = 0.05     # avoid 0/100% extremes
PROBABILITY_CLIP_MAX = 0.95

# ── Operations ───────────────────────────────────────────────
SCAN_INTERVAL_SECONDS = 7200    # 2 hours
ACTIVE_HOURS_UTC = (13, 3)      # 13:00-03:00 UTC (wraps midnight)

# ── Paths ────────────────────────────────────────────────────
DB_PATH = str(PROJECT_ROOT / "data" / "bot.db")
LOG_PATH = str(PROJECT_ROOT / "data" / "bot.log")
REPORTS_DIR = str(PROJECT_ROOT / "reports")
KILL_SWITCH_PATH = str(PROJECT_ROOT / "KILL")
