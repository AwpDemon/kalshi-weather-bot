# Phase 0 Validation Report

**Date:** 2026-04-05
**Mode:** PAPER
**Bankroll:** $24.00 (Kalshi balance $23.45)

## Summary

Bot is built, tested, and generating paper trades against live Kalshi data.
74/74 unit tests pass. End-to-end pipeline validated: Open-Meteo → calibration →
bracket probabilities → edge detection → Kelly sizing → order logging.

## Build Status

| Area | Status | Notes |
|---|---|---|
| Unit tests | ✅ 74 passing | bracket model, calibration, edge, risk, markets, store |
| Open-Meteo ensemble | ✅ Working | 31 members, NYC + Chicago |
| Open-Meteo archive (ground truth) | ✅ Working | Actual daily highs verified |
| Kalshi API auth | ✅ Working | Balance: $23.45 |
| Kalshi market fetch | ✅ Working | 24 contracts (12 per city: 8 brackets + 2 tails) |
| Paper trade execution | ✅ Working | 4 trades logged |
| Calibration backfill | 🟡 In progress | NYC ~213/365 days done; Chicago queued |

## Bugs Found & Fixed During Integration

### 1. Kalshi ticker parsing (ticker → strike_type fields)
The fork's ticker regex (`B` = above, `T` = below) is wrong. Real Kalshi data uses `strike_type` field with values `greater`, `less`, `between`. Rewrote `src/kalshi/markets.py` to use `strike_type` + `floor_strike` + `cap_strike` fields.

### 2. Price field format
Kalshi returns prices in `*_dollars` string fields (e.g., `"0.0400"`), not integer cents as the fork's older API assumed. Updated parser.

### 3. Status filter
`status="active"` as query param returns 400. Must filter client-side on response `status` field.

### 4. Tail contracts outside price band
Single-threshold tail contracts (strike_type greater/less) are naturally priced at extremes (1-17¢). Original design filtered these out. Added `between` bracket support — these are the tradeable middle bins at 20-40¢.

### 5. Confidence filter too strict for brackets
Original 70% "agreement fraction" threshold works for binary tails but not for between-brackets where a 48% model prob can be a HIGH-information prediction. Lowered to 55% and relied on 10% edge filter to catch noise.

### 6. Floating-point edge comparison
`edge < 0.10` fails for 0.09999...98. Added `+ 1e-9` tolerance.

### 7. Same-day trades too risky
GFS forecast has less edge vs. market on same-day contracts (market has fresher data). Tightened `MIN_DAYS_TO_SETTLE = 1.0` to only trade tomorrow+.

## Paper Trades Placed (initial 2 scans)

| Ticker | Side | Qty | Entry | Cost | Edge | Status |
|---|---|---|---|---|---|---|
| KXHIGHCHI-26APR05-B52.5 | NO | 3 | $0.60 | $1.80 | +27.1% | open (today, will settle) |
| KXHIGHNY-26APR06-T54 | YES | 3 | $0.19 | $0.57 | +10.0% | open (tomorrow) |
| KXHIGHNY-26APR05-T60 | NO | 11 | $0.17 | $1.87 | +66.9% | open (today) |
| KXHIGHCHI-26APR06-B51.5 | NO | 2 | $0.82 | $1.64 | +13.0% | open (tomorrow) |

Total paper deployed: **$5.88 / $24.00 bankroll** (24.5% utilization, 4/4 positions)

## Calibration Observations

From 213 NYC historical residuals (April-November 2025):
- **Mean residual: ~-1.5°F** (forecast runs WARMER than actual on average)
- This is the OPPOSITE direction from the "NWS warm bias" hypothesis, BUT a
  systematic bias in EITHER direction is exploitable
- Spring-summer residuals larger in magnitude than fall
- Will complete 365-day history then backfill Chicago

**Implication:** Calibration will subtract ~1.5°F from GFS forecasts before
comparing to Kalshi markets. This should improve edge detection once backfill
completes and the calibration is live.

## Current Filter Config (after tuning)

| Parameter | Value | Rationale |
|---|---|---|
| MIN_EDGE | 10% | covers ~5% fee drag + buffer |
| MIN_CONFIDENCE | 55% | loosened from 70% (brackets need it) |
| PRICE_BAND | [0.10, 0.90] | loosened from [0.20, 0.80] |
| MAX_TRADE_USD | $2.00 | 8% per trade on $24 bankroll |
| MAX_POSITIONS | 4 | diversify across 4 signals max |
| MIN_DAYS_TO_SETTLE | 1.0 day | skip same-day (no GFS edge) |
| KELLY_FRACTION | 0.25 | quarter-Kelly |

## Phase 1 Readiness

**Ready for continuous paper trading.** Recommended next steps:

1. Let backfill finish (Chicago still needed)
2. Wait 1-3 days for first paper trades to settle
3. Review settled trades: did edges materialize?
4. Enable continuous loop (`python -m src.main`)
5. Let it run for 5-7 days
6. Re-assess after 30+ settled trades

## Phase 2 Gate (before depositing real $200)

- [ ] 30+ settled paper trades
- [ ] Win rate ≥ 55%
- [ ] No pipeline crashes over 5+ days
- [ ] Live PnL within ±$3 of paper (once live trades settle)

---

*Generated autonomously during build session 2026-04-05.*
