"""Tests for calibration (bias correction)."""
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest

from src.forecast import calibration
from src.state.store import StateStore


@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        s = StateStore(db_path)
        yield s


class TestSeasons:
    def test_winter(self):
        assert calibration.get_season(date(2026, 1, 15)) == "winter"
        assert calibration.get_season(date(2026, 12, 20)) == "winter"
        assert calibration.get_season(date(2026, 2, 28)) == "winter"

    def test_spring(self):
        assert calibration.get_season(date(2026, 3, 20)) == "spring"
        assert calibration.get_season(date(2026, 5, 31)) == "spring"

    def test_summer(self):
        assert calibration.get_season(date(2026, 7, 4)) == "summer"
        assert calibration.get_season(date(2026, 8, 31)) == "summer"

    def test_fall(self):
        assert calibration.get_season(date(2026, 9, 23)) == "fall"
        assert calibration.get_season(date(2026, 11, 30)) == "fall"


class TestBiasCorrection:
    def test_no_history_returns_zero(self, store):
        correction = calibration.get_bias_correction(
            store, "nyc", date(2026, 4, 5),
        )
        assert correction == 0.0

    def test_single_residual(self, store):
        # Actual was 1.5°F warmer than predicted
        calibration.record_outcome(
            store, "nyc", date(2026, 4, 1),
            predicted_high=65.0, actual_high=66.5,
        )
        correction = calibration.get_bias_correction(
            store, "nyc", date(2026, 4, 5),
        )
        assert abs(correction - 1.5) < 1e-9

    def test_multiple_residuals_averaged(self, store):
        for d, resid in [(1, 1.0), (2, 2.0), (3, 3.0)]:
            calibration.record_outcome(
                store, "nyc", date(2026, 4, d),
                predicted_high=65.0, actual_high=65.0 + resid,
            )
        correction = calibration.get_bias_correction(
            store, "nyc", date(2026, 4, 10),
        )
        assert abs(correction - 2.0) < 1e-9

    def test_different_cities_isolated(self, store):
        calibration.record_outcome(
            store, "nyc", date(2026, 4, 1), 65.0, 70.0,
        )
        calibration.record_outcome(
            store, "chicago", date(2026, 4, 1), 50.0, 48.0,
        )
        nyc = calibration.get_bias_correction(store, "nyc", date(2026, 4, 5))
        chi = calibration.get_bias_correction(store, "chicago", date(2026, 4, 5))
        assert abs(nyc - 5.0) < 1e-9
        assert abs(chi - (-2.0)) < 1e-9

    def test_different_seasons_isolated(self, store):
        # Winter residual
        calibration.record_outcome(
            store, "nyc", date(2026, 1, 15), 30.0, 32.0,  # +2
        )
        # Summer residual
        calibration.record_outcome(
            store, "nyc", date(2026, 7, 15), 85.0, 83.0,  # -2
        )
        winter = calibration.get_bias_correction(store, "nyc", date(2026, 1, 20))
        summer = calibration.get_bias_correction(store, "nyc", date(2026, 7, 20))
        assert abs(winter - 2.0) < 1e-9
        assert abs(summer - (-2.0)) < 1e-9

    def test_window_excludes_old_data(self, store):
        # Old data (outside 90d window, same season)
        old_d = date.today() - timedelta(days=120)
        calibration.record_outcome(store, "nyc", old_d, 65.0, 70.0)  # +5
        # Recent data, same season
        recent_d = date.today() - timedelta(days=30)
        calibration.record_outcome(store, "nyc", recent_d, 65.0, 64.0)  # -1

        # Target same season as recent
        target = recent_d + timedelta(days=5)
        correction = calibration.get_bias_correction(
            store, "nyc", target, window_days=90,
        )
        # Should only see the -1, not the +5
        assert abs(correction - (-1.0)) < 1e-9


class TestApplyCalibration:
    def test_shifts_all_members(self, store):
        # Seed with +2°F bias (actual warmer than predicted)
        calibration.record_outcome(
            store, "nyc", date(2026, 4, 1), 65.0, 67.0,
        )
        raw = [60.0, 62.0, 64.0, 66.0, 68.0]
        corrected = calibration.apply_calibration(
            store, "nyc", date(2026, 4, 5), raw,
        )
        assert corrected == [62.0, 64.0, 66.0, 68.0, 70.0]

    def test_no_history_no_shift(self, store):
        raw = [60.0, 65.0, 70.0]
        corrected = calibration.apply_calibration(
            store, "nyc", date(2026, 4, 5), raw,
        )
        assert corrected == raw
