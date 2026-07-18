"""Tests for bracket probability model."""
import pytest

from src.forecast.bracket_model import (
    bracket_yes_probability,
    ensemble_confidence,
)
from src import config


class TestBracketYesProbability:
    def test_all_above_threshold(self):
        temps = [70.0] * 31
        p = bracket_yes_probability(temps, 65.0, "above")
        # clipped at PROBABILITY_CLIP_MAX
        assert p == config.PROBABILITY_CLIP_MAX

    def test_all_below_threshold(self):
        temps = [60.0] * 31
        p = bracket_yes_probability(temps, 65.0, "above")
        assert p == config.PROBABILITY_CLIP_MIN

    def test_half_and_half(self):
        temps = [60.0] * 15 + [70.0] * 16
        p = bracket_yes_probability(temps, 65.0, "above")
        assert abs(p - 16/31) < 1e-9

    def test_direction_below(self):
        temps = [60.0] * 20 + [70.0] * 11
        # "below" means YES if temp <= threshold
        p = bracket_yes_probability(temps, 65.0, "below")
        assert abs(p - 20/31) < 1e-9

    def test_empty_returns_fifty(self):
        assert bracket_yes_probability([], 65.0, "above") == 0.5

    def test_threshold_equality_treated_above(self):
        """Temp exactly at threshold: 'above' = strictly greater → not YES."""
        temps = [65.0] * 31
        p = bracket_yes_probability(temps, 65.0, "above")
        assert p == config.PROBABILITY_CLIP_MIN

    def test_threshold_equality_treated_below(self):
        """Temp exactly at threshold: 'below' = less-or-equal → YES."""
        temps = [65.0] * 31
        p = bracket_yes_probability(temps, 65.0, "below")
        assert p == config.PROBABILITY_CLIP_MAX


class TestEnsembleConfidence:
    def test_unanimous_is_one(self):
        temps = [70.0] * 31
        assert ensemble_confidence(temps, 65.0, "above") == 1.0

    def test_split_is_half(self):
        temps = [60.0] * 15 + [70.0] * 15
        c = ensemble_confidence(temps, 65.0, "above")
        assert abs(c - 0.5) < 1e-9

    def test_lopsided(self):
        temps = [60.0] * 5 + [70.0] * 25
        c = ensemble_confidence(temps, 65.0, "above")
        assert abs(c - 25/30) < 1e-9

    def test_empty_returns_half(self):
        assert ensemble_confidence([], 65.0, "above") == 0.5


class TestBetweenBracket:
    def test_all_inside_range(self):
        # Bracket 58-59°F (floor=58, cap=59)
        # Boundaries for ensemble: [57.5, 59.5)
        temps = [58.5] * 31
        p = bracket_yes_probability(temps, 58.0, "between", threshold_cap_f=59.0)
        assert p == config.PROBABILITY_CLIP_MAX

    def test_all_below_range(self):
        temps = [50.0] * 31
        p = bracket_yes_probability(temps, 58.0, "between", threshold_cap_f=59.0)
        assert p == config.PROBABILITY_CLIP_MIN

    def test_all_above_range(self):
        temps = [65.0] * 31
        p = bracket_yes_probability(temps, 58.0, "between", threshold_cap_f=59.0)
        assert p == config.PROBABILITY_CLIP_MIN

    def test_mixed_distribution(self):
        # 10 below, 15 in range [57.5, 59.5), 6 above
        temps = [50.0]*10 + [58.5]*15 + [65.0]*6
        p = bracket_yes_probability(temps, 58.0, "between", threshold_cap_f=59.0)
        assert abs(p - 15/31) < 1e-9

    def test_boundary_lower(self):
        # 57.5 is INSIDE the range [57.5, 59.5)
        temps = [57.5] * 10
        p = bracket_yes_probability(temps, 58.0, "between", threshold_cap_f=59.0)
        assert p == config.PROBABILITY_CLIP_MAX

    def test_boundary_upper(self):
        # 59.5 is OUTSIDE the range [57.5, 59.5) (half-open)
        temps = [59.5] * 10
        p = bracket_yes_probability(temps, 58.0, "between", threshold_cap_f=59.0)
        assert p == config.PROBABILITY_CLIP_MIN

    def test_missing_cap_returns_half(self):
        temps = [58.0] * 10
        p = bracket_yes_probability(temps, 58.0, "between", threshold_cap_f=None)
        assert p == 0.5

    def test_confidence_between(self):
        # 20/31 in range → confidence = 20/31
        temps = [50.0]*5 + [58.5]*20 + [65.0]*6
        c = ensemble_confidence(
            temps, 58.0, "between", threshold_cap_f=59.0,
        )
        assert abs(c - 20/31) < 1e-9
