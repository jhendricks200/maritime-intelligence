#!/usr/bin/env bash
# ---------------------------------------------------------------
# Ship Tracker: local development stack in one command.
#
# Usage:
#   ./start.sh          # mock AIS (default, no key needed)
#   ./start.sh --live   # real AIS (requires AISSTREAM_API_KEY in backend/.env)
#
# Starts, all on 127.0.0.1:
#   - TimescaleDB/PostGIS via Docker Compose        :5433
#   - the watcher (ingest + API), mock by default    :8010
#   - the private API with the case endpoints        :8012
#   - the Vite dev server (proxies /api to :8012)    :5173
#
# Mock mode writes synthetic vessels into the synthetic `shiptracker` database
# (override with MOCK_DATABASE_URL), never a live database from backend/.env.
# Case data comes from outputs/ (or SHIP_TRACKER_OUTPUTS); a source-only
# checkout shows a "Data prerequisites" error. See README.md.
# This is a development stack: never expose any of these ports.
# ---------------------------------------------------------------
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$SCRIPT_DIR/backend"
FRONTEND_DIR="$SCRIPT_DIR/frontend"
LOG_DIR="${TMPDIR:-/tmp}"
WATCHER_PORT=8010
API_PORT="${API_PORT:-8012}"

# ---- Optional --live flag overrides .env temporarily ----------
if [[ "${1:-}" == "--live" ]]; then
  export MOCK_AIS=0
  echo "▶  Live AIS mode (real feed), DATABASE_URL from backend/.env"
else
  export MOCK_AIS=1
  # Synthetic vessels go to the synthetic database, never a live one from .env.
  export DATABASE_URL="${MOCK_DATABASE_URL:-postgresql://shiptracker:shiptracker@127.0.0.1:5433/shiptracker}"
  echo "▶  Mock AIS mode (synthetic vessels), database: ${DATABASE_URL##*/}"
fi

# ---- Ensure the database is up --------------------------------
cd "$SCRIPT_DIR"
docker compose up -d timescaledb
echo -n "→  Waiting for PostgreSQL on 127.0.0.1:5433..."
db_ready=0
for _ in $(seq 1 60); do
  if docker compose exec -T timescaledb pg_isready -U shiptracker -d shiptracker >/dev/null 2>&1 \
    && (exec 3<>/dev/tcp/127.0.0.1/5433) 2>/dev/null; then
    db_ready=1
    break
  fi
  sleep 2
done
if [[ $db_ready -ne 1 ]]; then
  echo " not ready after 120 seconds" >&2
  exit 1
fi
echo " ready"

# ---- Start backend processes ---------------------------------
source "$HOME/.local/bin/env" 2>/dev/null || true  # uv installer's PATH, if present
PIDS=()
cleanup() {
  for pid in ${PIDS[@]+"${PIDS[@]}"}; do kill "$pid" 2>/dev/null || true; done
}
trap cleanup EXIT

cd "$BACKEND_DIR"
if curl -sf "http://127.0.0.1:$WATCHER_PORT/api/healthz" >/dev/null 2>&1; then
  echo "!  Something is already answering on :$WATCHER_PORT; reusing it."
else
  HOST=127.0.0.1 PORT=$WATCHER_PORT uv run python -m ship_tracker >"$LOG_DIR/shiptracker.log" 2>&1 &
  PIDS+=($!)
  echo "✓  Watcher starting (PID $!), logs: $LOG_DIR/shiptracker.log"
fi

# ---- Wait for the watcher to be ready ------------------------
echo -n "→  Waiting for the watcher API..."
watcher_ready=0
for _ in $(seq 1 40); do
  if curl -sf "http://127.0.0.1:$WATCHER_PORT/api/healthz" >/dev/null 2>&1; then
    watcher_ready=1
    break
  fi
  sleep 0.5
done
if [[ $watcher_ready -ne 1 ]]; then
  echo " not ready; see $LOG_DIR/shiptracker.log" >&2
  exit 1
fi
echo " ready"

# The watcher has initialised the schema; the private API only reads.
uv run python -m ship_tracker.api_only --host 127.0.0.1 --port "$API_PORT" \
  >"$LOG_DIR/shiptracker-api.log" 2>&1 &
PIDS+=($!)
echo "✓  Private API starting on :$API_PORT (PID $!), logs: $LOG_DIR/shiptracker-api.log"

# ---- Start frontend ------------------------------------------
cd "$FRONTEND_DIR"
echo "✓  Starting frontend at http://localhost:5173"
SHIP_API="http://127.0.0.1:$API_PORT" npm run dev
