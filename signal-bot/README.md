# SM7X signal bot

Reads the Futures trades on the waqarzaka.net dashboard and posts changes to
Telegram: new signals, TP/SL changes, and closed trades.

It runs on the Oracle server (`ubuntu@92.5.3.130`, folder `~/signal-bot`) under a
systemd timer every 2 minutes. This Mac folder holds the code and is used to
sign in to the dashboard again when needed. It never sends anything itself.

| File | Role |
|---|---|
| `dashboard_reader.py` | Opens the dashboard in headless Chromium and reads the tables |
| `signal_bot.py` | Compares with `futures_state.json` and sends one post per change |
| `telegram_alert.py` | Sends to Telegram; `telegram_delivery.sqlite` blocks duplicates |
| `run.sh` | Runs one check |
| `deploy/sm7x-signal-bot.{service,timer}` | systemd units on the server |

Secrets live only on the server (and never in Git): `bot.env` (bot token, chat)
and `session.json` (dashboard sign-in). On this Mac, `chrome-profile/` holds the
sign-in and the token stays in the Keychain.

## Everyday commands (on the server)

    ssh -i ~/.ssh/sm7x_oracle ubuntu@92.5.3.130
    journalctl -u sm7x-signal-bot -n 30 --no-pager -o cat   # what it did
    systemctl list-timers sm7x-signal-bot.timer              # next run
    sudo systemctl stop sm7x-signal-bot.timer                # pause
    sudo systemctl start sm7x-signal-bot.timer               # resume

## Sign in again ("Not signed in" in the log)

On this Mac, from this folder:

    .venv/bin/python dashboard_reader.py --login            # sign in, close window
    .venv/bin/python dashboard_reader.py --export-session   # writes session.json
    scp -i ~/.ssh/sm7x_oracle session.json ubuntu@92.5.3.130:signal-bot/session.json

## Post to the channel instead of the private chat

1. In Telegram, make `@sm7xtradingfamily_bot` an admin of the channel with Post Messages.
2. On the server, empty `TELEGRAM_CHAT=` in `~/signal-bot/bot.env`.
3. Check it: `cd ~/signal-bot && set -a && . ./bot.env && set +a && .venv/bin/python telegram_alert.py --check`

## Update the code

Edit here, then copy the changed `.py` files to the server, for example:

    scp -i ~/.ssh/sm7x_oracle signal_bot.py ubuntu@92.5.3.130:signal-bot/

## Notes

- `SIGNAL_TZ=Asia/Karachi`: the dashboard shows times in the browser's zone, and
  trade keys include those times. Keep this setting, or every trade will look new.
- More than 5 "new" closures in one run is treated as a mistake and nothing is sent.
- Only the first page of closed trades is read. That's fine at 2-minute checks.
