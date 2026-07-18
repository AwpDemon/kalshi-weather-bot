"""Tests for SQLite state store."""
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.state.store import StateStore


@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        yield StateStore(db_path)


def make_trade_record(ticker="KXHIGHNY-26APR05-B65.5", paper=True, cost=1.0):
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "ticker": ticker,
        "event_ticker": ticker.rsplit("-", 1)[0],
        "city_key": "nyc",
        "target_date": "2026-04-05",
        "threshold_f": 65.5,
        "direction": "above",
        "side": "yes",
        "contracts": 2,
        "entry_price": 0.50,
        "cost": cost,
        "model_prob": 0.65,
        "market_prob": 0.50,
        "edge": 0.15,
        "confidence": 0.80,
        "kelly_fraction": 0.30,
        "size_fraction": 0.075,
        "paper": paper,
        "order_id": "PAPER-abc123",
        "status": "paper_placed",
        "error": None,
    }


class TestTrades:
    def test_insert_and_list(self, store):
        rid = store.insert_trade(make_trade_record())
        assert rid > 0
        open_trades = store.get_open_trades()
        assert len(open_trades) == 1
        assert open_trades[0]["ticker"] == "KXHIGHNY-26APR05-B65.5"

    def test_settle(self, store):
        rid = store.insert_trade(make_trade_record())
        store.update_trade_settlement(rid, "win", actual_high=67.0, pnl=1.00)
        open_trades = store.get_open_trades()
        assert len(open_trades) == 0

    def test_active_tickers(self, store):
        store.insert_trade(make_trade_record(ticker="KXHIGHNY-26APR05-B65.5"))
        store.insert_trade(make_trade_record(ticker="KXHIGHCHI-26APR05-B55.0"))
        tickers = store.get_active_tickers()
        assert len(tickers) == 2

    def test_count_positions(self, store):
        for i in range(3):
            store.insert_trade(make_trade_record(
                ticker=f"KXHIGHNY-26APR0{i+1}-B65",
            ))
        assert store.count_open_positions() == 3

    def test_event_ticker_dedup(self, store):
        # Two brackets from same event
        store.insert_trade(make_trade_record(ticker="KXHIGHNY-26APR05-B65.5"))
        store.insert_trade(make_trade_record(ticker="KXHIGHNY-26APR05-B70.5"))
        event_tickers = store.get_active_event_tickers()
        assert len(event_tickers) == 1
        assert "KXHIGHNY-26APR05" in event_tickers

    def test_pnl_summary(self, store):
        r1 = store.insert_trade(make_trade_record(cost=1.0))
        r2 = store.insert_trade(make_trade_record(
            ticker="KXHIGHNY-26APR06-B65", cost=1.0,
        ))
        store.update_trade_settlement(r1, "win", 67.0, 1.00)
        store.update_trade_settlement(r2, "loss", 63.0, -1.00)
        summary = store.get_pnl_summary(paper=True)
        assert summary["total"] == 2
        assert summary["wins"] == 1
        assert summary["losses"] == 1
        assert abs(summary["total_pnl"] - 0.0) < 1e-9


class TestResiduals:
    def test_insert_and_get(self, store):
        store.insert_residual(
            city_key="nyc",
            target_date=date(2026, 4, 1),
            season="spring",
            predicted=65.0,
            actual=66.5,
            residual=1.5,
        )
        residuals = store.get_residuals("nyc", "spring", date(2026, 1, 1))
        assert len(residuals) == 1
        assert abs(residuals[0] - 1.5) < 1e-9

    def test_unique_constraint(self, store):
        # Same city+date should replace
        store.insert_residual("nyc", date(2026, 4, 1), "spring", 65.0, 66.0, 1.0)
        store.insert_residual("nyc", date(2026, 4, 1), "spring", 65.0, 68.0, 3.0)
        residuals = store.get_residuals("nyc", "spring", date(2026, 1, 1))
        assert len(residuals) == 1
        assert abs(residuals[0] - 3.0) < 1e-9

    def test_count_residuals(self, store):
        for i in range(1, 6):
            store.insert_residual(
                "nyc", date(2026, 4, i), "spring", 65.0, 66.0, 1.0,
            )
        assert store.count_residuals("nyc") == 5
        assert store.count_residuals("chicago") == 0


class TestScans:
    def test_log_scan(self, store):
        store.log_scan(
            contracts_scanned=50,
            signals_generated=20,
            passes_filter=5,
            trades_placed=2,
            notes="test",
        )
        # Just confirm it doesn't crash
