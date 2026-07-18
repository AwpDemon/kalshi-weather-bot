"""Dry-run connectivity test: verify Open-Meteo + Kalshi API access work."""
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src import config
from src.forecast import openmeteo
from src.kalshi.api import KalshiAPI
from src.kalshi.markets import fetch_weather_contracts

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("connectivity")


def test_openmeteo():
    logger.info("=== Open-Meteo Ensemble ===")
    target = date.today() + timedelta(days=1)
    for city in config.CITIES:
        fc = openmeteo.fetch_ensemble(city, target)
        if fc:
            logger.info("  %s %s: high=%.1f°F ±%.1f (%d members)",
                        city, target, fc.mean_high, fc.std_high, fc.num_members)
        else:
            logger.error("  %s: FAILED", city)


def test_openmeteo_archive():
    logger.info("=== Open-Meteo Archive (ground truth) ===")
    target = date.today() - timedelta(days=7)
    for city in config.CITIES:
        actual = openmeteo.fetch_actual_high(city, target)
        if actual is not None:
            logger.info("  %s %s actual high: %.1f°F", city, target, actual)
        else:
            logger.error("  %s: FAILED", city)


def test_kalshi_auth():
    logger.info("=== Kalshi API ===")
    try:
        api = KalshiAPI()
        bal = api.get_balance()
        logger.info("  Balance: $%.2f", bal)
    except Exception as e:
        logger.error("  Balance fetch FAILED: %s", e)
        return None
    return api


def test_kalshi_weather_markets(api):
    if not api:
        return
    logger.info("=== Kalshi Weather Contracts ===")
    contracts = fetch_weather_contracts(api, config.CITIES)
    logger.info("  Found %d contracts", len(contracts))
    for c in contracts[:5]:
        logger.info("    %s: %s %.1f°F on %s (yes_ask=$%.2f)",
                    c.ticker, c.direction, c.threshold_f,
                    c.target_date, c.yes_ask)


if __name__ == "__main__":
    test_openmeteo()
    test_openmeteo_archive()
    api = test_kalshi_auth()
    test_kalshi_weather_markets(api)
    logger.info("=== Done ===")
