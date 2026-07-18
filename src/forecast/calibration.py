"""Rolling empirical bias correction — THIS IS THE EDGE.

NOAA GFS ensemble forecasts have known systematic biases:
  - NWS overpredicts highs by 1-2°F on average
  - Bias varies by city (coastal vs continental)
  - Bias varies by season
  - Longer horizons drift more

We track (predicted, actual) pairs per (city, season) bucket
and apply a rolling 90-day mean bias correction to future forecasts.
"""
import logging
from datetime import date, timedelta
from typing import Dict, Optional

from src import config
from src.state.store import StateStore

logger = logging.getLogger(__name__)


def get_season(d: date) -> str:
    """Return season label: 'winter', 'spring', 'summer', 'fall'."""
    m = d.month
    if m in (12, 1, 2):
        return "winter"
    if m in (3, 4, 5):
        return "spring"
    if m in (6, 7, 8):
        return "summer"
    return "fall"


def get_bias_correction(
    store: StateStore,
    city_key: str,
    target_date: date,
    window_days: int = None,
) -> float:
    """Compute rolling mean residual for (city, season) over window.

    residual = actual - predicted
    corrected_forecast = raw_forecast + bias_correction

    Returns 0.0 if insufficient history.
    """
    if window_days is None:
        window_days = config.CALIBRATION_WINDOW_DAYS
    season = get_season(target_date)
    cutoff = target_date - timedelta(days=window_days)

    residuals = store.get_residuals(
        city_key=city_key,
        season=season,
        since=cutoff,
    )
    if not residuals:
        return 0.0

    return sum(residuals) / len(residuals)


def apply_calibration(
    store: StateStore,
    city_key: str,
    target_date: date,
    raw_highs: list,
) -> list:
    """Apply bias correction to each ensemble member."""
    correction = get_bias_correction(store, city_key, target_date)
    return [h + correction for h in raw_highs]


def record_outcome(
    store: StateStore,
    city_key: str,
    target_date: date,
    predicted_high: float,
    actual_high: float,
) -> None:
    """Record a (predicted, actual) pair for calibration updates."""
    residual = actual_high - predicted_high
    season = get_season(target_date)
    store.insert_residual(
        city_key=city_key,
        target_date=target_date,
        season=season,
        predicted=predicted_high,
        actual=actual_high,
        residual=residual,
    )


def get_calibration_summary(store: StateStore) -> Dict[str, Dict[str, float]]:
    """Return current bias corrections by city × season for reporting."""
    summary: Dict[str, Dict[str, float]] = {}
    today = date.today()
    for city in config.CITIES:
        summary[city] = {}
        for season in ("winter", "spring", "summer", "fall"):
            # Fake a date in each season to get correction
            pseudo_date = date(today.year,
                               {"winter": 1, "spring": 4,
                                "summer": 7, "fall": 10}[season],
                               15)
            correction = get_bias_correction(store, city, pseudo_date)
            summary[city][season] = correction
    return summary
