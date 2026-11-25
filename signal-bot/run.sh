#!/bin/sh
# One check: read the dashboard, post any changes to Telegram.
cd "$(dirname "$0")" || exit 1
echo "--- $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
exec .venv/bin/python signal_bot.py --fetch "$@"
