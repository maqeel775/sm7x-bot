# Oracle deployment

Target: `sm7x-bot`, Frankfurt AD-2, Ubuntu 24.04 ARM, A1 1 OCPU / 6 GB.

The Compose stack runs PostgreSQL 17, API, worker and compiled Vue dashboard.
Only the web proxy binds a host port, on loopback 8080. Put a TLS reverse proxy
in front before exposing the dashboard. Set SESSION_COOKIE_SECURE=true and
CORS_ORIGINS to the final HTTPS origin in .env.backend.

Secrets (ignored by Git):
- .env.database: POSTGRES_USER=sm7x, POSTGRES_DB=sm7x, strong POSTGRES_PASSWORD
- .env.backend: copy local backend settings, preserve EXCHANGE_ENCRYPTION_KEY,
  and change DATABASE_URL to the deployment database host `db` and its password.

Do not run the local and remote workers concurrently. Build the frontend locally,
copy its dist directory and source to the server, build the containers, verify
Bybit API connectivity, then stop the local worker before taking the final
PostgreSQL dump. Restore it to the remote database before starting the API.
Verify health and authenticated dashboard data before starting the cloud worker:

    docker compose -f deploy/compose.yml up -d db api web
    docker compose -f deploy/compose.yml --profile worker up -d worker

The worker profile prevents accidental worker startup during preparation.
Registration is open: anyone who can reach the dashboard can create an account.
No database, API, or worker ports are published to the internet.

Daily reporting uses **00:00 UTC** (`BOT_TIMEZONE=UTC`, required). The host is
UTC with NTP synchronization. Overview, Bot, daily summaries and Trades share
the UTC calendar day; old clients' local-midnight query parameters are ignored.
Stats reset by querying a new date window, without deleting or editing trades.
Entries count on their opening date; realized P&L counts on the closing date.
Open positions carry across midnight and remain managed normally. Trades has
Today and date-wise History views with complete daily totals and paged records.
On deployment from the former Asia/Karachi setting, save the old environment
and replace BOT_TIMEZONE before restarting both API and worker.

Deployed on 2026-11-17 at https://92.5.3.130 (Oracle ephemeral public IP).
The existing account and encrypted exchange connection were migrated. The cloud
worker runs on Bybit Demo Trading; live-money trading remains disabled. Local bot
records were stopped and local worker/API/frontend processes shut down.

Host nginx uses `host-nginx.conf`; Certbot 5.10 lives at `/opt/certbot`.
The IP certificate is short-lived. `sm7x-certbot.timer` runs renewal twice daily
and reloads nginx on success. Keep port 80 open for ACME validation; other HTTP
requests redirect to HTTPS. OCI ingress and host iptables allow 22, 80 and 443.
If the public IP changes, issue a new certificate and update nginx/CORS settings.

Operations (on the server, from `/home/ubuntu/sm7x`):

    sudo docker compose -f deploy/compose.yml --profile worker ps
    sudo docker compose -f deploy/compose.yml logs --tail=50 worker
    sudo systemctl list-timers sm7x-certbot.timer
    curl -fsS https://92.5.3.130/api/health

Containers restart automatically. Preserve the `deploy_postgres` volume and
ignored deployment environment files; never commit them or migration dumps.

## Update from Termius

Open the saved host `SM7X Bot · Oracle Frankfurt` (ubuntu, 92.5.3.130, port 22).
After changes are committed and pushed to GitHub `aqeel` (the branch the server deploys), run:

    sm7x-update

The launcher locks deployments, rejects a dirty server checkout, and pulls with
`--ff-only`. The release script builds Vue using the official Node 24 container
and builds API/worker images while the old services continue running. It takes
a PostgreSQL backup, briefly stops the worker, replaces the application, checks
API/database health, and restarts the worker if it was previously running.
Database contents, login accounts, `.env` settings, and exchange keys persist.
This is a manual deploy; pushing GitHub alone does not activate changes.

The private repository uses a dedicated read-only GitHub deploy key stored only
on the server at `~/.ssh/sm7x_github`. It cannot push or access other repositories.
The Oracle login key imported into Termius is separate from that GitHub key.

`BOT_MAX_HOLD_MINUTES=120` limits each bot position to two hours from its original
entry, including positions already open at deployment. Fixed SL and trailing
orders remain on Bybit and can close earlier. The worker sends a reduce-only
market close on its first management cycle after the deadline; downtime, API
failures, or execution delays can extend this. This limits duration, not loss:
fees and market slippage still apply. Keep this setting in `deploy/.env.backend`.

`BOT_EXIT_POLICY=risk_reward_v1` enables an experimental **testnet-only** policy
for new entries. Each trade saves its policy parameters; existing legacy trades
keep their old exit management. This does not change the entry timeframe,
two-position maximum, risk budget, or two-hour holding limit.

The stop uses the last five closed entry candles' extreme plus 0.1 ATR, with
existing ATR/percentage floors. Quantity shrinks for wider stops. Fixed exchange
TP targets 1.5 times estimated stop cost after modeled fees/execution allowance.
The preceding 20 closed hourly candles' high/low must leave room for that target
before entry. Trailing starts at one net risk unit; distance is 0.75 ATR capped
at half estimated unit risk, with a 0.05% floor and exchange tick rounding.
TP is retained even when trailing registration succeeds. Actual fills can alter
estimated risk/target; targets are recalculated without loosening the original
SL. Execution costs, gaps and funding can exceed modeled allowances.

`BOT_EXIT_POLICY=risk_reward_v2` (testnet-only) keeps the same stop and sizing but
puts the fixed TP closer, at `BOT_REWARD_RISK` (default 1.0) times estimated stop
cost after fees, and starts Bybit's trailing stop as soon as price covers both
taker fees plus the execution buffer. Activation is that fee break-even price
plus the trailing distance, so the first trailing stop sits at break-even after
fees. Distance is `BOT_TRAIL_ATR` (0.5) ATR capped at `BOT_TRAIL_RISK` (0.35) of
unit risk, with the same 0.05% floor. Once the trail is live and net P&L is
positive, the fixed TP also moves out by `BOT_TP_STEP_RISK` (0.5) R whenever
price comes within one step of it, at most `BOT_TP_TRAIL_STEPS` (3) times
(logged as `tp_trailed`); after the last step the TP stays fixed. Trailing can still give back profit on
gaps, slippage or funding.

`BOT_HOLD_WHILE_IN_PROFIT=true` (default) changes the time limit for every
policy: at `BOT_MAX_HOLD_MINUTES`, a position whose unrealised P&L is positive
after the entry fee and an estimated exit fee at mark price stays open and is
logged once as `hold_extended`; its TP / trailing stop decide the exit. Losing,
fee-negative or fee-unknown positions are still closed at the limit. Set it to
false to restore the strict two-hour close.

Plans: a user subscribes on the Exchanges page before connecting an exchange.
The 1-week plan is free for now; 2 weeks and 1 month show as coming soon. Plans end
at 00:00 UTC: the first UTC midnight at or after the full length (a week bought on
24 Nov at 16:57 UTC ends 2 Dec 00:00 UTC), shown before subscribing. Starting
the bot also needs an active plan. When a plan ends the worker stops that user's
bot and closes its open positions, records `plan_expired` and sends a Telegram
alert. Plans live in `sm7x_demo.subscriptions` (created by `demo_schema.py`).
Users connected before plans existed receive one week from the deployment that
adds them; this runs once per user and never extends an ended plan.

`BOT_REJECT_COOLDOWN_MINUTES=60` (default) pauses a symbol for one account after
the exchange rejects its entry order, so the same refused order is not repeated
every scan. Network failures are not paused. 0 retries on every signal. BingX and
WEEX rejections now include the exchange's own reason, with links and long
key-like tokens removed.

`BOT_MAX_STOP_PERCENT=2.5` (default, every policy) skips a signal before any
order or leverage change when its stop would be more than that percent from the
entry, e.g. a structural stop behind a thin-market wick. 0 turns it off.

Bybit demo trading (`BYBIT_BASE_URL=https://api-demo.bybit.com`, demo-account API
key) uses mainnet prices and liquidity with simulated funds. The experimental exit
policies, limit entries and the spot-reference strategy run there as on testnet;
the main site still refuses them. Demo has no fee-rate endpoint, so
`BYBIT_DEMO_TAKER_FEE` (0.00055) is used, and no Funding wallet, so set
`SHOW_UNIFIED_TRADING_BALANCE=true`. The production API and worker use the Demo endpoint and the sm7x_demo trading tables. Dashboard logins are shared. Historical testnet keys, trades and bot states stay in the public schema.

This policy is an evaluation, not a profitable strategy claim. Set
`BOT_EXIT_POLICY=legacy` and recreate the worker to revert **new entries**;
already-open risk_reward_v1 trades keep their saved rules. Keep the new code
running until those trades close: rolling the image back to code unaware of
their saved policy could replace their exits with legacy settings.

Backups are stored in `/home/ubuntu/sm7x-backups/<UTC timestamp>/`. On activation
failure the script attempts to restore the previous app images/configuration
and dashboard; it never automatically restores the database. Review schema
migrations separately: incompatible database changes may prevent app rollback.
Host nginx/firewall/certificate changes are not applied by this command.

To install the launcher on a replacement server after configuring this checkout:

    sudo install -m 755 deploy/sm7x-update /usr/local/bin/sm7x-update

Use the `ubuntu` account (without `sudo` before `sm7x-update`), and avoid editing
tracked files on the server. Make changes locally, commit, and push to GitHub.

## Experimental entry options (testnet)

`BOT_TREND_CONFIRM_MINUTES=15` keeps a signal only when the last closed
15-minute EMA9/EMA21 trend and close agree with its side. The extra candle
request is made only for pairs that already produced a signal. Scan messages
report how many signals the check removed. Set it to `0` to turn it off.

`BOT_ENTRY_ORDER=limit` enters with a PostOnly limit at the signal
close, with TP and SL attached. If it has not filled after one signal candle
(`BOT_CANDLE_MINUTES`), it is cancelled. A partial fill becomes a normal trade
for the filled size. The two-hour hold limit counts from the fill. A resting
order holds a position slot and its symbol, and stopping the bot cancels it.
Limit entries are rejected on Bybit's main site. Set `market` to revert.
Neither option has passed validation (see `reports/improve-research-2026-11-18.md`).

PostOnly entries that would take liquidity are cancelled, with the exchange reason
recorded in bot events. There is no market fallback. Partial fills remain managed.
Actual entry execution IDs, maker/taker flags and fees by currency are saved in
`BotTrade.signal.entry_fees`; incomplete data is retried while the trade is tracked.
Closed P&L remains Bybit's net figure; recorded entry fees are not deducted twice.
Sizing and exit targets retain conservative taker-fee estimates.
