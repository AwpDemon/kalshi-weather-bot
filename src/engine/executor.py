"""Order execution with paper/live mode."""
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from src import config
from src.engine.edge import EdgeSignal
from src.engine.risk import PositionSize
from src.kalshi.api import KalshiAPI

logger = logging.getLogger(__name__)


def execute_trade(
    api: KalshiAPI,
    signal: EdgeSignal,
    sizing: PositionSize,
    paper: bool = True,
) -> dict:
    """Place an order (or log it in paper mode). Returns trade record."""
    contract = signal.contract

    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "ticker": contract.ticker,
        "event_ticker": contract.event_ticker,
        "city_key": contract.city_key,
        "target_date": contract.target_date.isoformat(),
        "threshold_f": contract.threshold_f,
        "direction": contract.direction,
        "side": signal.side,
        "contracts": sizing.contracts,
        "entry_price": signal.entry_price,
        "cost": sizing.cost,
        "model_prob": signal.model_prob,
        "market_prob": signal.market_prob,
        "edge": signal.edge,
        "confidence": signal.confidence,
        "kelly_fraction": sizing.kelly_fraction,
        "size_fraction": sizing.size_fraction,
        "paper": paper,
        "order_id": None,
        "status": "pending",
    }

    if paper:
        record["order_id"] = f"PAPER-{uuid.uuid4().hex[:12]}"
        record["status"] = "paper_placed"
        logger.info(
            "[PAPER] BUY %s %s x%d @ $%.2f = $%.2f on %s (edge=%+.1f%%, conf=%.0f%%)",
            signal.side.upper(), "YES" if signal.side == "yes" else "NO",
            sizing.contracts, signal.entry_price, sizing.cost, contract.ticker,
            signal.edge * 100, signal.confidence * 100,
        )
        return record

    # Live mode
    try:
        if signal.side == "yes":
            order = api.place_order(
                ticker=contract.ticker,
                side="yes",
                action="buy",
                count=sizing.contracts,
                order_type="limit",
                yes_price=signal.entry_price,
                client_order_id=f"wx-{uuid.uuid4().hex[:16]}",
            )
        else:
            order = api.place_order(
                ticker=contract.ticker,
                side="no",
                action="buy",
                count=sizing.contracts,
                order_type="limit",
                no_price=signal.entry_price,
                client_order_id=f"wx-{uuid.uuid4().hex[:16]}",
            )
        record["order_id"] = order.get("order_id", "?")
        record["status"] = "placed"
        logger.info(
            "[LIVE] BUY %s x%d @ $%.2f = $%.2f on %s (order=%s)",
            signal.side.upper(), sizing.contracts, signal.entry_price,
            sizing.cost, contract.ticker, record["order_id"],
        )
    except Exception as e:
        record["status"] = "failed"
        record["error"] = str(e)
        logger.error("Order failed on %s: %s", contract.ticker, e)

    return record
