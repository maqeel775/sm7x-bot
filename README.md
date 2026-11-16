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
│       ├── deps.py         get_current_user: protects routes that need a login
│       ├── models/         Database tables: user.py, session.py
│       ├── schemas/        What each API route accepts and returns
│       └── routers/        API routes: health.py, auth.py (register, login,
│                           me, logout)
└── frontend/
    ├── vite.config.js      Sends /api calls to the backend, loads Tailwind
    └── src/
        ├── main.js         Starts the Vue app
        ├── App.vue
        ├── assets/         main.css (SM7X theme), globe.jpg (login background)
        ├── components/     BrandLogo, TradingChart, app/NavIcon (icons)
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

Figures, trades and exchange lists stay empty until the exchange connection
and bot engine are built; no sample numbers are shown.

## Build plan

1. **Project setup** (done), old front page ported and login page designed (done)
2. Accounts: create account, login, stay logged in, logout (done)
3. Connect exchange: save and verify API key and secret
4. Bot engine: market data, signals, risk limits, orders
5. Dashboard: layout and pages (done); live trades, figures and bot controls
   (after steps 3 and 4)

## Accounts

Creating an account saves a row in the `users` table: a unique account ID
(like `SM7X-8F3K2QPW`), name, email, and the password as an Argon2 hash. The
password itself is never stored. Tables are created automatically when the
backend starts.

Logging in adds a row to the `sessions` table and sets an httpOnly cookie in
the browser, valid for 7 days (`SESSION_DAYS`). The browser keeps the user
logged in across reloads; logging out deletes the session. On a real server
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
