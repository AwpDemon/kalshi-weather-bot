"""Tests for Kelly sizing and risk gates."""
import pytest
from dataclasses import dataclass
from datetime import date

from src import config
from src.engine.risk import (
    kelly_fraction_for_bet, size_position, check_stop_loss,
)
from src.engine.edge import EdgeSignal
from src.kalshi.markets import WeatherContract


def make_contract(yes_ask=0.5, no_ask=0.5):
    return WeatherContract(
        ticker="KXHIGHNY-26APR05-T65",
        event_ticker="KXHIGHNY-26APR05",
        city_key="nyc",
        city_name="New York",
        target_date=date(2026, 4, 10),
        threshold_f=65.0,
        direction="above",
        yes_ask=yes_ask,
        yes_bid=yes_ask - 0.02,
        no_ask=no_ask,
        no_bid=no_ask - 0.02,
        volume=1000.0,
        open_interest=300.0,
        liquidity=50.0,
        status="active",
        close_time=None,
        strike_type="greater",
    )


def make_signal(model_prob=0.65, entry_price=0.50, side="yes", edge=0.15):
    return EdgeSignal(
        contract=make_contract(),
        model_prob=model_prob,
        market_prob=entry_price,
        edge=edge,
        confidence=0.8,
        side=side,
        entry_price=entry_price,
        passes=True,
        reason="OK",
    )


class TestKellyFraction:
    def test_no_edge_returns_zero(self):
        assert kelly_fraction_for_bet(0.5, 0.5) == 0

    def test_negative_edge_returns_zero(self):
        assert kelly_fraction_for_bet(0.4, 0.5) == 0

    def test_positive_edge_positive_kelly(self):
        # p=0.65, price=0.50 → b=1.0, kelly=(0.65*1 - 0.35)/1 = 0.30
        f = kelly_fraction_for_bet(0.65, 0.5)
        assert abs(f - 0.30) < 1e-9

    def test_edge_cases_bounds(self):
        assert kelly_fraction_for_bet(0.5, 0.0) == 0
        assert kelly_fraction_for_bet(0.5, 1.0) == 0
        assert kelly_fraction_for_bet(0.0, 0.5) == 0

    def test_high_confidence_high_kelly(self):
        # p=0.9, price=0.5 → b=1, kelly=(0.9-0.1)/1 = 0.80
        f = kelly_fraction_for_bet(0.9, 0.5)
        assert abs(f - 0.80) < 1e-9


class TestSizePosition:
    def test_respects_max_positions(self):
        sig = make_signal()
        s = size_position(sig, bankroll=24.0, open_positions=4)
        assert s.contracts == 0
        assert "max positions" in s.reason

    def test_respects_max_trade_usd(self):
        sig = make_signal()
        s = size_position(sig, bankroll=100.0, open_positions=0)
        # quarter-Kelly of 0.30 * 100 = $7.50, but capped at MAX_TRADE_USD=$2
        assert s.cost <= config.MAX_TRADE_USD + 1e-6

    def test_small_bankroll_allows_one_contract(self):
        # At $24 bankroll, with 10% edge, we should still get at least 1 contract
        sig = make_signal(model_prob=0.60, entry_price=0.40, edge=0.20)
        s = size_position(sig, bankroll=24.0, open_positions=0)
        assert s.contracts >= 1
        assert s.cost <= 2.0 + 1e-6

    def test_no_bet_if_no_edge(self):
        sig = make_signal(model_prob=0.50, entry_price=0.50, edge=0.0)
        s = size_position(sig, bankroll=24.0, open_positions=0)
        assert s.contracts == 0


class TestStopLoss:
    def test_no_drawdown(self):
        assert check_stop_loss(100.0, 100.0) is False

    def test_minor_loss(self):
        # 20% drawdown, threshold is 40%
        assert check_stop_loss(100.0, 80.0) is False

    def test_hit_stop_loss(self):
        # 45% drawdown, over 40% threshold
        assert check_stop_loss(100.0, 55.0) is True

    def test_zero_initial(self):
        assert check_stop_loss(0.0, 0.0) is False
