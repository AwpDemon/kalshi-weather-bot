# Kalshi Weather Bot — Deployment Status

## Current Status

| Item | Status |
|---|---|
| Bot process | **RUNNING** (nohup, PID in `data/bot.pid`) |
| Mode | **PAPER** (BOT_MODE=paper) |
| Systemd user service | **PENDING** — requires WSL restart (see below) |
| Linger | **PENDING** — requires WSL restart |

---

## Why Systemd Isn't Active Yet

WSL2 was running without systemd as PID 1. The fix has been applied:

`/etc/wsl.conf` now contains:
```ini
[boot]
systemd=true
```

**Action required (one-time, from PowerShell on the Windows host):**
```powershell
wsl --shutdown
# Wait ~5 seconds, then open WSL again
wsl
```

After the restart, systemd will be PID 1 and the unit files will activate automatically.

---

## Nohup Fallback (Active Right Now)

The bot is currently running via nohup. This survives terminal disconnects but **not WSL shutdowns or Windows reboots**.

| Command | Purpose |
|---|---|
| `bash deploy/start-bot.sh` | Start bot in background |
| `kill $(cat data/bot.pid) && rm data/bot.pid` | Stop bot |
| `tail -f data/bot-nohup.log` | Watch live logs |
| `kill -0 $(cat data/bot.pid)` | Check if process is alive (exit 0 = alive) |

---

## After WSL Restart — Activate Systemd Services

Run these once after `wsl --shutdown` + reopen:

```bash
# Enable linger so services survive logout
sudo loginctl enable-linger $USER

# Reload and enable
systemctl --user daemon-reload
systemctl --user enable --now kalshi-weather-bot.service
systemctl --user enable --now kalshi-weather-report.timer
```

### Verify after enabling

```bash
systemctl --user status kalshi-weather-bot.service --no-pager -l
systemctl --user status kalshi-weather-report.timer --no-pager -l
journalctl --user -u kalshi-weather-bot.service --no-pager -n 30
```

---

## Systemd Unit Files (installed, ready to use post-restart)

Location: `~/.config/systemd/user/`

- `kalshi-weather-bot.service` — continuous loop, Restart=on-failure, RestartSec=30
- `kalshi-weather-report.service` — oneshot daily report generator
- `kalshi-weather-report.timer` — fires daily at 08:00 UTC

Source copies in `deploy/`.

---

## Log Locations

| Log | Path |
|---|---|
| Nohup log (current) | `data/bot-nohup.log` |
| Systemd journal (post-restart) | `journalctl --user -u kalshi-weather-bot.service` |
| Bot SQLite DB | `data/bot.db` |
| File log | `data/bot.log` |

---

## Operational Commands

```bash
# Graceful stop (kill switch — bot exits after current scan)
touch KILL

# Hard stop (nohup mode)
kill $(cat data/bot.pid) && rm data/bot.pid

# Hard stop (systemd mode)
systemctl --user stop kalshi-weather-bot.service

# Restart (systemd mode)
systemctl --user restart kalshi-weather-bot.service

# View last 50 log lines (systemd mode)
journalctl --user -u kalshi-weather-bot.service --no-pager -n 50

# Run single scan manually
.venv/bin/python -m src.main scan

# Generate daily report manually
.venv/bin/python -m src.reports.daily
```

---

## First Scan Output (2026-04-05 19:54 UTC)

```
INFO main: KALSHI WEATHER BOT starting (PAPER MODE)
INFO main: SCAN @ 2026-04-05T19:54:44.048961+00:00
INFO main: Mode: PAPER
INFO main: Bankroll: $23.45 (start=$24.00)
INFO src.kalshi.markets: Fetched 12 active contracts for nyc (KXHIGHNY)
INFO src.kalshi.markets: Fetched 12 active contracts for chicago (KXHIGHCHI)
INFO src.kalshi.markets: Total: 24 weather contracts across 2 cities
INFO src.forecast.openmeteo: Forecast nyc/2026-04-06: high=55.4±1.5°F (31 members)
INFO src.forecast.openmeteo: Forecast nyc/2026-04-05: high=63.4±2.6°F (31 members)
INFO src.forecast.openmeteo: Forecast chicago/2026-04-06: high=48.2±1.4°F (31 members)
INFO src.forecast.openmeteo: Forecast chicago/2026-04-05: high=49.6±1.6°F (31 members)
INFO main: SCAN DONE: 24 contracts, 0 signals, 0 passed filters, 0 placed
INFO main: Sleeping 7200s
```

Scan completed without errors. 24 contracts fetched, 31-member GFS ensemble working, sleeping 2 hours until next scan.

---

## Issues Encountered

| Issue | Resolution |
|---|---|
| `systemctl --user` fails: "No such file or directory" | WSL not booting with systemd. Added `[boot] systemd=true` to `/etc/wsl.conf`. Requires `wsl --shutdown` from PowerShell. |
| `sudo loginctl enable-linger` blocked | Not attempted — requires systemd to be PID 1 first. Run after WSL restart. |
| CRLF line endings in `start-bot.sh` | Stripped with `sed -i 's/\r//'` — script runs correctly now. |

---

*Generated 2026-04-05*
