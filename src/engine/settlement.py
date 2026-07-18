"""Check settled markets, compute PnL, record residuals for calibration."""
import logging
from datetime import date, datetime, timedelta, timezone
from typing import List

from src.forecast import openmeteo, calibration
from src.kalshi.api import KalshiAPI
from src.state.store import StateStore

logger = logging.getLogger(__name__)


def check_settlements(api: KalshiAPI, store: StateStore) -> dict:
    """For each open trade, check if market settled; update PnL + residuals.

    Returns summary dict.
    """
    open_trades = store.get_open_trades()
    settled_count = 0
    wins = 0
    losses = 0
    pnl_total = 0.0

    # Track which (city, target_date) pairs we've already logged residuals for
    residuals_logged: set = set()

    for trade in open_trades:
        ticker = trade["ticker"]
        is_paper = bool(trade["paper"])

        # Determine ground truth for this target_date
        target_date = date.fromisoformat(trade["target_date"])
        city_key = trade["city_key"]

        # For both live and paper, we need the actual high to determine outcome
        actual_high = openmeteo.fetch_actual_high(city_key, target_date)
        if actual_high is None:
            # Can't determine yet — leave it open
            continue

        # Has the contract closed? For live, check via Kalshi API
        if not is_paper:
            try:
                market = api.get_market(ticker)
                status = market.get("status", "")
                if status != "finalized":
                    continue  # still open
            except Exception as e:
                logger.warning("Settlement check failed for %s: %s", ticker, e)
                continue
        else:
            # Paper: use date check — if target_date is past, we can settle
            if target_date >= date.today():
                continue

        # Resolve YES/NO outcome based on actual high
        threshold = trade["threshold_f"]
        direction = trade["direction"]
        if direction == "above":
            yes_won = actual_high > threshold
        else:  # "below"
            yes_won = actual_high <= threshold

        # Did WE win?
        our_side = trade["side"]
        we_won = (yes_won and our_side == "yes") or (not yes_won and our_side == "no")

        # PnL calculation
        entry_price = trade["entry_price"]
        contracts = trade["contracts"]
        if we_won:
            pnl = contracts * (1.0 - entry_price)
            result = "win"
            wins += 1
        else:
            pnl = -contracts * entry_price
            result = "loss"
            losses += 1

        store.update_trade_settlement(trade["id"], result, actual_high, pnl)
        settled_count += 1
        pnl_total += pnl

        logger.info(
            "SETTLED %s: actual=%.1f°F threshold=%.1f°F %s → %s (we:%s) pnl=%+.2f",
            ticker, actual_high, threshold, direction,
            "YES" if yes_won else "NO", our_side,
            pnl,
        )

        # Record residual for calibration (dedup per city+date)
        key = (city_key, target_date)
        if key not in residuals_logged:
            # predicted = ensemble mean from the time of trade. Approximate
            # using model_prob inversion is messy — instead just fetch a
            # fresh prediction and the actual, calibrate against the gap.
            # Since we already traded, just log actual vs ensemble mean NOW
            # (still useful for ongoing bias tracking).
            forecast = openmeteo.fetch_ensemble(
                city_key, target_date, use_cache=False
            )
            if forecast and forecast.num_members > 0:
                predicted = forecast.mean_high
                calibration.record_outcome(
                    store, city_key, target_date, predicted, actual_high,
                )
            residuals_logged.add(key)

    return {
        "settled": settled_count,
        "wins": wins,
        "losses": losses,
        "pnl": pnl_total,
    }
