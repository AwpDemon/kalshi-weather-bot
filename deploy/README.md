# Systemd Deployment

Two units are provided:

| File | Purpose |
|---|---|
| `kalshi-weather-bot.service` | Continuous trading loop, restarts on failure |
| `kalshi-weather-report.service` | One-shot daily report runner |
| `kalshi-weather-report.timer` | Fires the report service at 08:00 UTC daily |

## Install

```bash
# Copy units to systemd user directory
cp deploy/kalshi-weather-bot.service     ~/.config/systemd/user/
cp deploy/kalshi-weather-report.service  ~/.config/systemd/user/
cp deploy/kalshi-weather-report.timer    ~/.config/systemd/user/

# Reload systemd user daemon
systemctl --user daemon-reload

# Enable + start the bot (starts now, survives reboots)
systemctl --user enable --now kalshi-weather-bot.service

# Enable + start the report timer
systemctl --user enable --now kalshi-weather-report.timer
```

## Check Status

```bash
systemctl --user status kalshi-weather-bot.service
systemctl --user status kalshi-weather-report.timer
```

## View Logs

```bash
# Follow live bot output
journalctl --user -u kalshi-weather-bot -f

# Last 100 lines
journalctl --user -u kalshi-weather-bot -n 100

# Report run history
journalctl --user -u kalshi-weather-report
```

## Stop / Restart

```bash
# Graceful stop via kill switch (preferred — waits for scan to finish)
touch KILL

# Hard stop via systemd
systemctl --user stop kalshi-weather-bot.service

# Restart after config change
systemctl --user restart kalshi-weather-bot.service
```

## Notes

- The `.env` file at the project root is loaded as `EnvironmentFile` — keep it present
  and readable (`chmod 600 .env` recommended).
- `Restart=on-failure` with a 30-second delay covers transient network or API errors.
- `Persistent=true` on the timer means the report fires immediately on next boot if it
  was missed (e.g. machine was off at 08:00 UTC).
- WSL2: `loginctl enable-linger $USER` is required for user services to run without an
  active login session:
  ```bash
  loginctl enable-linger $USER
  ```
