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
4. Bot engine: market data, signals, risk limits, orders
5. Dashboard: layout and pages (done); live trades, figures and bot controls
   (after step 4)

## Accounts

Creating an account saves a row in the `users` table: a unique account ID
(like `SM7X-8F3K2QPW`), name, email, and the password as an Argon2 hash. The
password itself is never stored. Tables are created automatically when the
backend starts.

Logging in adds a row to the `sessions` table and sets an httpOnly cookie in
the browser, valid for 7 days (`SESSION_DAYS`). The browser keeps the user
logged in across reloads; logging out deletes the session and disconnects
every exchange (see Exchange connections). On a real server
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

## Exchange connections

On the Exchanges page the user pastes an API key and secret. The backend then:

1. Asks the exchange about the key (Bybit: `GET /v5/user/query-api`). A wrong
   key or secret is rejected with a message that says which.
2. Refuses a key that can withdraw or transfer funds, and a read-only key
   (the bot could not trade with it).
3. Saves the key and secret in the `exchange_connections` table, encrypted
   with `EXCHANGE_ENCRYPTION_KEY` from `backend/.env`. Only the last 4
   characters of the key are kept readable, to tell keys apart.

One key is kept per user and exchange; connecting again replaces it, and
Disconnect deletes it. Logging out also deletes the user's saved keys, so the
exchange must be connected again after the next login. The key and secret are never sent back to the browser.

Keep `EXCHANGE_ENCRYPTION_KEY` secret and backed up. If it is lost or changed,
saved exchange keys cannot be read and every exchange must be connected again.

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
