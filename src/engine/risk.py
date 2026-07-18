"""Position sizing via Kelly criterion, plus hard risk limits."""
import logging
from dataclasses import dataclass
from typing import Optional

from src import config
from src.engine.edge import EdgeSignal

logger = logging.getLogger(__name__)


@dataclass
class PositionSize:
    contracts: int        # integer contracts to buy
    cost: float           # total cost in dollars
    kelly_fraction: float # raw Kelly fraction
    size_fraction: float  # quarter-Kelly applied + caps
    reason: str


def kelly_fraction_for_bet(prob_win: float, entry_price: float) -> float:
    """Kelly fraction for a binary contract.

    If we buy at price p with true prob q:
      win: profit = 1-p, with prob q
      lose: loss = p, with prob 1-q
      net odds b = (1-p)/p
    Kelly: f* = (q*b - (1-q)) / b
    """
    if entry_price <= 0 or entry_price >= 1:
        return 0.0
    if prob_win <= entry_price:
        return 0.0  # no edge, no bet
    b = (1.0 - entry_price) / entry_price
    f = (prob_win * b - (1.0 - prob_win)) / b
    return max(0.0, f)


def size_position(
    signal: EdgeSignal,
    bankroll: float,
    open_positions: int,
) -> PositionSize:
    """Compute contract count, respecting all risk limits."""
    # Determine win probability for the side we're buying
    if signal.side == "yes":
        prob_win = signal.model_prob
    else:
        prob_win = 1.0 - signal.model_prob

    raw_kelly = kelly_fraction_for_bet(prob_win, signal.entry_price)
    adj_kelly = raw_kelly * config.KELLY_FRACTION

    # Dollar sizing
    dollar_limit = min(
        bankroll * adj_kelly,
        config.MAX_TRADE_USD,
    )

    # Floor/ceiling
    if signal.entry_price <= 0:
        return PositionSize(0, 0.0, raw_kelly, 0.0, "invalid entry price")
    contracts = int(dollar_limit / signal.entry_price)

    # If Kelly says bet but sizing rounds to 0, try 1 contract if affordable
    if adj_kelly > 0 and contracts == 0:
        if signal.entry_price <= dollar_limit + 1e-6:
            contracts = 1
        elif signal.entry_price <= config.MAX_TRADE_USD:
            contracts = 1  # allow 1 contract up to max_trade cap

    cost = contracts * signal.entry_price

    # Guard: can't exceed max trade USD
    if cost > config.MAX_TRADE_USD + 1e-6:
        contracts = int(config.MAX_TRADE_USD / signal.entry_price)
        cost = contracts * signal.entry_price

    # Guard: can't exceed bankroll
    if cost > bankroll + 1e-6:
        contracts = 0
        cost = 0.0

    # Guard: max positions
    reason = "OK"
    if open_positions >= config.MAX_POSITIONS:
        contracts = 0
        cost = 0.0
        reason = f"at max positions ({open_positions}/{config.MAX_POSITIONS})"

    if contracts == 0 and reason == "OK":
        reason = "sized to 0 contracts"

    return PositionSize(
        contracts=contracts,
        cost=cost,
        kelly_fraction=raw_kelly,
        size_fraction=adj_kelly,
        reason=reason,
    )


def check_stop_loss(initial_bankroll: float, current_bankroll: float) -> bool:
    """Return True if we should halt trading due to drawdown."""
    if initial_bankroll <= 0:
        return False
    drawdown = (initial_bankroll - current_bankroll) / initial_bankroll
    return drawdown >= config.STOP_LOSS_DRAWDOWN
