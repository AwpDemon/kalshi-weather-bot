"""Main trading loop — scan, forecast, edge-check, risk-gate, execute."""
import logging
import os
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

from src import config
from src.engine import settlement
from src.engine.autotune import get_tuned_thresholds, update_tuning, should_pause_trading
from src.engine.edge import compute_edge
from src.engine.executor import execute_trade
from src.engine.risk import size_position, check_stop_loss
from src.forecast import openmeteo, calibration
from src.forecast.bracket_model import (
    bracket_yes_probability, ensemble_confidence,
)
from src.kalshi.api import KalshiAPI
from src.kalshi.markets import fetch_weather_contracts
from src.state.store import StateStore

# ── Logging ──────────────────────────────────────────────────
os.makedirs(os.path.dirname(config.LOG_PATH), exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(config.LOG_PATH, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("main")


def kill_switch_active() -> bool:
    return Path(config.KILL_SWITCH_PATH).exists()


def get_bankroll(api: KalshiAPI) -> float:
    """Prefer live API balance, fall back to config."""
    try:
        return api.get_balance()
    except Exception as e:
        logger.warning("Balance fetch failed, using fallback: %s", e)
        return config.BANKROLL_FALLBACK


def run_scan(api: KalshiAPI, store: StateStore) -> dict:
    """Execute one full scan cycle."""
    logger.info("=" * 60)
    logger.info("SCAN @ %s", datetime.now(timezone.utc).isoformat())
    logger.info("Mode: %s", "PAPER" if config.PAPER_MODE else "LIVE")

    # Kill switch
    if kill_switch_active():
        logger.warning("KILL switch active, exiting scan")
        return {"halted": True, "reason": "kill_switch"}

    # Autotune: check pause before doing anything else
    paused, pause_reason = should_pause_trading(store)
    if paused:
        logger.warning("AUTOTUNE PAUSE: %s", pause_reason)
        return {"halted": True, "reason": "autotune_pause", "detail": pause_reason}

    # Check settlements first (updates calibration too)
    settle_summary = settlement.check_settlements(api, store)
    if settle_summary["settled"] > 0:
        logger.info(
            "Settled %d trades: %d wins, %d losses, pnl=$%+.2f",
            settle_summary["settled"],
            settle_summary["wins"],
            settle_summary["losses"],
            settle_summary["pnl"],
        )

    # Bankroll + stop-loss check
    bankroll = get_bankroll(api)
    initial = config.BANKROLL_FALLBACK
    logger.info("Bankroll: $%.2f (start=$%.2f)", bankroll, initial)

    if check_stop_loss(initial, bankroll):
        logger.error("STOP LOSS: bankroll $%.2f below %.0f%% of $%.2f — halting",
                     bankroll, (1 - config.STOP_LOSS_DRAWDOWN) * 100, initial)
        return {"halted": True, "reason": "stop_loss"}

    # Fetch Kalshi weather contracts
    contracts = fetch_weather_contracts(api, config.CITIES)
    if not contracts:
        logger.warning("No contracts returned — skipping scan")
        store.log_scan(0, 0, 0, 0, "no contracts")
        return {"scanned": 0}

    # Dedup against existing positions
    active_events = store.get_active_event_tickers()

    # Fetch autotuned thresholds once per scan
    thresholds = get_tuned_thresholds(store)
    logger.info(
        "Autotune thresholds: MIN_EDGE=%.3f (cfg=%.3f), MIN_CONFIDENCE=%.3f (cfg=%.3f)",
        thresholds["MIN_EDGE"], config.MIN_EDGE,
        thresholds["MIN_CONFIDENCE"], config.MIN_CONFIDENCE,
    )

    # Group contracts by (city, target_date) for ensemble fetching
    forecasts_needed = {(c.city_key, c.target_date) for c in contracts}
    forecast_cache = {}
    for city_key, target_date in forecasts_needed:
        fc = openmeteo.fetch_ensemble(city_key, target_date)
        if fc:
            forecast_cache[(city_key, target_date)] = fc

    # Process each contract
    signals = []
    filtered = 0
    placed = 0
    open_positions = store.count_open_positions()

    for contract in contracts:
        # Event-level dedup
        if config.DEDUP_BY_EVENT and contract.event_ticker in active_events:
            continue

        fc = forecast_cache.get((contract.city_key, contract.target_date))
        if not fc:
            continue

        # Apply calibration
        calibrated_highs = calibration.apply_calibration(
            store, contract.city_key, contract.target_date, fc.member_highs,
        )

        # Compute model probability + confidence
        model_prob = bracket_yes_probability(
            calibrated_highs, contract.threshold_f, contract.direction,
            threshold_cap_f=contract.threshold_cap_f,
        )
        confidence = ensemble_confidence(
            calibrated_highs, contract.threshold_f, contract.direction,
            threshold_cap_f=contract.threshold_cap_f,
        )

        signal = compute_edge(contract, model_prob, confidence, thresholds=thresholds)
        signals.append(signal)

        if not signal.passes:
            filtered += 1
            continue

        # Risk gate + sizing
        sizing = size_position(signal, bankroll, open_positions)
        if sizing.contracts == 0:
            logger.info(
                "SKIP %s: edge=%+.1f%% conf=%.0f%% size=0 (%s)",
                contract.ticker, signal.edge * 100,
                signal.confidence * 100, sizing.reason,
            )
            continue

        # Execute
        record = execute_trade(api, signal, sizing, paper=config.PAPER_MODE)
        trade_id = store.insert_trade(record)
        record["id"] = trade_id

        if record["status"] in ("placed", "paper_placed"):
            placed += 1
            open_positions += 1
            active_events.add(contract.event_ticker)
            bankroll -= sizing.cost

        if open_positions >= config.MAX_POSITIONS:
            logger.info("At max positions (%d), stopping scan",
                        config.MAX_POSITIONS)
            break

    store.log_scan(
        contracts_scanned=len(contracts),
        signals_generated=len(signals),
        passes_filter=sum(1 for s in signals if s.passes),
        trades_placed=placed,
        notes=f"filtered={filtered}",
    )

    logger.info(
        "SCAN DONE: %d contracts, %d signals, %d passed filters, %d placed",
        len(contracts), len(signals),
        sum(1 for s in signals if s.passes), placed,
    )

    # Autotune: evaluate thresholds after scan completes
    tuning_result = update_tuning(store)
    if tuning_result:
        logger.info(
            "Autotune adjusted thresholds (win_rate=%.1f%%, trades=%d): %s",
            tuning_result["win_rate"] * 100,
            tuning_result["trades_analyzed"],
            tuning_result["changes"],
        )

    return {
        "scanned": len(contracts),
        "signals": len(signals),
        "passed": sum(1 for s in signals if s.passes),
        "placed": placed,
        "tuning": tuning_result,
    }


def main_loop():
    """Run continuously until killed."""
    logger.info("=" * 60)
    logger.info("KALSHI WEATHER BOT starting (%s MODE)",
                "PAPER" if config.PAPER_MODE else "LIVE")
    logger.info("=" * 60)

    store = StateStore(config.DB_PATH)
    api = KalshiAPI()

    while True:
        if kill_switch_active():
            logger.warning("KILL switch active, shutting down")
            break

        try:
            run_scan(api, store)
        except Exception as e:
            logger.exception("Scan failed: %s", e)

        # Sleep until next scan
        logger.info("Sleeping %ds", config.SCAN_INTERVAL_SECONDS)
        slept = 0
        while slept < config.SCAN_INTERVAL_SECONDS:
            if kill_switch_active():
                break
            time.sleep(min(30, config.SCAN_INTERVAL_SECONDS - slept))
            slept += 30

    logger.info("Bot shut down")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "scan":
        # Single scan for debugging
        store = StateStore(config.DB_PATH)
        api = KalshiAPI()
        run_scan(api, store)
    else:
        main_loop()
