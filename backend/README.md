# Backend (`ship_tracker`)

Async Python backend: FastAPI + `asyncpg` + TimescaleDB/PostGIS.

## Running locally

```bash
# From the project root, start TimescaleDB + PostGIS:
docker compose up -d

# Then, from backend/:
cp .env.example .env     # edit as needed
uv sync --locked --extra dev
uv run python -m ship_tracker
```

When started in watcher mode, `python -m ship_tracker`:

1. Initialises the database schema (TimescaleDB hypertable + PostGIS).
2. Starts an AIS ingest task (AISStream client when `MOCK_AIS=0`, or the in-process synthetic mock feeder when `MOCK_AIS=1`).
3. Serves the REST + WebSocket API on `http://127.0.0.1:8010` (`HOST`/`PORT`).

## Entry points and ports

All services bind to `127.0.0.1` by default.

| Command | Port | Purpose |
| --- | --- | --- |
| `uv run python -m ship_tracker` | `8010` | **Watcher**: AIS ingest, rule runner, GFW poller, evidence writer, REST/WS API. |
| `uv run python -m ship_tracker.api_only` | `8012` | **Private API**: REST/WS plus all leads and the shared decision log. Refuses non-loopback hosts. |
| `uv run python -m ship_tracker.public_api` | `8020` | **Public demo API**: `GET`-only, no database, no writes. Serves only listed Hormuz identity cases (optionally narrowed by `PUBLIC_CASE_ALLOWLIST`). Decision writes return `405`. Coordinates are withheld unless `PUBLIC_POSITIONS=approved`. `--static ../frontend/dist` serves the built UI. |

Case packs are loaded from `../outputs` or `SHIP_TRACKER_OUTPUTS`. A clean checkout contains no case data; generate the clearly labelled synthetic fixture for UI walkthroughs or contract tests:

```bash
uv run python -m ship_tracker.demo_fixture --out ../outputs-synthetic
PUBLIC_POSITIONS=approved SHIP_TRACKER_OUTPUTS=../outputs-synthetic \
  uv run python -m ship_tracker.public_api --static ../frontend/dist
```

Every synthetic vessel is named `SYN ...` with unassigned IMOs (`1000xxx`) and MMSIs (`999xxxxxx`). Never treat synthetic fixtures as reporting evidence.

## Environment variables

See [`.env.example`](.env.example).

| Variable | Meaning |
| --- | --- |
| `AISSTREAM_API_KEY` | AISStream.io API key (required only when `MOCK_AIS=0`). Note: `aisstream.io` shuts down `2026-12-31` UTC and no longer issues keys; [Open Waters AIS](https://openwaters.io/ais/alternatives/aisstream/) provides a drop-in compatible endpoint (`wss://ais.openwaters.io/v0/stream`). |
| `DATABASE_URL` | PostgreSQL DSN (matches `docker-compose.yml`). |
| `MOCK_AIS` | `1` runs the synthetic feeder; `0` opens live AISStream WebSockets. |
| `GFW_API_TOKEN` | Optional Global Fishing Watch v3 token for non-commercial polling when `MOCK_AIS=0`. |
| `WATCHLIST_PATH` | Optional override for `../watchlist.yaml`. |
| `EVIDENCE_EXPORT_ALL` | `0` (default) exports only high-severity or watchlist-matched leads; `1` exports all unsuppressed leads. |
| `EVIDENCE_DIR` | Optional directory override for evidence folders (default `../evidence`). |
| `LOG_FILE` | Optional rotating log path (`4 x 50 MB` max). |
| `SHIP_TRACKER_OUTPUTS` | Outputs directory holding `cases/hormuz` (default `../outputs`). |
| `PUBLIC_POSITIONS` | Set `approved` to include coordinates in `public_api` responses. Default: `withheld`. |
| `PUBLIC_CASE_ALLOWLIST` | Optional newline-delimited file of case IDs `public_api` may serve. |
| `PUBLIC_STATIC_DIR` | Built frontend directory (`frontend/dist`) served at `/`. |

## API summary

Private watcher / `api_only` base URLs (`http://127.0.0.1:8010` / `:8012`, CORS restricted to localhost Vite `:5173`):

- `GET /api/healthz` — liveness check
- `GET /api/vessels/live` — latest position per vessel inside the Hormuz bbox
- `GET /api/vessels/{mmsi}` — vessel metadata + trailing 6 hours of positions (ascending)
- `WS /api/vessels/stream` — live position broadcast stream
- `GET /api/opening`, `GET /api/leads`, `GET /api/leads/{id}`, `GET /api/leads/{id}/tracks`, `POST /api/leads/{id}/decision` — case endpoints (`api_only` only)

`public_api` (`http://127.0.0.1:8020`) exposes only `GET /api/healthz`, `GET /api/opening?area=hormuz`, `GET /api/leads`, and `GET /api/leads/{id}` over permitted identity cases, rejects writes with `405`, and returns `404` on all other `/api/*` paths. All timestamps use ISO 8601 UTC with a `Z` suffix (`models.py`).

## Package layout

```text
ship_tracker/
  __init__.py
  __main__.py         # Event loop entry point (DB init + ingest + anomaly + GFW + evidence + uvicorn)
  api.py              # Core FastAPI REST/WS routes + in-memory broadcaster
  api_only.py         # Loopback-only private research API
  public_api.py       # Read-only public demo API
  leads.py            # Case routes and deterministic template case sentences
  hormuz.py           # Hormuz identity case builder (raw AIS frames + OFAC CSV rows)
  demo_fixture.py     # Synthetic 16-vessel fixture generator
  config.py           # Environment settings + validated study/exclusion polygons
  db.py               # asyncpg pool, TimescaleDB/PostGIS schema, upserts, query helpers
  identity.py         # Checksum-verified IMO matching and monotonic identity attribution
  ingest.py           # AISStream client, field validation, mock scenario feeder
  watchlist.py        # Strict YAML schema validation for watchlist.yaml
  watchlist_streams.py# Global static discovery and MMSI-filtered global tracking
  anomalies/          # PostGIS spatial/temporal rules (loitering, ais_gap, sts_proximity, reappearance, destination)
  gfw.py, gfw_poller.py # GFW v3 client and checkpointed poller
  fleet_cohort.py, fleet_backfill.py, fleet_analysis.py # Cohort assembly & descriptive analysis
  casework.py, factpack.py, testsets.py, public_copy.py, satellite.py # Batch evaluation & masking helpers
  evidence.py         # Checksummed evidence bundle writer
```

## Real-PostGIS integration tests

Docker Compose binds PostgreSQL to `127.0.0.1:5433`. Ensure the `postgis` and `timescaledb` extensions are enabled, then run the full suite:

```bash
TEST_POSTGIS_DATABASE_URL=postgresql://shiptracker:shiptracker@127.0.0.1:5433/shiptracker \
  uv run pytest -q -rs
```

Database tests create temporary tables inside rolled-back transactions. Setting `TEST_POSTGIS_DATABASE_URL` makes spatial failures fail loudly instead of skipping. Without `TEST_POSTGIS_DATABASE_URL`, DB integration tests skip cleanly while unit/API tests run in-process. Mock scenario vessels injected by `mock_scenarios.py` use MMSIs `999000001`–`999000005` and must never be used as investigative evidence.

## Watchlist, behavior rules, GFW & evidence design notes

- **Watchlist (`../watchlist.yaml`):** Validated at import/startup for duplicate YAML keys, valid polygon bounds, IMO Mod-10 checksums, and `https` source URLs. `BOXES` defines study areas (`hormuz`, `fujairah_opl`, `kerch_approaches`, `laconian_gulf`, `malaysia_eopl`); `EXCLUSION_ZONES` defines approximate noise-suppression anchorage rectangles. Matching uses IMO numbers only—never vessel names.
- **Behavior Rules:** Active rules target `fujairah_opl` and `malaysia_eopl` tankers (>24 h loitering outside anchorages, >12 h AIS silence with nearby coverage and box-edge checks, >3 h contemporaneous <=200 m proximity), plus global >72 h watchlist reappearances across MMSI changes. Proximity is recorded as an investigative lead, never proof of transfer.
- **GFW & SAR Precision:** When `GFW_API_TOKEN` is set in live mode, `gfw_poller.py` checkpoints per-scope polling with a 14-day replay window and stores raw JSON responses without auth headers. GFW 4Wings SAR reports represent `0.01°` grid-cell summaries (`grid_cell_summary`), not hull-level detections; automated SAR dark-vessel cross-matching stays disabled until point-level detections are supported. Published GFW outputs must state `"Powered by Global Fishing Watch"`.
- **Evidence Bundles (`evidence.py`):** Writes atomic, SHA-256-verified bundles (`event.json`, `track.geojson`, `timeline.md`, `scene_request.json`, `manifest.json`) with immutable `revisions/<fingerprint>/` history and human-edit protection. Default `EVIDENCE_EXPORT_ALL=0` limits exports to high-severity or watchlist-matched anomalies while suppressing GFW anchorage noise and non-tanker/cargo loitering without watchlist matches.
