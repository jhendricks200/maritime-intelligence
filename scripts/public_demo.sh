#!/bin/bash
# PUBLIC demo: the read-only public API serving the built frontend from one process.
#
#   scripts/public_demo.sh                 # real case data from ./outputs (must exist)
#   scripts/public_demo.sh --synthetic     # SYNTHETIC fixture, for UI checks only
#
# Listens on 127.0.0.1:${PUBLIC_PORT:-8020}. Put a reverse proxy (TLS) in front of it to
# host it; never the Vite dev server. Real-data positions are withheld unless
# PUBLIC_POSITIONS=approved, which should only be set after AIS source rights are
# confirmed (see README.md and NOTICE). Synthetic mode defaults to showing fabricated
# coordinates for the interactive UI walkthrough.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PUBLIC_PORT:-8020}"

if [[ "${1:-}" == "--synthetic" ]]; then
  export SHIP_TRACKER_OUTPUTS="$ROOT/outputs-synthetic"
  export PUBLIC_POSITIONS="${PUBLIC_POSITIONS:-approved}"
  echo "SYNTHETIC DEMO MODE: generating clearly labelled synthetic test data (not real AIS evidence)."
  (cd "$ROOT/backend" && uv sync --locked && uv run --locked python -m ship_tracker.demo_fixture --out "$SHIP_TRACKER_OUTPUTS")
else
  export SHIP_TRACKER_OUTPUTS="${SHIP_TRACKER_OUTPUTS:-$ROOT/outputs}"
  if [[ ! -f "$SHIP_TRACKER_OUTPUTS/cases/hormuz/watch.json" ]]; then
    echo "No case data in $SHIP_TRACKER_OUTPUTS/cases/hormuz." >&2
    echo "This is a source-only checkout. See README.md ('Data Prerequisites'), or run with --synthetic." >&2
    exit 1
  fi
  (cd "$ROOT/backend" && uv sync --locked)
fi

if [[ ! -d "$ROOT/frontend/node_modules" ]]; then
  (cd "$ROOT/frontend" && npm ci)
fi
(cd "$ROOT/frontend" && npm run build)
cd "$ROOT/backend"
echo "Serving Maritime Intelligence demo at http://127.0.0.1:$PORT"
exec uv run --locked python -m ship_tracker.public_api --host 127.0.0.1 --port "$PORT" --static "$ROOT/frontend/dist"
