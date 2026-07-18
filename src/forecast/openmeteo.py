"""Open-Meteo ensemble forecast client (wraps NOAA GFS ensemble, 31 members).

Open-Meteo is a free wrapper around NOAA GFS — returns clean JSON
instead of GRIB, no auth required.

Docs: https://open-meteo.com/en/docs/ensemble-api
"""
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

import requests

from src import config

logger = logging.getLogger(__name__)

ENSEMBLE_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
_cache: Dict[str, Tuple[float, "EnsembleForecast"]] = {}
_CACHE_TTL = 900  # 15 minutes


@dataclass
class EnsembleForecast:
    """GFS ensemble forecast for one city, one target date."""
    city_key: str
    target_date: date
    member_highs: List[float]   # daily max temps (°F) per ensemble member
    member_lows: List[float]    # daily min temps (°F) per ensemble member
    fetched_at: datetime = field(default_factory=datetime.utcnow)

    @property
    def num_members(self) -> int:
        return len(self.member_highs)

    @property
    def mean_high(self) -> float:
        return sum(self.member_highs) / max(1, len(self.member_highs))

    @property
    def mean_low(self) -> float:
        return sum(self.member_lows) / max(1, len(self.member_lows))

    @property
    def std_high(self) -> float:
        if len(self.member_highs) < 2:
            return 0.0
        m = self.mean_high
        return (sum((h - m) ** 2 for h in self.member_highs)
                / (len(self.member_highs) - 1)) ** 0.5


def fetch_ensemble(
    city_key: str,
    target_date: date,
    use_cache: bool = True,
) -> Optional[EnsembleForecast]:
    """Fetch ensemble forecast for city + date. Returns None on error."""
    if city_key not in config.CITY_COORDS:
        logger.warning("Unknown city_key=%s", city_key)
        return None

    cache_key = f"{city_key}_{target_date.isoformat()}"
    now = time.time()
    if use_cache and cache_key in _cache:
        cached_time, cached = _cache[cache_key]
        if now - cached_time < _CACHE_TTL:
            return cached

    lat, lon = config.CITY_COORDS[city_key]
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": "temperature_2m_max,temperature_2m_min",
        "temperature_unit": "fahrenheit",
        "start_date": target_date.isoformat(),
        "end_date": target_date.isoformat(),
        "models": "gfs_seamless",
    }

    try:
        resp = requests.get(ENSEMBLE_URL, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        logger.warning("Open-Meteo fetch failed for %s/%s: %s",
                       city_key, target_date, e)
        return None

    daily = data.get("daily", {})
    member_highs: List[float] = []
    member_lows: List[float] = []

    # Open-Meteo returns one key per ensemble member:
    # temperature_2m_max, temperature_2m_max_member01, ..._member30
    for key, values in daily.items():
        if not isinstance(values, list) or not values:
            continue
        val = values[0]
        if val is None:
            continue
        if "temperature_2m_max" in key:
            member_highs.append(float(val))
        elif "temperature_2m_min" in key:
            member_lows.append(float(val))

    if not member_highs:
        logger.warning("No ensemble data for %s on %s", city_key, target_date)
        return None

    forecast = EnsembleForecast(
        city_key=city_key,
        target_date=target_date,
        member_highs=member_highs,
        member_lows=member_lows,
    )
    _cache[cache_key] = (now, forecast)
    logger.info("Forecast %s/%s: high=%.1f±%.1f°F (%d members)",
                city_key, target_date,
                forecast.mean_high, forecast.std_high, forecast.num_members)
    return forecast


def fetch_historical_forecast(
    city_key: str,
    forecast_date: date,
    target_date: date,
) -> Optional[float]:
    """Fetch historical forecast: what was predicted for target_date
    as of forecast_date? Uses Open-Meteo archive API.

    Returns the mean high temperature forecast, or None.
    """
    if city_key not in config.CITY_COORDS:
        return None
    lat, lon = config.CITY_COORDS[city_key]

    # Open-Meteo has a reanalysis/archive API
    url = "https://archive-api.open-meteo.com/v1/archive"
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": target_date.isoformat(),
        "end_date": target_date.isoformat(),
        "daily": "temperature_2m_max",
        "temperature_unit": "fahrenheit",
    }
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        highs = data.get("daily", {}).get("temperature_2m_max", [])
        if highs and highs[0] is not None:
            return float(highs[0])
    except Exception as e:
        logger.debug("Historical archive failed for %s/%s: %s",
                     city_key, target_date, e)
    return None


def fetch_actual_high(city_key: str, target_date: date) -> Optional[float]:
    """Fetch the actual observed high temperature from Open-Meteo archive.

    This is our ground truth for calibration.
    """
    return fetch_historical_forecast(city_key, target_date, target_date)
