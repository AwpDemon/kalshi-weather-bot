"""Edge computation: compare model probability to market price, filter."""
import logging
from dataclasses import dataclass
from typing import Optional

from src import config
from src.kalshi.markets import WeatherContract

logger = logging.getLogger(__name__)


@dataclass
class EdgeSignal:
    """A trade signal with edge/confidence metadata."""
    contract: WeatherContract
    model_prob: float          # our estimate YES resolves
    market_prob: float         # market's implied YES prob (yes_ask)
    edge: float                # model_prob - market_prob (can be negative)
    confidence: float          # ensemble agreement
    side: str                  # "yes" or "no"
    entry_price: float         # price to pay for our side
    passes: bool
    reason: str


def compute_edge(
    contract: WeatherContract,
    model_prob: float,
    confidence: float,
    thresholds: Optional[dict] = None,
) -> EdgeSignal:
    """Compute edge and determine trade decision.

    If model_prob > market yes_ask → buy YES
    If model_prob < market no_ask inverse → buy NO

    Args:
        thresholds: optional dict with MIN_EDGE / MIN_CONFIDENCE overrides.
                    If None, config defaults are used.
    """
    # Market implied prob from ask (cost to buy YES)
    market_prob = contract.yes_ask

    # Raw edge vs YES
    yes_edge = model_prob - contract.yes_ask
    # Equivalent NO edge: our NO prob vs no_ask
    no_prob = 1.0 - model_prob
    no_edge = no_prob - contract.no_ask

    # Pick the better side
    if yes_edge >= no_edge:
        side = "yes"
        edge = yes_edge
        entry_price = contract.yes_ask
    else:
        side = "no"
        edge = no_edge
        entry_price = contract.no_ask

    passes, reason = _check_filters(contract, edge, confidence, entry_price, thresholds)

    return EdgeSignal(
        contract=contract,
        model_prob=model_prob,
        market_prob=market_prob,
        edge=edge,
        confidence=confidence,
        side=side,
        entry_price=entry_price,
        passes=passes,
        reason=reason,
    )


def _check_filters(
    contract: WeatherContract,
    edge: float,
    confidence: float,
    entry_price: float,
    thresholds: Optional[dict] = None,
) -> tuple:
    """Run all filters. Returns (passes, reason).

    Args:
        thresholds: optional dict with MIN_EDGE / MIN_CONFIDENCE overrides.
                    Keys: MIN_EDGE, MIN_CONFIDENCE. Falls back to config values.
    """
    min_edge = (
        thresholds["MIN_EDGE"]
        if thresholds and "MIN_EDGE" in thresholds
        else config.MIN_EDGE
    )
    min_confidence = (
        thresholds["MIN_CONFIDENCE"]
        if thresholds and "MIN_CONFIDENCE" in thresholds
        else config.MIN_CONFIDENCE
    )
    if edge + 1e-9 < min_edge:
        return False, f"edge {edge:.1%} < {min_edge:.0%}"
    if confidence < min_confidence:
        return False, f"confidence {confidence:.0%} < {min_confidence:.0%}"
    if entry_price < config.PRICE_BAND_MIN or entry_price > config.PRICE_BAND_MAX:
        return False, f"price {entry_price:.2f} outside [{config.PRICE_BAND_MIN}, {config.PRICE_BAND_MAX}]"
    if contract.days_to_settle < config.MIN_DAYS_TO_SETTLE:
        return False, f"only {contract.days_to_settle:.1f}d to settle"
    return True, "OK"
