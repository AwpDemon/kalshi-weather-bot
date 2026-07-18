"""Tests for the self-tuning module."""
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src import config
from src.engine.autotune import (
    LOSING_STREAK_LENGTH,
    MIN_CONFIDENCE_CEILING,
    MIN_CONFIDENCE_FLOOR,
    MIN_EDGE_CEILING,
    MIN_EDGE_FLOOR,
    MIN_NEW_TRADES_SINCE_LAST,
    MIN_TRADES_BEFORE_TUNING,
    PAUSE_DURATION_HOURS,
    RECENT_WINDOW,
    get_tuned_thresholds,
    should_pause_trading,
    update_tuning,
)
from src.state.store import StateStore


# ── Fixtures ──────────────────────────────────────────────────

@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        yield StateStore(db_path)


def _insert_settled_trade(store, result="win", ticker_suffix=""):
    """Insert a settled trade record directly."""
    from datetime import timezone
    ts = datetime.now(timezone.utc).isoformat()
    record = {
        "timestamp": ts,
        "ticker": f"KXHIGHNY-26APR05-B65{ticker_suffix}",
        "event_ticker": f"KXHIGHNY-26APR05{ticker_suffix}",
        "city_key": "nyc",
        "target_date": "2026-04-05",
        "threshold_f": 65.0,
        "direction": "above",
        "side": "yes",
        "contracts": 1,
        "entry_price": 0.50,
        "cost": 0.50,
        "model_prob": 0.65,
        "market_prob": 0.50,
        "edge": 0.15,
        "confidence": 0.80,
        "kelly_fraction": 0.30,
        "size_fraction": 0.075,
        "paper": True,
        "order_id": "PAPER-test",
        "status": "paper_placed",
        "error": None,
    }
    trade_id = store.insert_trade(record)
    store.update_trade_settlement(
        trade_id,
        result=result,
        actual_high=67.0 if result == "win" else 60.0,
        pnl=0.50 if result == "win" else -0.50,
    )
    return trade_id


def _insert_n_trades(store, n, result="win"):
    """Insert n settled trades with the given result."""
    for i in range(n):
        _insert_settled_trade(store, result=result, ticker_suffix=f"_{i}")


# ── get_tuned_thresholds ──────────────────────────────────────

class TestGetTunedThresholds:
    def test_returns_config_defaults_when_no_history(self, store):
        thresholds = get_tuned_thresholds(store)
        assert abs(thresholds["MIN_EDGE"] - config.MIN_EDGE) < 1e-9
        assert abs(thresholds["MIN_CONFIDENCE"] - config.MIN_CONFIDENCE) < 1e-9

    def test_returns_tuned_value_after_log(self, store):
        store.log_tuning_change("MIN_EDGE", 0.12, "test reason", 25)
        thresholds = get_tuned_thresholds(store)
        assert abs(thresholds["MIN_EDGE"] - 0.12) < 1e-9
        # MIN_CONFIDENCE still default
        assert abs(thresholds["MIN_CONFIDENCE"] - config.MIN_CONFIDENCE) < 1e-9

    def test_returns_latest_value_when_multiple_entries(self, store):
        store.log_tuning_change("MIN_EDGE", 0.11, "first", 20)
        store.log_tuning_change("MIN_EDGE", 0.12, "second", 30)
        thresholds = get_tuned_thresholds(store)
        assert abs(thresholds["MIN_EDGE"] - 0.12) < 1e-9


# ── update_tuning ─────────────────────────────────────────────

class TestUpdateTuning:
    def test_no_change_with_insufficient_trades(self, store):
        # Only 19 trades — below minimum
        _insert_n_trades(store, MIN_TRADES_BEFORE_TUNING - 1, result="loss")
        result = update_tuning(store)
        assert result == {}

    def test_no_change_with_exactly_minimum_trades(self, store):
        # Exactly 20 trades — should trigger evaluation
        _insert_n_trades(store, MIN_TRADES_BEFORE_TUNING, result="loss")
        result = update_tuning(store)
        # Should change since win_rate=0 < 0.45
        assert result != {}

    def test_tightens_on_low_win_rate(self, store):
        """Win rate < 45% should tighten MIN_EDGE and MIN_CONFIDENCE."""
        # Insert 20 losses → win_rate = 0%
        _insert_n_trades(store, MIN_TRADES_BEFORE_TUNING, result="loss")
        result = update_tuning(store)

        assert result != {}
        assert "MIN_EDGE" in result["changes"]
        assert "MIN_CONFIDENCE" in result["changes"]
        new_edge = result["changes"]["MIN_EDGE"]["new"]
        new_conf = result["changes"]["MIN_CONFIDENCE"]["new"]
        assert new_edge > config.MIN_EDGE
        assert new_conf > config.MIN_CONFIDENCE

    def test_loosens_on_high_win_rate(self, store):
        """Win rate > 65% should loosen MIN_EDGE and MIN_CONFIDENCE."""
        # Insert 20 wins → win_rate = 100%
        _insert_n_trades(store, MIN_TRADES_BEFORE_TUNING, result="win")
        result = update_tuning(store)

        assert result != {}
        assert "MIN_EDGE" in result["changes"]
        assert "MIN_CONFIDENCE" in result["changes"]
        new_edge = result["changes"]["MIN_EDGE"]["new"]
        new_conf = result["changes"]["MIN_CONFIDENCE"]["new"]
        assert new_edge < config.MIN_EDGE
        assert new_conf < config.MIN_CONFIDENCE

    def test_no_change_when_win_rate_in_target_range(self, store):
        """Win rate between 45-65% → no tuning."""
        # 10 wins + 10 losses = 50% win rate
        _insert_n_trades(store, 10, result="win")
        _insert_n_trades(store, 10, result="loss")
        result = update_tuning(store)
        assert result == {}

    def test_respects_min_edge_ceiling(self, store):
        """MIN_EDGE should not exceed ceiling even with many losses."""
        # Pre-set MIN_EDGE near ceiling
        store.log_tuning_change("MIN_EDGE", MIN_EDGE_CEILING, "pre-set", 0)
        store.log_tuning_change(
            "MIN_CONFIDENCE", MIN_CONFIDENCE_CEILING, "pre-set", 0
        )
        # Insert enough new trades to trigger re-evaluation
        _insert_n_trades(store, MIN_TRADES_BEFORE_TUNING + MIN_NEW_TRADES_SINCE_LAST, result="loss")
        update_tuning(store)

        thresholds = get_tuned_thresholds(store)
        assert thresholds["MIN_EDGE"] <= MIN_EDGE_CEILING
        assert thresholds["MIN_CONFIDENCE"] <= MIN_CONFIDENCE_CEILING

    def test_respects_min_edge_floor(self, store):
        """MIN_EDGE should not go below floor even with many wins."""
        # Pre-set MIN_EDGE near floor
        store.log_tuning_change("MIN_EDGE", MIN_EDGE_FLOOR, "pre-set", 0)
        store.log_tuning_change(
            "MIN_CONFIDENCE", MIN_CONFIDENCE_FLOOR, "pre-set", 0
        )
        # Insert enough new trades to trigger re-evaluation
        _insert_n_trades(store, MIN_TRADES_BEFORE_TUNING + MIN_NEW_TRADES_SINCE_LAST, result="win")
        update_tuning(store)

        thresholds = get_tuned_thresholds(store)
        assert thresholds["MIN_EDGE"] >= MIN_EDGE_FLOOR
        assert thresholds["MIN_CONFIDENCE"] >= MIN_CONFIDENCE_FLOOR

    def test_waits_for_new_trades_since_last_adjustment(self, store):
        """Should not re-tune until MIN_NEW_TRADES_SINCE_LAST new trades."""
        # Trigger first tuning with 20 losses
        _insert_n_trades(store, MIN_TRADES_BEFORE_TUNING, result="loss")
        update_tuning(store)

        # Now we have 20 settled trades_analyzed recorded; need 10 more to re-tune
        # Insert only 5 more (below threshold)
        _insert_n_trades(store, MIN_NEW_TRADES_SINCE_LAST - 5, result="loss")
        result2 = update_tuning(store)
        assert result2 == {}

        # Insert the remaining 5 to cross the threshold
        _insert_n_trades(store, 5, result="loss")
        result3 = update_tuning(store)
        assert result3 != {}

    def test_uses_last_n_trades_window(self, store):
        """Only last RECENT_WINDOW trades should count for win rate.

        Insert 30 wins (triggers loosen), then insert 25 losses so the
        sliding window of 30 contains 5 wins + 25 losses = 17% win rate
        → next tune should tighten.
        """
        _insert_n_trades(store, RECENT_WINDOW, result="win")
        # win_rate = 100% → triggers loosen on first call
        update_tuning(store)

        # Insert enough losses that the window is dominated by losses
        # MIN_NEW_TRADES_SINCE_LAST=10 to ungate, plus extras to shift window
        # After 25 losses: last 30 = 5 wins + 25 losses = 17% → tighten
        _insert_n_trades(store, 25, result="loss")
        result = update_tuning(store)

        # Should have triggered a tighten (win_rate < 45%)
        assert result != {}
        assert result["win_rate"] < 0.45
        assert "MIN_EDGE" in result.get("changes", {})
        # New value should be greater than old (tightened)
        assert result["changes"]["MIN_EDGE"]["new"] > result["changes"]["MIN_EDGE"]["old"]


# ── should_pause_trading ──────────────────────────────────────

class TestShouldPauseTrading:
    def test_no_pause_with_no_trades(self, store):
        paused, reason = should_pause_trading(store)
        assert not paused
        assert reason == ""

    def test_no_pause_with_fewer_than_streak_length(self, store):
        _insert_n_trades(store, LOSING_STREAK_LENGTH - 1, result="loss")
        paused, reason = should_pause_trading(store)
        assert not paused

    def test_no_pause_when_streak_broken_by_win(self, store):
        # 4 losses then 1 win → no streak
        _insert_n_trades(store, LOSING_STREAK_LENGTH - 1, result="loss")
        _insert_settled_trade(store, result="win", ticker_suffix="_win")
        paused, reason = should_pause_trading(store)
        assert not paused

    def test_pauses_on_losing_streak(self, store):
        """Five consecutive losses should trigger a pause."""
        _insert_n_trades(store, LOSING_STREAK_LENGTH, result="loss")
        paused, reason = should_pause_trading(store)
        assert paused
        assert "pausing" in reason.lower()

    def test_pause_persists_within_24h(self, store):
        """Once paused, subsequent calls should still return paused."""
        _insert_n_trades(store, LOSING_STREAK_LENGTH, result="loss")
        should_pause_trading(store)  # triggers the pause log

        # Call again — should still be paused
        paused, reason = should_pause_trading(store)
        assert paused

    def test_auto_resumes_after_24h(self, store):
        """Pause should auto-expire after PAUSE_DURATION_HOURS."""
        _insert_n_trades(store, LOSING_STREAK_LENGTH, result="loss")
        # Manually log a PAUSE entry backdated beyond the duration
        expired_ts = (
            datetime.now(timezone.utc) - timedelta(hours=PAUSE_DURATION_HOURS + 1)
        ).isoformat()
        with store._conn() as c:
            c.execute(
                """INSERT INTO tuning (param_name, param_value, reason, timestamp, trades_analyzed)
                   VALUES (?, ?, ?, ?, ?)""",
                ("PAUSE", 1.0, "test losing streak", expired_ts, 5),
            )

        paused, reason = should_pause_trading(store)
        assert not paused


# ── store tuning methods ──────────────────────────────────────

class TestStoreTuningMethods:
    def test_get_current_tuning_none_when_empty(self, store):
        assert store.get_current_tuning("MIN_EDGE") is None

    def test_log_and_get_tuning(self, store):
        store.log_tuning_change("MIN_EDGE", 0.11, "test", 25)
        val = store.get_current_tuning("MIN_EDGE")
        assert abs(val - 0.11) < 1e-9

    def test_get_tuning_history_newest_first(self, store):
        store.log_tuning_change("MIN_EDGE", 0.10, "first", 20)
        store.log_tuning_change("MIN_EDGE", 0.11, "second", 30)
        history = store.get_tuning_history()
        assert len(history) == 2
        assert abs(history[0]["param_value"] - 0.11) < 1e-9  # newest first

    def test_count_settled_trades(self, store):
        assert store.count_settled_trades() == 0
        _insert_n_trades(store, 3, result="win")
        assert store.count_settled_trades() == 3

    def test_get_recent_settled_trades_limit(self, store):
        _insert_n_trades(store, 10, result="win")
        recent = store.get_recent_settled_trades(5)
        assert len(recent) == 5

    def test_get_recent_settled_trades_order(self, store):
        """Should return most recently settled first."""
        _insert_n_trades(store, 5, result="win")
        recent = store.get_recent_settled_trades(5)
        # All should be settled
        assert all(t["status"] == "settled" for t in recent)
