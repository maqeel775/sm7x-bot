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
Registration is disabled by the production proxy; existing accounts are migrated.
No database, API, or worker ports are published to the internet.

Deployed on 2026-11-17 at https://92.5.3.130 (Oracle ephemeral public IP).
The existing account and encrypted exchange connection were migrated. The cloud
worker runs on Bybit testnet; live-money trading remains disabled. Local bot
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
