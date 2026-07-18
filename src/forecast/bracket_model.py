"""Convert ensemble forecast → probability distribution over temp brackets.

Given an ensemble of temperature forecasts and a Kalshi contract's
(threshold, direction), compute the model's YES probability.

NOAA Daily Climate Reports publish the daily max as an INTEGER °F.
Ensemble temps are floats. We match Kalshi's integer brackets by
bucketing ensemble temps at [floor - 0.5, cap + 0.5) boundaries.
"""
from typing import List, Optional

from src import config


def bracket_yes_probability(
    ensemble_temps: List[float],
    threshold_f: float,
    direction: str,
    threshold_cap_f: Optional[float] = None,
) -> float:
    """Compute fraction of ensemble that resolves YES.

    direction="above": YES if temp > threshold (integer: temp >= threshold+1)
    direction="below": YES if temp ≤ threshold (integer: temp <= threshold)
    direction="between": YES if floor <= temp <= cap (both integers)

    Uses 0.5°F half-width buckets since NOAA reports integer highs.

    Returns a probability in [PROBABILITY_CLIP_MIN, PROBABILITY_CLIP_MAX].
    """
    if not ensemble_temps:
        return 0.5

    n = len(ensemble_temps)
    if direction == "above":
        # NOAA integer: YES if observed_int > threshold, i.e. >= threshold + 1
        # For ensemble (float): >= threshold + 0.5
        wins = sum(1 for t in ensemble_temps if t >= threshold_f + 0.5)
    elif direction == "below":
        # NOAA integer: YES if observed_int <= threshold
        # For ensemble (float): < threshold + 0.5
        wins = sum(1 for t in ensemble_temps if t < threshold_f + 0.5)
    elif direction == "between":
        if threshold_cap_f is None:
            return 0.5
        # NOAA integer: YES if floor <= observed_int <= cap
        # For ensemble (float): floor - 0.5 <= t < cap + 0.5
        lo = threshold_f - 0.5
        hi = threshold_cap_f + 0.5
        wins = sum(1 for t in ensemble_temps if lo <= t < hi)
    else:
        return 0.5

    prob = wins / n
    return max(config.PROBABILITY_CLIP_MIN,
               min(config.PROBABILITY_CLIP_MAX, prob))


def ensemble_confidence(
    ensemble_temps: List[float],
    threshold_f: float,
    direction: str = "above",
    threshold_cap_f: Optional[float] = None,
) -> float:
    """Confidence metric: how one-sided the ensemble is for this contract.

    For above/below: fraction of members on the winning side.
    For between: distance from 50/50 (how confident are we it IS or ISN'T in range).

    Returns 0.5 (split) to 1.0 (unanimous).
    """
    if not ensemble_temps:
        return 0.5
    # Confidence == how far from 50% the YES probability is, scaled to [0.5, 1.0]
    # prob_raw is the UNCLIPPED fraction
    n = len(ensemble_temps)
    if direction == "above":
        wins = sum(1 for t in ensemble_temps if t >= threshold_f + 0.5)
    elif direction == "below":
        wins = sum(1 for t in ensemble_temps if t < threshold_f + 0.5)
    elif direction == "between":
        if threshold_cap_f is None:
            return 0.5
        lo = threshold_f - 0.5
        hi = threshold_cap_f + 0.5
        wins = sum(1 for t in ensemble_temps if lo <= t < hi)
    else:
        return 0.5
    frac = wins / n
    return max(frac, 1 - frac)
