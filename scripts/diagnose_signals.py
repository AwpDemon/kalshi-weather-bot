"""Diagnostic scan — show every signal with filter verdict.

Runs the full pipeline but logs EVERY contract analyzed, no matter if it's
filtered out. Helps understand why signals fail filters.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src import config
from src.forecast import openmeteo, calibration
from src.forecast.bracket_model import (
    bracket_yes_probability, ensemble_confidence,
)
from src.engine.edge import compute_edge
from src.kalshi.api import KalshiAPI
from src.kalshi.markets import fetch_weather_contracts
from src.state.store import StateStore

api = KalshiAPI()
store = StateStore(config.DB_PATH)

contracts = fetch_weather_contracts(api, config.CITIES)
print(f"\n=== {len(contracts)} contracts ===\n")

# Group forecasts
forecast_cache = {}
for c in contracts:
    key = (c.city_key, c.target_date)
    if key not in forecast_cache:
        fc = openmeteo.fetch_ensemble(c.city_key, c.target_date)
        if fc:
            forecast_cache[key] = fc

print(f"{'ticker':<28} {'dir':<8} {'thr':<10} {'yes_ask':<8} {'model':<8} {'edge':<8} {'conf':<6} {'pass':<5} {'reason'}")
print("-" * 140)

for c in contracts:
    fc = forecast_cache.get((c.city_key, c.target_date))
    if not fc:
        continue
    calibrated = calibration.apply_calibration(
        store, c.city_key, c.target_date, fc.member_highs,
    )
    mp = bracket_yes_probability(
        calibrated, c.threshold_f, c.direction,
        threshold_cap_f=c.threshold_cap_f,
    )
    conf = ensemble_confidence(
        calibrated, c.threshold_f, c.direction,
        threshold_cap_f=c.threshold_cap_f,
    )
    sig = compute_edge(c, mp, conf)

    if c.direction == "between":
        thr = f"{c.threshold_f:.0f}-{c.threshold_cap_f:.0f}"
    else:
        thr = f"{c.threshold_f:.0f}"

    pass_mark = "YES" if sig.passes else "no"
    side_label = sig.side.upper()
    print(f"{c.ticker:<28} {c.direction:<8} {thr:<10} ${c.yes_ask:.2f}    {mp:.3f}    {sig.edge:+.3f}  {conf:.2f}  {pass_mark:<5} {sig.reason} [{side_label}]")

print()
passed = sum(1 for c in contracts
             for fc in [forecast_cache.get((c.city_key, c.target_date))]
             if fc)
print(f"Total contracts: {len(contracts)}")
