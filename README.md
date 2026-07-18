# kalshi-weather-bot

[![ci](https://github.com/AwpDemon/kalshi-weather-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/AwpDemon/kalshi-weather-bot/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.12-blue)
![tests](https://img.shields.io/badge/tests-98%20passing-green)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Autonomous trading bot that exploits systematic warm bias (~1-2°F) in NWS temperature
forecasts to trade Kalshi daily temperature bracket contracts. Fetches 31-member NOAA
GFS ensemble data from Open-Meteo, applies a rolling empirical bias-correction layer,
computes bracket probabilities, and places limit orders when model probability diverges
from the Kalshi market price by more than 10% after fee drag. Runs every 2 hours
(13:00-03:00 UTC) on a deliberately tiny bankroll during Phase 1 paper validation.

Full design rationale: [`docs/superpowers/specs/2026-04-05-kalshi-weather-bot-design.md`](docs/superpowers/specs/2026-04-05-kalshi-weather-bot-design.md)

**Provenance:** the idea of trading Kalshi weather markets off GFS ensembles came from
[suislanchez/polymarket-kalshi-weather-bot](https://github.com/suislanchez/polymarket-kalshi-weather-bot)
(MIT), which I used as a reference. This implementation is a ground-up rebuild: the
market parser was rewritten for Kalshi's current API (`strike_type` fields, dollar-string
prices — see [VALIDATION.md](VALIDATION.md) for the integration bugs that forced it),
and the calibration layer, bracket probability model, Kelly sizing, settlement feedback
loop, and test suite are new.

---

## Phase 1 Results (10 days of paper trading)

24 trades placed across NYC + Chicago (Apr 5–15, 2026), 20 settled:

| Metric | Value |
|---|---|
| Record | 9 W / 11 L (45% win rate) |
| Net PnL | **+$3.89** on ~$39.75 deployed (~+9.8%) |
| Scans | 125 (every 2 h) |
| Calibration residuals stored | 729 station-days |

The win rate being under 50% while PnL is positive is the point of the strategy: the
edge filter only fires when the model's probability diverges >10% from the market price,
so wins are structurally larger than losses. 20 settled trades is far too small a sample
to claim the edge is real — that's why Phase 1 exists. The Phase 2 gate (live capital)
requires a >55% win rate and live-vs-paper PnL tracking within ±$3 over 20+ real trades
before any real money moves.

---

## Quick Start

```bash
git clone <repo> kalshi-weather-bot
cd kalshi-weather-bot
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Configure credentials
cp .env.example .env          # if provided, or create manually
# .env contents:
#   KALSHI_API_KEY_ID=<your key id>
#   KALSHI_PRIVATE_KEY_PATH=kalshi_private_key.pem
#   BOT_MODE=paper
#   BANKROLL=24.00

# Run tests (98/98 should pass)
python -m pytest tests/ -v

# Dry-run connectivity check
python scripts/test_connectivity.py

# Backfill 2 years of calibration data (run once before first live scan)
python scripts/backfill_calibration.py

# Single scan (debug)
python -m src.main scan

# Continuous loop
python -m src.main
```

---

## Architecture

```
Open-Meteo GFS (31 members)
    └─> calibration.py   (rolling bias correction — the edge)
        └─> bracket_model.py  (ensemble → bracket probabilities)
            └─> edge.py       (model prob vs. Kalshi market price)
                └─> risk.py   (quarter-Kelly sizing, position limits)
                    └─> executor.py  (limit orders, paper/live)
                        └─> store.py      (SQLite: trades, PnL, residuals)

Kalshi API (RSA-PSS auth)
    └─> markets.py       (fetch + parse active weather contracts)

main.py     — 2-hour scheduler, orchestration, kill switch
settlement.py — post-settlement PnL + calibration feedback
reports/daily.py — daily markdown report at 08:00 UTC
```

---

## Directory Layout

```
kalshi-weather-bot/
├── src/
│   ├── config.py               # all settings (bankroll, risk params, cities)
│   ├── main.py                 # main loop + single-scan entry point
│   ├── kalshi/
│   │   ├── api.py              # REST client, RSA-PSS auth
│   │   └── markets.py          # weather contract fetching + parsing
│   ├── forecast/
│   │   ├── openmeteo.py        # GFS ensemble via Open-Meteo API
│   │   ├── calibration.py      # rolling NWS bias correction
│   │   └── bracket_model.py    # bracket probability math
│   ├── engine/
│   │   ├── edge.py             # edge computation + filters
│   │   ├── risk.py             # Kelly sizing + stop-loss
│   │   ├── executor.py         # order placement (paper/live)
│   │   └── settlement.py       # PnL tracking after settlement
│   ├── state/
│   │   └── store.py            # SQLite persistence
│   └── reports/
│       └── daily.py            # markdown daily report
├── scripts/
│   ├── backfill_calibration.py # bootstrap 2 years of residuals
│   └── test_connectivity.py    # dry-run API/network test
├── tests/                      # pytest unit tests (98 tests)
├── deploy/                     # systemd user service files
├── data/                       # SQLite DB + log (gitignored)
├── reports/                    # generated daily reports (gitignored)
├── docs/superpowers/specs/     # design spec
├── requirements.txt
├── .env                        # secrets (gitignored)
└── kalshi_private_key.pem      # RSA private key (gitignored)
```

---

## Commands

| Task | Command |
|---|---|
| Run tests | `python -m pytest tests/ -v` |
| Single scan | `python -m src.main scan` |
| Continuous loop | `python -m src.main` |
| Backfill calibration | `python scripts/backfill_calibration.py` |
| Daily report (manual) | `python -m src.reports.daily` |
| Check logs | `journalctl --user -u kalshi-weather-bot -f` |
| View DB | `sqlite3 data/bot.db` |

---

## Paper vs. Live Mode

Controlled by `BOT_MODE` in `.env`:

```bash
BOT_MODE=paper   # logs intended trades, places NO orders (default)
BOT_MODE=live    # places real orders against Kalshi
```

In paper mode the full pipeline runs — GFS fetch, calibration, edge calc, sizing — but
`executor.py` short-circuits before the API order call and logs a `paper_placed` record
instead. Switch to `live` only after Phase 1 validation criteria are met (see design spec).

---

## Kill Switch

Create a `KILL` file in the project root to stop the bot cleanly after the current scan
completes:

```bash
touch KILL
```

Remove it to re-enable:

```bash
rm KILL
```

---

## Systemd Deployment

See [`deploy/README.md`](deploy/README.md) for installing the continuous bot service and
daily report timer as systemd user units.

---

## Risk Disclaimer

This bot places real money wagers on prediction markets. Past calibration performance does
not guarantee future returns. The $24 initial bankroll is intentionally small for Phase 1
signal validation. Do not scale capital until Phase 2 success gates are met (see design
spec: win rate >55%, live PnL within ±$3 of paper over 20+ trades). The author accepts
no liability for financial losses.
