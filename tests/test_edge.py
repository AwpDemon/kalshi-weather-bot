"""Tests for edge calculation and filtering."""
from datetime import date, timedelta

from src import config
from src.engine.edge import compute_edge
from src.kalshi.markets import WeatherContract


def make_contract(yes_ask=0.50, no_ask=0.50, target_date=None):
    if target_date is None:
        target_date = date.today() + timedelta(days=3)
    return WeatherContract(
        ticker="KXHIGHNY-26APR05-T65",
        event_ticker="KXHIGHNY-26APR05",
        city_key="nyc",
        city_name="New York",
        target_date=target_date,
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


class TestComputeEdge:
    def test_positive_yes_edge(self):
        c = make_contract(yes_ask=0.40, no_ask=0.60)
        sig = compute_edge(c, model_prob=0.65, confidence=0.80)
        assert sig.side == "yes"
        assert abs(sig.edge - 0.25) < 1e-9
        assert sig.passes

    def test_picks_no_side_when_model_prob_low(self):
        c = make_contract(yes_ask=0.60, no_ask=0.40)
        sig = compute_edge(c, model_prob=0.30, confidence=0.80)
        assert sig.side == "no"
        # no_prob = 0.70, no_ask = 0.40, edge = 0.30
        assert abs(sig.edge - 0.30) < 1e-9
        assert sig.passes

    def test_filters_low_edge(self):
        c = make_contract(yes_ask=0.50, no_ask=0.50)
        sig = compute_edge(c, model_prob=0.55, confidence=0.80)  # edge=0.05
        assert not sig.passes
        assert "edge" in sig.reason

    def test_filters_low_confidence(self):
        c = make_contract(yes_ask=0.40, no_ask=0.60)
        sig = compute_edge(c, model_prob=0.65, confidence=0.50)
        assert not sig.passes
        assert "confidence" in sig.reason

    def test_filters_price_band_low(self):
        # PRICE_BAND_MIN=0.10. Use 0.05 to be below it.
        c = make_contract(yes_ask=0.05, no_ask=0.95)
        sig = compute_edge(c, model_prob=0.30, confidence=0.80)
        assert not sig.passes
        assert "price" in sig.reason

    # NOTE: price_band_high filter is structurally unreachable — if entry_price
    # is above 0.90, the complementary side is below 0.10, and getting a 10%
    # edge above a 90% consensus market requires model_prob > 100%. So we
    # can't construct a test that exercises only the high price band.

    def test_filters_settling_soon(self):
        c = make_contract(
            yes_ask=0.40, no_ask=0.60,
            target_date=date.today(),  # settles today
        )
        sig = compute_edge(c, model_prob=0.65, confidence=0.80)
        # days_to_settle = 0.5, MIN_DAYS_TO_SETTLE = 0.5 so this passes edge-wise
        # test with yesterday to force filter
        c2 = make_contract(
            yes_ask=0.40, no_ask=0.60,
            target_date=date.today() - timedelta(days=1),
        )
        sig2 = compute_edge(c2, model_prob=0.65, confidence=0.80)
        assert not sig2.passes
