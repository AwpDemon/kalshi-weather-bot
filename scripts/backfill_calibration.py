"""Backfill 2 years of historical forecast-vs-actual data to seed calibration.

Open-Meteo's archive API returns the ACTUAL observed weather. For a clean
bias correction bootstrap we compare that against recent GFS forecasts,
which we don't have historically — so instead we seed with a synthetic
starting bias of 0.0 and let live data accumulate.

Alternative: use Open-Meteo's historical forecast API (if available)
to compare ensemble forecasts vs. actuals on historical dates.
"""
import argparse
import logging
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src import config
from src.forecast import openmeteo, calibration
from src.forecast.bracket_model import bracket_yes_probability
from src.state.store import StateStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("backfill")

# Open-Meteo historical forecast API
# This returns what the GFS forecast said on a past date for that same date.
HIST_FORECAST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"


def fetch_historical_forecast_high(city_key: str, target_date: date) -> float:
    """Use Open-Meteo's historical forecast API to get the GFS forecast
    that was issued for target_date, on the morning of target_date.

    Returns the forecasted high temperature, or None.
    """
    import requests
    if city_key not in config.CITY_COORDS:
        return None
    lat, lon = config.CITY_COORDS[city_key]
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": target_date.isoformat(),
        "end_date": target_date.isoformat(),
        "daily": "temperature_2m_max",
        "temperature_unit": "fahrenheit",
        "models": "gfs_seamless",
    }
    try:
        resp = requests.get(HIST_FORECAST_URL, params=params, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        highs = data.get("daily", {}).get("temperature_2m_max", [])
        if highs and highs[0] is not None:
            return float(highs[0])
    except Exception as e:
        logger.debug("Historical forecast failed for %s/%s: %s",
                     city_key, target_date, e)
    return None


def backfill_city(store: StateStore, city_key: str, days: int):
    """Backfill residuals for city over the past N days."""
    today = date.today()
    start = today - timedelta(days=days)

    inserted = 0
    for offset in range(days):
        d = start + timedelta(days=offset)
        if d >= today:
            break

        # Fetch historical forecast
        predicted = fetch_historical_forecast_high(city_key, d)
        if predicted is None:
            continue

        # Fetch actual observed
        actual = openmeteo.fetch_actual_high(city_key, d)
        if actual is None:
            continue

        calibration.record_outcome(store, city_key, d, predicted, actual)
        inserted += 1
        logger.info(
            "%s %s: predicted=%.1f°F actual=%.1f°F residual=%+.1f°F",
            city_key, d, predicted, actual, actual - predicted,
        )
        time.sleep(0.1)  # rate limit

    logger.info("Backfilled %d residuals for %s", inserted, city_key)
    return inserted


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=730,
                        help="days of history to backfill (default 730 = 2y)")
    parser.add_argument("--cities", type=str, default=",".join(config.CITIES))
    args = parser.parse_args()

    cities = [c.strip() for c in args.cities.split(",") if c.strip()]
    store = StateStore(config.DB_PATH)

    total = 0
    for city in cities:
        logger.info("Backfilling %s for %d days...", city, args.days)
        total += backfill_city(store, city, args.days)

    logger.info("Done. Total residuals: %d", total)

    # Print current calibration
    summary = calibration.get_calibration_summary(store)
    for city, seasons in summary.items():
        logger.info("  %s: %s", city,
                    " ".join(f"{s}={v:+.2f}°F" for s, v in seasons.items()))


if __name__ == "__main__":
    main()
