# Kalshi Weather Trading Bot — Design Spec

**Date:** 2026-04-05
**Status:** Approved, moving to implementation
**Author:** Claude (brainstorming session with user)

## Executive Summary

Autonomous trading bot that exploits systematic bias in NWS temperature forecasts to trade Kalshi daily temperature bracket contracts. Uses NOAA GFS ensemble forecasts (31 members), applies rolling historical bias correction, and trades when model probability diverges from market pricing by >10%.

**Primary hypothesis:** NWS forecasts exhibit a documented warm bias (~1-2°F) that Kalshi temperature bracket contracts do not fully price in. A calibrated ensemble model can identify mispricings beyond a 5-6% fee drag, leaving a net edge.

**Initial bankroll:** $24 (validation only). Scale to $200+ upon successful Phase 2 validation.

## Strategy Rationale

From deep research:
- ~70% of retail prediction market traders lose money
- Weather markets have thin institutional competition (no Susquehanna desk on temp contracts)
- NOAA NWS Daily Climate Report is authoritative settlement oracle (no disputes)
- Suislanchez's open-source weather bot (94⭐) demonstrates the pattern works
- Strategy works at low capital because weather contracts are small ($0.01-$0.99)

## System Architecture

```
┌─────────────────┐      ┌─────────────────┐     ┌──────────────┐
│  NOAA/GFS API   │─────▶│  Forecast Model │────▶│  Edge Engine │
│  (31 ensembles) │      │  (bracket probs)│     │  (vs market) │
└─────────────────┘      └─────────────────┘     └──────┬───────┘
                                                         │
┌─────────────────┐      ┌─────────────────┐            ▼
│   Kalshi API    │◀────▶│  Order Executor │◀────┌──────────────┐
│  (markets+book) │      │  (Kelly sizing) │     │ Risk Manager │
└─────────────────┘      └─────────────────┘     └──────────────┘
         │                       │                       │
         ▼                       ▼                       ▼
                    ┌──────────────────────┐
                    │  State + Trade Log   │
                    │  (SQLite + JSON)     │
                    └──────────────────────┘
```

## Components

| Component | Path | Responsibility |
|---|---|---|
| GFS Client | `src/forecast/openmeteo.py` | Fetch GFS ensemble via Open-Meteo API (31 members, free JSON wrapper) |
| Calibration | `src/forecast/calibration.py` | Apply rolling historical bias correction (THE EDGE) |
| Bracket Model | `src/forecast/bracket_model.py` | Convert ensemble → Kalshi bracket probabilities |
| Kalshi API | `src/kalshi/api.py` | REST client with RSA-PSS auth (sync requests) |
| Market Finder | `src/kalshi/markets.py` | Enumerate active weather markets via strike_type field |
| Settlement | `src/engine/settlement.py` | Check settled positions, compute PnL, feed calibration |
| Edge Engine | `src/engine/edge.py` | Compute edge, filter by threshold + confidence |
| Risk Manager | `src/engine/risk.py` | Kelly sizing, limits, dedup, kill switch |
| Executor | `src/engine/executor.py` | Place orders, track fills |
| State Store | `src/state/store.py` | SQLite persistence: trades, positions, calibration |
| Reports | `src/reports/daily.py` | Daily PnL + calibration drift report |
| Main Loop | `src/main.py` | Scheduler, orchestration, kill switch |

## Data Flow (2-hour cycle)

1. **T+0:00** — Scheduler wakes (systemd timer)
2. **T+0:05** — Fetch GFS: latest run, 31 ensemble members, target cities, forecast hours matching Kalshi settlement windows
3. **T+0:15** — Apply calibration: `corrected = raw_gfs + bias_correction[city, horizon, season]`
4. **T+0:16** — Bracket probabilities: `prob[b] = count(corrected ∈ bracket_b) / 31`
5. **T+0:18** — Fetch Kalshi weather markets matching cities/dates
6. **T+0:22** — Compute edge per contract: `model_prob - market_yes_price`
7. **T+0:23** — Filter: `|edge| > 10%` AND `confidence > 70%` AND `0.20 < price < 0.80` AND `days_to_settle > 0.5`
8. **T+0:24** — Risk gate: quarter-Kelly sizing, $2 max, 4 positions max, no dup events
9. **T+0:25** — Execute: place limit orders at best bid
10. **T+0:28** — Log to SQLite
11. **T+0:45** — Poll fills, check settled positions, update PnL, feed calibration

## Calibration Model (Core Edge)

### Problem
Raw GFS ensemble forecasts have systematic biases:
- NWS overpredicts daily highs by 1-2°F on average
- Bias varies by city (coastal vs. continental)
- Bias varies by season (winter vs. summer)
- Longer forecast horizons drift more
- Kalshi markets price against raw forecasts without fully correcting

### Approach
Rolling empirical bias correction per `(city, forecast_horizon, season)` bucket.

Nightly job:
```python
residual = actual_high - predicted_high
bias_correction[bucket] = rolling_mean(residuals, window=90_days)
```

Applied during trading:
```python
corrected_forecast[member] = raw_gfs[member] + bias_correction[city, horizon, season]
bracket_prob[b] = count(corrected_forecast ∈ bracket_b) / 31
```

### Bootstrap
One-time backfill: 2 years of NOAA historical forecast-vs-actual data, seed the calibration tables before Phase 1. Avoids 90-day cold start.

## Risk Parameters (Locked)

```python
BANKROLL = 24.00
MAX_TRADE = 2.00              # 8% per trade
MAX_POSITIONS = 4             # simultaneous
MIN_EDGE = 0.10               # 10% probability differential
MIN_CONFIDENCE = 0.70         # ensemble agreement metric
PRICE_BAND = (0.20, 0.80)     # avoid illiquid tails
STOP_LOSS_DRAWDOWN = 0.40     # halt at -40% ($10 loss)
KELLY_FRACTION = 0.25         # quarter-Kelly
DEDUP_BY_EVENT = True         # no YES+NO on same event
MIN_DAYS_TO_SETTLE = 0.5      # skip if <12h to resolution
```

## Initial Scope

- **Cities:** NYC (`KXHIGHNY`), Chicago (`KXHIGHCHI`)
- **Contract type:** Single-threshold daily high temp contracts (`strike_type = greater` or `less`)
- **Skipped:** `structured` brackets (range bets) — less liquid, Phase 2+
- **Cadence:** Every 2 hours, active 13:00-03:00 UTC
- **Deployment:** Local WSL on awphub, systemd user timer

## Kalshi API Gotchas (discovered during implementation)

| Issue | Resolution |
|---|---|
| Prices are in `*_dollars` fields as string decimals | Parse `yes_ask_dollars` etc. as float |
| Status filter `status="active"` returns 400 | Don't pass status param, filter client-side |
| Ticker suffix (T/B + number) is ambiguous | Use `strike_type` + `floor_strike`/`cap_strike` fields |
| Kalshi signs `/trade-api/v2/...` full path | Include prefix when building signature message |
| `volume_24h_fp` is a string like "500.00" | Parse as float |

## Validation Plan

### Phase 0 — Bootstrap (Day 1)
- Fork suislanchez/polymarket-kalshi-weather-bot as reference
- Backfill 2 years NOAA historical data for NYC + Chicago
- Seed calibration tables
- Unit tests passing
- Integration tests passing on mock data

### Phase 1 — Paper Trading (Days 2-7)
- Full pipeline runs live against real GFS + Kalshi
- Logs intended trades, does NOT place orders
- Success: 30+ paper trades, 0 crashes, pipeline stable for 5 days

### Phase 2 — Micro-Live (Days 8-28)
- Real orders enabled at $24 bankroll
- Paper mode runs in parallel for comparison
- Success gates for Phase 3:
  - Win rate > 55%
  - Live PnL tracks paper PnL within ±$3
  - No unexpected fee drag vs. model predictions

### Phase 3 — Scale (Day 29+)
- Success path: deposit $200, expand to 5 cities, relax caps
- Failure path: diagnose calibration/fee/data issues, iterate
- Hard stop: if 2 iterations fail, regroup on strategy

## Testing Strategy

| Type | Coverage | When |
|---|---|---|
| Unit tests | Calibration math, bracket probs, edge calc, Kelly sizing, risk gates | TDD (write first) |
| Integration tests | Full pipeline on recorded mock data | Before Phase 1 |
| Paper mode | Live data, no orders | Phases 1 + 2 parallel |
| Backtest harness | Replay 90d historical GFS + market data | Before Phase 2 go-live |
| Calibration drift | Daily auto-report on residual trends | Continuous |

## Deployment

- **Host:** Local WSL2 on awphub (existing setup)
- **Path:** project root
- **Python env:** Project-local `.venv`
- **Scheduler:** systemd user timer, trigger every 2h during active window
- **Logs:** `journalctl --user` + SQLite
- **Reports:** `reports/YYYY-MM-DD.md` generated daily at 08:00 UTC
- **Kill switch:** `touch KILL` in project root → clean exit next scan

## Known Risks & Mitigations

| Risk | Mitigation |
|---|---|
| GFS API downtime | Retry with exponential backoff, skip scan if >3 failures |
| Kalshi API auth failure | Log + alert, halt trading until resolved |
| Model calibration wrong → losses | Stop-loss at -40%, daily drift monitoring |
| Liquidity dries up on niche markets | Price band filter ($0.20-$0.80), limit orders only |
| Fee drag exceeds model | Backtest validates vs. 10% edge threshold with fee costs baked in |
| Edge decays as bots enter space | Monitor win rate weekly, retune or pivot if <55% |

## Out of Scope (Phase 1)

- Polymarket integration (Phase 2+)
- Cross-market arbitrage (Phase 2+)
- Additional contract types (precipitation, snow, wind)
- Cities beyond NYC + Chicago
- Live order-book market making
- ML-based calibration (keep it empirical/statistical for now)

## Success Criteria

**Minimum viable validation (end of Phase 2):**
- Bot ran autonomously for 28 days without manual intervention
- 20+ real trades executed
- Win rate ≥ 55%
- Net PnL on $24 bankroll ∈ [-$5, +$10] (validation is signal, not profit)
- Live PnL matches paper PnL within ±$3
- Daily reports generated, calibration stable

**Upgrade trigger:** User deposits $200, bot expands to 5 cities with relaxed caps.

## References

- Fork: https://github.com/suislanchez/polymarket-kalshi-weather-bot
- Open-Meteo Ensemble API: https://open-meteo.com/en/docs/ensemble-api (GFS wrapper, free, JSON)
- Open-Meteo Archive: https://open-meteo.com/en/docs/historical-weather-api (ground truth)
- Open-Meteo Historical Forecast: https://open-meteo.com/en/docs/historical-forecast-api (for backfill)
- NOAA GFS: https://www.nco.ncep.noaa.gov/pmb/products/gfs/
- Kalshi API: https://docs.kalshi.com
- Existing Kalshi API client: `an earlier standalone Kalshi client` (RSA-PSS auth working)
