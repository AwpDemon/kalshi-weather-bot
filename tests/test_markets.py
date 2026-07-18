"""Tests for Kalshi market parsing."""
from datetime import date, timedelta

from src.kalshi.markets import (
    _parse_date_from_event, _parse_price, _build_contract_from_market,
)

# _build_contract_from_market rejects contracts whose event date has passed,
# so the fixture date must be computed, not hardcoded, or the suite expires.
_FUTURE_EVENT = "KXHIGHNY-" + (date.today() + timedelta(days=30)).strftime("%y%b%d").upper()


class TestDateParsing:
    def test_basic(self):
        assert _parse_date_from_event("KXHIGHNY-26APR05") == date(2026, 4, 5)

    def test_all_months(self):
        for mon, num in [("JAN", 1), ("FEB", 2), ("MAR", 3), ("APR", 4),
                         ("MAY", 5), ("JUN", 6), ("JUL", 7), ("AUG", 8),
                         ("SEP", 9), ("OCT", 10), ("NOV", 11), ("DEC", 12)]:
            et = f"KXHIGHNY-26{mon}15"
            assert _parse_date_from_event(et) == date(2026, num, 15)

    def test_invalid(self):
        assert _parse_date_from_event("GARBAGE") is None
        assert _parse_date_from_event("KXHIGHNY") is None
        assert _parse_date_from_event("KXHIGHNY-26XYZ15") is None
        assert _parse_date_from_event("KXHIGHNY-26FEB30") is None


class TestPriceParsing:
    def test_string_decimal(self):
        assert _parse_price("0.0400") == 0.04
        assert _parse_price("0.9700") == 0.97

    def test_int_cents(self):
        assert _parse_price(50) == 0.50

    def test_none(self):
        assert _parse_price(None) == 0.0

    def test_invalid_string(self):
        assert _parse_price("garbage") == 0.0


class TestBuildContract:
    def _raw_market(self, **overrides):
        base = {
            "ticker": _FUTURE_EVENT + "-T65",
            "event_ticker": _FUTURE_EVENT,
            "strike_type": "greater",
            "floor_strike": 65,
            "yes_ask_dollars": "0.4000",
            "yes_bid_dollars": "0.3800",
            "no_ask_dollars": "0.6200",
            "no_bid_dollars": "0.6000",
            "status": "active",
            "volume_24h_fp": "500.0",
            "open_interest_fp": "300.0",
            "liquidity_dollars": "50.00",
        }
        base.update(overrides)
        return base

    def test_greater_strike(self):
        c = _build_contract_from_market(
            self._raw_market(strike_type="greater", floor_strike=65),
            "nyc", "New York",
        )
        assert c is not None
        assert c.direction == "above"
        assert c.threshold_f == 65.0
        assert c.yes_ask == 0.40

    def test_less_strike(self):
        c = _build_contract_from_market(
            self._raw_market(
                strike_type="less", floor_strike=50, cap_strike=50,
            ),
            "nyc", "New York",
        )
        assert c is not None
        assert c.direction == "below"
        assert c.threshold_f == 50.0

    def test_skips_structured(self):
        c = _build_contract_from_market(
            self._raw_market(strike_type="structured"),
            "nyc", "New York",
        )
        assert c is None

    def test_skips_past_date(self):
        c = _build_contract_from_market(
            self._raw_market(event_ticker="KXHIGHNY-20JAN01"),
            "nyc", "New York",
        )
        assert c is None

    def test_skips_no_price(self):
        c = _build_contract_from_market(
            self._raw_market(
                yes_ask_dollars="0", yes_bid_dollars="0",
                no_ask_dollars="0", no_bid_dollars="0",
                last_price_dollars="0",
            ),
            "nyc", "New York",
        )
        assert c is None

    def test_skips_invalid_price(self):
        c = _build_contract_from_market(
            self._raw_market(yes_ask_dollars="1.0000"),
            "nyc", "New York",
        )
        assert c is None

    def test_fallback_to_last_price(self):
        c = _build_contract_from_market(
            self._raw_market(
                yes_ask_dollars="0", yes_bid_dollars="0",
                no_ask_dollars="0", no_bid_dollars="0",
                last_price_dollars="0.35",
            ),
            "nyc", "New York",
        )
        assert c is not None
        assert c.yes_ask == 0.35
        assert abs(c.no_ask - 0.65) < 1e-9
