#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd "$(dirname "$0")/.."
repo="$PWD"
dc=(sudo docker compose -p deploy -f "$repo/deploy/compose.yml" --profile worker)
backup="/home/ubuntu/sm7x-backups/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup"
git rev-parse HEAD > "$backup/target-commit"
api_id="$(sudo docker inspect --format '{{.Image}}' deploy-api-1)"
worker_id="$(sudo docker inspect --format '{{.Image}}' deploy-worker-1)"
worker_was_running="$(sudo docker inspect --format '{{.State.Running}}' deploy-worker-1)"
cutover=0

health() {
    local attempt
    for attempt in {1..30}; do
        if curl -fsS --max-time 5 http://127.0.0.1:8080/api/health | python3 -c \
            'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("status")=="ok" and d.get("database")=="ok" else 1)' 2>/dev/null; then
            return 0
        fi
        sleep 2
    done
    return 1
}

failed() {
    local code=$?
    trap - ERR INT TERM
    if [[ "$cutover" == 1 ]]; then
        echo 'Activation failed; restoring previous application images and dashboard.' >&2
        set +e
        "${dc[@]}" stop worker
        sudo docker tag "$api_id" deploy-api:latest
        sudo docker tag "$worker_id" deploy-worker:latest
        cp "$backup/nginx.conf" deploy/nginx.conf
        rm -rf frontend/dist
        mkdir -p frontend/dist
        tar -xzf "$backup/frontend.tar.gz" -C frontend/dist
        old_dc=(sudo docker compose -p deploy --project-directory "$repo/deploy" -f "$backup/compose.yml" --profile worker)
        "${old_dc[@]}" up -d --no-deps --no-build --force-recreate api web
        if health && [[ "$worker_was_running" == true ]]; then
            "${old_dc[@]}" up -d --no-deps --no-build worker
        fi
    fi
    echo "Deployment failed. Backup: $backup. Database was not rolled back." >&2
    exit "${code:-1}"
}
trap failed ERR
trap 'false' INT TERM

# Build with the old services still running. Secrets never enter the Node container.
sudo docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "$repo/frontend:/app" -w /app node:24-bookworm-slim \
    sh -ec 'npm ci --no-audit --no-fund && npm run build -- --outDir .deploy-dist'
test -s frontend/.deploy-dist/index.html
# Open tabs still import routes from the build that served their document.
# Retain two distinct frontend generations, including each chunk's dependencies.
current=frontend/dist
staged=frontend/.deploy-dist
if [[ -d "$current/assets" ]]; then
    if cmp -s "$current/index.html" "$staged/index.html"; then
        if [[ -d "$current/old-assets" ]]; then
            cp -al "$current/old-assets" "$staged/"
        fi
    else
        mkdir -p -m 755 "$staged/old-assets" "$staged/old-assets/1"
        cp -al "$current/assets" "$staged/old-assets/1/"
        if [[ -d "$current/old-assets/1" ]]; then
            cp -al "$current/old-assets/1" "$staged/old-assets/2"
        fi
    fi
fi
"${dc[@]}" build api worker

# Ensure Demo trade tables exist before the API or worker can read trading state.
"${dc[@]}" run --rm --no-deps -T api python - < deploy/demo_schema.py

# Snapshot data and the last deployed configuration before the short cutover.
"${dc[@]}" exec -T db pg_dump -U sm7x -d sm7x -Fc > "$backup/database.dump"
if [[ -f /home/ubuntu/.sm7x-deployed/compose.yml ]]; then
    cp /home/ubuntu/.sm7x-deployed/{compose.yml,nginx.conf} "$backup/"
else
    cp deploy/{compose.yml,nginx.conf} "$backup/"
fi
tar -czf "$backup/frontend.tar.gz" -C frontend/dist .
printf '%s\n' "$api_id" > "$backup/api-image"
printf '%s\n' "$worker_id" > "$backup/worker-image"
cutover=1
"${dc[@]}" stop worker
rm -rf frontend/dist
mv frontend/.deploy-dist frontend/dist
"${dc[@]}" up -d --no-deps --no-build --force-recreate api web
health
if [[ "$worker_was_running" == true ]]; then
    "${dc[@]}" up -d --no-deps --no-build worker
    sleep 5
    test "$(sudo docker inspect --format '{{.State.Running}}:{{.RestartCount}}' deploy-worker-1)" = 'true:0'
fi
mkdir -p /home/ubuntu/.sm7x-deployed
cp deploy/{compose.yml,nginx.conf} /home/ubuntu/.sm7x-deployed/
git rev-parse HEAD > /home/ubuntu/.sm7x-deployed/commit
trap - ERR INT TERM
echo "Deployed $(git rev-parse --short HEAD): https://92.5.3.130"
echo "Database backup: $backup/database.dump"
"${dc[@]}" ps
