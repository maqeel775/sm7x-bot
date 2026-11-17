# SM7X Bot

Automated exchange trading bot.

| Part | Technology | Folder | Port |
|---|---|---|---|
| Frontend | Vue 3 (Vite, Vue Router, Pinia) | `frontend/` | 5173 |
| Backend and bot | Python (FastAPI, SQLAlchemy) | `backend/` | 8000 |
| Database | PostgreSQL | `docker-compose.yml` | 5432 |

## What you need installed

- **Node.js** 22.18 or newer (`node -v`)
- **Python** 3.11 or newer (`python3 --version`)
- **Docker Desktop** (for PostgreSQL), or PostgreSQL from Homebrew (see the end of this file)

## Setup steps

Open Terminal in this folder. Each step uses its own Terminal tab, because the
backend and frontend keep running.

### Step 1: Start PostgreSQL

```bash
docker compose up -d
```

This creates a database called `sm7x` with user `sm7x`. It keeps running in the background.

### Step 2: Start the backend

```bash
cd backend
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -c "from cryptography.fernet import Fernet; print('EXCHANGE_ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
```

The last command prints one line. Paste it into `backend/.env`, replacing the empty
`EXCHANGE_ENCRYPTION_KEY=` line (skip this if your `.env` already has a value there).
Then start the backend:

```bash
uvicorn app.main:app --reload --reload-dir app --port 8000
```

Check: open http://localhost:8000/api/health. It should show `{"status":"ok","database":"ok"}`.

### Step 3: Start the frontend

In a new Terminal tab:

```bash
cd frontend
npm install
npm run dev
```

### Step 4: Confirm everything is connected

Open http://localhost:5173/setup. It should show **Connected** for Frontend, Backend
and Database. The app itself starts at http://localhost:5173 (login page).

## Next time

Only the start commands are needed:

```bash
docker compose up -d
cd backend && source .venv/bin/activate && uvicorn app.main:app --reload --reload-dir app --port 8000
cd frontend && npm run dev
```

## Folder map

```
SM7X BOT/
├── docker-compose.yml      PostgreSQL for local development
├── backend/
│   ├── .env.example        Settings template: database address, allowed frontend
│   ├── .env                Your local copy (you create it in step 2)
│   ├── requirements.txt    Python packages
│   └── app/
│       ├── main.py         Starts the API
│       ├── config.py       Reads .env
│       ├── database.py     PostgreSQL connection
│       ├── security.py     Password hashing, account IDs, session tokens
│       ├── crypto.py       Encrypts exchange API keys before they are saved
│       ├── deps.py         get_current_user: protects routes that need a login
│       ├── exchanges/      One client per exchange: bybit.py (signing, key check)
│       ├── models/         Database tables: user.py, session.py, exchange.py
│       ├── schemas/        What each API route accepts and returns
│       └── routers/        API routes: health.py, auth.py (register, login,
│                           me, logout), exchanges.py (list, connect, remove)
└── frontend/
    ├── vite.config.js      Sends /api calls to the backend, loads Tailwind
    ├── public/guides/      bybit-api-key.mp4: the API key video guide
    └── src/
        ├── main.js         Starts the Vue app
        ├── App.vue
        ├── assets/         main.css (SM7X theme), globe.jpg (login background)
        ├── components/     BrandLogo, TradingChart, app/NavIcon (icons),
        │                   app/RiskWarningModal (after login),
        │                   app/ApiKeyGuideModal (video guide on Exchanges)
        ├── content/        Shared text: help.js, risk.js
        ├── layouts/        AppLayout.vue: sidebar and page frame after login
        ├── router/         Page routes
        ├── services/api.js All calls to the backend go through here
        ├── stores/         Shared state: auth.js (login), trading.js (exchanges,
        │                   bot), system.js (setup check)
        └── views/          LoginView.vue (/ , first page), SetupView.vue (/setup)
            └── app/        Pages after login, under /dashboard:
                            Overview, Exchanges, Bot, Trades, Help
```

## Pages after login

| Address | Page |
|---|---|
| `/dashboard` | Overview: bot status, setup progress, figures, chart, exchanges, recent trades |
| `/dashboard/exchanges` | Connect an exchange with an API key and secret |
| `/dashboard/bot` | Start and stop the bot |
| `/dashboard/trades` | Trade history |
| `/dashboard/help` | API key steps, common questions, risk warning |

Figures and trades stay empty until the bot engine is built; no sample numbers
are shown.

## Build plan

1. **Project setup** (done), old front page ported and login page designed (done)
2. Accounts: create account, login, stay logged in, logout (done)
3. Connect exchange: save and verify API key and secret (done for Bybit;
   WEEX and BingX still to do)
4. Bot engine: market data, signals, risk limits, orders (built; testnet)
5. Dashboard: layout and pages (done); live trades, figures and bot controls
   (after step 4)

## Accounts

Creating an account saves a row in the `users` table: a unique account ID
(like `SM7X-8F3K2QPW`), name, email, and the password as an Argon2 hash. The
password itself is never stored. Tables are created automatically when the
backend starts.

Logging in adds a row to the `sessions` table and sets an httpOnly cookie in
the browser, valid for 7 days (`SESSION_DAYS`). The browser keeps the user
logged in across reloads; logging out deletes the session. The exchange
connection stays, so a running bot keeps trading. On a real server
(HTTPS) set `SESSION_COOKIE_SECURE=true` in `backend/.env`.

See the saved accounts:

```bash
"$(brew --prefix postgresql@17)/bin/psql" "postgresql://sm7x:sm7x_dev_password@localhost:5432/sm7x" \
  -c "select id, account_id, name, email, created_at from users order by id;"
```

After pulling in new backend code, install any new packages before starting it:

```bash
cd backend && source .venv/bin/activate && pip install -r requirements.txt
```

## The trading bot

The bot runs as its own process next to the API. Start it in a third terminal,
from the `backend` folder with the virtual environment active:

```bash
python -m app.bot
```

Leave it running. It checks every 5 seconds and scans the pairs after each
1-minute candle closes. The Bot page shows the last scan and warns if there has
been none for 12 minutes. Restart it after changing bot settings or code.

**Rules** (each number is a setting in `backend/.env`, see `.env.example`):

| Rule | Default |
|---|---|
| Pairs | Top 50 USDT perpetuals by 24h volume, reloaded every 6 hours |
| Signal | 1-hour close above EMA 50 (longs) or below (shorts); 1-minute EMA 9 crosses EMA 21 that way (`BOT_CANDLE_MINUTES`); RSI 50 to 70 (longs) or 30 to 50 (shorts); volume above its 20-candle average |
| Size | 5% of Unified Trading equity as margin, isolated, 5x leverage |
| Exits | Take profit targets 0.20% of position notional after account taker fees and a 0.02% cost allowance; stop 1x ATR but at least 0.4%. Targets use the actual average fill and tick rounding. Excess slippage and funding can reduce realized profit. |
| Trailing stop | Bybit trails by a fixed price distance equal to 0.05% of entry after fees, cost allowance, trailing distance and a 0.02% net lock are covered (about a 0.20% favorable move at 0.055% fees per side). Failed setup retries on subsequent polls. |
| Time limit | None by default (`BOT_MAX_HOLD_MINUTES`); positions close by take-profit, stop or trailing stop |
| Positions | At most 2 open at once, one per pair |
| Daily target | None by default (`BOT_MIN_TRADES_PER_DAY`); the daily Telegram summary reports the count |

Starting the bot switches the Bybit account to isolated margin. Logging out
leaves the bot running; Disconnect is refused while the bot runs or has open
positions. The bot only trades on Bybit's main site when `BOT_LIVE_TRADING=true`.

Everything is stored in PostgreSQL: `bots` (status), `bot_trades` (every
position with entry, exit, profit and the indicator values behind it),
`bot_events` (signals, orders, closes, errors, Telegram messages) and
`telegram_links`.

### Telegram alerts

1. In Telegram, open @BotFather, send `/newbot` and follow the steps.
2. Copy the token it gives you into `TELEGRAM_BOT_TOKEN` in `backend/.env`,
   then restart the backend and the bot worker.
3. Each user opens **Bot → Link Telegram** in SM7X and presses Start in Telegram.

They then get a message for every trade opened (pair, side, price) and closed
(pair, price, profit or loss), and a daily summary.

## Exchange connections

On the Exchanges page the user pastes an API key and secret. The backend then:

1. Asks the exchange about the key (Bybit: `GET /v5/user/query-api`). A wrong
   key or secret is rejected with a message that says which.
2. Refuses a key that can withdraw funds, and a read-only key (the bot could
   not trade with it). A key that can transfer funds between Bybit accounts is
   refused on the main site and accepted on testnet only, where it lets the
   Overview show the Funding balance. Each time the Overview loads its figures,
   the key's permissions are checked again and a warning appears if they have
   been widened on Bybit since it was connected.
3. Saves the key and secret in the `exchange_connections` table, encrypted
   with `EXCHANGE_ENCRYPTION_KEY` from `backend/.env`. Only the last 4
   characters of the key are kept readable, to tell keys apart.

One key is kept per user and exchange; connecting again replaces it, and
Disconnect deletes it (refused while the bot is running or has open
positions). Logging out keeps the key, so a running bot keeps trading. The key and secret are never sent back to the browser.

Keep `EXCHANGE_ENCRYPTION_KEY` secret and backed up. If it is lost or changed,
saved exchange keys cannot be read and every exchange must be connected again.

The Overview balance comes from the Unified Trading account (what the bot can
trade with) when `SHOW_UNIFIED_TRADING_BALANCE=true`, which is the setting for
live use. With `false`, for local testing, it shows the Funding account, which
needs a testnet key with Account Transfer permission.

Bybit's main site is used by default. For testnet or demo trading keys, set
`BYBIT_BASE_URL` in `backend/.env` (see `.env.example`) and restart the backend.

| Route | What it does |
|---|---|
| `GET /api/exchanges` | The logged-in user's connected exchanges |
| `POST /api/exchanges` | Check a key with the exchange and save it |
| `DELETE /api/exchanges/{id}` | Remove a saved key |

## If something says Not connected

| Problem | Fix |
|---|---|
| Backend: Not connected | Step 2 is not running, or port 8000 is used by another program |
| Database: Not connected | Run `docker compose ps`. The `sm7x-db` container should be `healthy` |
| Port 5432 already in use | Another PostgreSQL is running on your Mac. Stop it, or change the port in `docker-compose.yml` and `backend/.env` |

## PostgreSQL without Docker (Homebrew)

```bash
brew install postgresql@17
brew services start postgresql@17
PG="$(brew --prefix postgresql@17)/bin"
"$PG/psql" postgres -c "CREATE USER sm7x WITH PASSWORD 'sm7x_dev_password';"
"$PG/psql" postgres -c "CREATE DATABASE sm7x OWNER sm7x ENCODING 'UTF8' TEMPLATE template0;"
```

The password in `backend/.env` and `docker-compose.yml` is for local development only.
Use a different, strong one on a real server.

### Cross-exchange paper experiment

From the backend directory, run `.venv/bin/python -m app.bot.lead_lag --seconds 120 --output quotes.csv.gz`.
This standalone experiment reads public Binance USDⓈ-M and Bybit linear perpetual quotes for BTC, ETH and SOL.
The compressed CSV records best bid, ask, available size, exchange time and local receipt time in arrival order.
Use `.venv/bin/python -m app.bot.lead_lag --replay quotes.csv.gz` to reproduce the report.

The model compares six distinct Binance midpoint updates within two seconds against the Bybit quote observed at the start of that move. Its target assumes Bybit repeats the leader's percentage move. It simulates a 100 USDT entry only if the remaining gap covers modeled fees (0.055% per side) and slippage (0.01% per side) at both signal and fill checks. Each order uses a subsequent Bybit quote after at least 250 ms and checks displayed size. Two slots include pending entries. Exits use the projected target, a 0.15% adverse move or a five-second signal timeout. The report includes closed trades and outstanding orders separately. These are model assumptions; six daily trades is a frequency target to evaluate with full-day captures. This module uses public feeds and runs independently of the dashboard worker.

With `BOT_TRAILING_PROFIT=true`, the worker removes the fixed TP after Bybit accepts the native trailing stop. The 0.20% net target becomes a displayed milestone. The trailing stop can close before or beyond this milestone. A failed setup keeps the fixed TP and retries. The fixed stop still protects the position before trailing activation.

Position sizing uses `BOT_RISK_PERCENT=0.05` of current equity as an estimated stop-loss budget. Quantity is rounded down after allowing for the fixed stop distance, both taker fees and `BOT_RISK_SLIPPAGE_PERCENT=0.15` of entry notional. Margin and exchange order-size limits still cap quantity; an order below the exchange minimum is skipped. Actual gaps, excess slippage and funding can exceed the estimate. Smaller quantity also reduces dollar profits. The dashboard shows the risk estimate from the actual average fill.
