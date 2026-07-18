"""Kalshi weather market fetcher.

Kalshi returns market data with fields:
  - strike_type: "greater" | "less" | "structured"
  - floor_strike / cap_strike: the threshold (int)
  - yes_ask_dollars / no_ask_dollars: prices as decimal strings
  - status: "active" | "closed" | "settled" etc.
  - event_ticker: e.g. "KXHIGHNY-26APR06"
  - ticker: e.g. "KXHIGHNY-26APR06-T61"

For Phase 1 we only trade single-threshold bets (strike_type=greater/less).
We skip structured brackets because they're less liquid and harder to model.
"""
import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import List, Optional

from src import config
from src.kalshi.api import KalshiAPI

logger = logging.getLogger(__name__)


@dataclass
class WeatherContract:
    """A Kalshi weather contract (single threshold or between bracket)."""
    ticker: str
    event_ticker: str
    city_key: str
    city_name: str
    target_date: date
    threshold_f: float           # for above/below: the threshold; for between: the lower edge
    direction: str               # "above" | "below" | "between"
    yes_ask: float               # 0-1
    yes_bid: float
    no_ask: float
    no_bid: float
    volume: float                # 24h volume
    open_interest: float
    liquidity: float
    status: str
    close_time: Optional[datetime]
    strike_type: str
    threshold_cap_f: Optional[float] = None  # for "between": upper edge

    @property
    def days_to_settle(self) -> float:
        """Approximate days until settlement."""
        now = datetime.now(timezone.utc).date()
        return (self.target_date - now).days + 0.5


def _parse_date_from_event(event_ticker: str) -> Optional[date]:
    """Parse date from event ticker like 'KXHIGHNY-26APR06'."""
    MONTH_ABBR = {
        "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
        "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
    }
    parts = event_ticker.rsplit("-", 1)
    if len(parts) != 2 or len(parts[1]) != 7:
        return None
    datestr = parts[1]
    try:
        yy = int(datestr[0:2])
        mon = MONTH_ABBR.get(datestr[2:5])
        dd = int(datestr[5:7])
        if not mon:
            return None
        return date(2000 + yy, mon, dd)
    except (ValueError, TypeError):
        return None


def _parse_price(val) -> float:
    """Parse a Kalshi price field (string decimal or int cents)."""
    if val is None:
        return 0.0
    if isinstance(val, str):
        try:
            return float(val)
        except ValueError:
            return 0.0
    # Integer cents
    return float(val) / 100.0


def _build_contract_from_market(m: dict, city_key: str, city_name: str) -> Optional[WeatherContract]:
    """Build a WeatherContract from raw Kalshi market dict. Returns None if unsuitable."""
    strike_type = m.get("strike_type", "")
    if strike_type not in ("greater", "less", "between"):
        return None

    threshold_cap_f: Optional[float] = None

    # Determine threshold(s) and direction
    if strike_type == "greater":
        # YES if temp > floor_strike (Kalshi: "62° or above" with floor=61)
        threshold = m.get("floor_strike")
        direction = "above"
    elif strike_type == "less":
        # YES if temp <= cap_strike (Kalshi: "53° or below" with cap=54)
        threshold = m.get("cap_strike")
        if threshold is None:
            threshold = m.get("floor_strike")
        direction = "below"
    else:  # "between"
        # YES if floor <= temp <= cap (Kalshi: "58° to 59°" with floor=58, cap=59)
        threshold = m.get("floor_strike")
        threshold_cap_f = m.get("cap_strike")
        if threshold is None or threshold_cap_f is None:
            return None
        threshold_cap_f = float(threshold_cap_f)
        direction = "between"

    if threshold is None:
        return None
    threshold_f = float(threshold)

    # Parse event date
    event_ticker = m.get("event_ticker", "")
    target_date = _parse_date_from_event(event_ticker)
    if not target_date:
        return None
    if target_date < date.today():
        return None

    # Prices (stored as string decimals in *_dollars fields)
    yes_ask = _parse_price(m.get("yes_ask_dollars"))
    yes_bid = _parse_price(m.get("yes_bid_dollars"))
    no_ask = _parse_price(m.get("no_ask_dollars"))
    no_bid = _parse_price(m.get("no_bid_dollars"))

    # Fall back to last_price if book is empty
    if yes_ask <= 0:
        last = _parse_price(m.get("last_price_dollars"))
        if 0 < last < 1:
            yes_ask = last
            no_ask = 1.0 - last

    # Must have a usable price
    if yes_ask <= 0 or yes_ask >= 1:
        return None

    # Parse volume (may be float string or int)
    def _parse_num(v):
        if v is None:
            return 0.0
        if isinstance(v, str):
            try:
                return float(v)
            except ValueError:
                return 0.0
        return float(v)

    volume = _parse_num(m.get("volume_24h_fp") or m.get("volume_fp") or m.get("volume"))
    open_interest = _parse_num(m.get("open_interest_fp") or m.get("open_interest"))
    liquidity = _parse_num(m.get("liquidity_dollars") or m.get("liquidity"))

    close_time = None
    if m.get("close_time"):
        try:
            close_time = datetime.fromisoformat(
                m["close_time"].replace("Z", "+00:00")
            )
        except (ValueError, TypeError):
            pass

    return WeatherContract(
        ticker=m.get("ticker", ""),
        event_ticker=event_ticker,
        city_key=city_key,
        city_name=city_name,
        target_date=target_date,
        threshold_f=threshold_f,
        direction=direction,
        yes_ask=yes_ask,
        yes_bid=yes_bid,
        no_ask=no_ask,
        no_bid=no_bid,
        volume=volume,
        open_interest=open_interest,
        liquidity=liquidity,
        status=m.get("status", ""),
        close_time=close_time,
        strike_type=strike_type,
        threshold_cap_f=threshold_cap_f,
    )


def fetch_weather_contracts(
    api: KalshiAPI,
    cities: Optional[List[str]] = None,
) -> List[WeatherContract]:
    """Fetch all active weather single-threshold contracts for configured cities."""
    if cities is None:
        cities = config.CITIES

    contracts: List[WeatherContract] = []

    for city_key in cities:
        series = config.CITY_SERIES.get(city_key)
        if not series:
            logger.warning("No series for city_key=%s", city_key)
            continue
        city_name = config.CITY_NAMES.get(city_key, city_key)

        cursor = None
        total_for_city = 0
        while True:
            try:
                params = {
                    "series_ticker": series,
                    "limit": 200,
                }
                if cursor:
                    params["cursor"] = cursor
                data = api.get_markets(**params)
            except Exception as e:
                logger.warning("Markets fetch failed for %s: %s", city_key, e)
                break

            raw = data.get("markets", []) or []
            for m in raw:
                if m.get("status") != "active":
                    continue
                contract = _build_contract_from_market(m, city_key, city_name)
                if contract:
                    contracts.append(contract)
                    total_for_city += 1

            cursor = data.get("cursor")
            if not cursor or not raw:
                break

        logger.info("Fetched %d active contracts for %s (%s)",
                    total_for_city, city_key, series)

    logger.info("Total: %d weather contracts across %d cities",
                len(contracts), len(cities))
    return contracts
