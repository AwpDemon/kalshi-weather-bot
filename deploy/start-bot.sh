#!/usr/bin/env bash
# Nohup-based launcher for kalshi-weather-bot
# Use this when systemd user services are unavailable (WSL2 without systemd=true).
# After enabling systemd (wsl.conf [boot] systemd=true + WSL restart), prefer
# the systemd unit files instead.

set -e

BOTDIR="${BOTDIR:-$HOME/kalshi-weather-bot}"
PYTHON="$BOTDIR/.venv/bin/python"
LOGFILE="$BOTDIR/data/bot-nohup.log"
PIDFILE="$BOTDIR/data/bot.pid"

mkdir -p "$BOTDIR/data"

if [ -f "$PIDFILE" ]; then
    OLD_PID=$(cat "$PIDFILE")
    if kill -0 "$OLD_PID" 2>/dev/null; then
        echo "Bot already running (PID $OLD_PID). Aborting."
        exit 1
    else
        echo "Stale PID file found (PID $OLD_PID not running). Removing."
        rm -f "$PIDFILE"
    fi
fi

# Load .env
set -a
# shellcheck disable=SC1091
source "$BOTDIR/.env"
set +a

cd "$BOTDIR"

echo "Starting kalshi-weather-bot in background..."
nohup "$PYTHON" -m src.main >> "$LOGFILE" 2>&1 &
BOT_PID=$!
echo "$BOT_PID" > "$PIDFILE"
echo "Bot started (PID $BOT_PID). Logs: $LOGFILE"
echo "To stop:  kill \$(cat $PIDFILE) && rm $PIDFILE"
echo "To watch: tail -f $LOGFILE"
