# Ship Tracker

Ship Tracker compares the names tankers broadcast over AIS in the Strait of Hormuz with the US Treasury's OFAC sanctions list, matching on the IMO hull number rather than the name. In two recording windows (8 to 12 December 2026, about 94 hours in total) it heard 16 OFAC-listed tankers, and 12 of them broadcast a name different from their OFAC listing. Every case file says what the records show and where the evidence stops.

The case files in the public demo are written by a fixed template from each ship's facts. No AI model writes them.

**Watch the 45-second demo:** [johnh.ai](https://johnh.ai/) (first project on the page).

> **Repository scope:** This repository ships the source code, the validated watchlist (`watchlist.yaml`) and a synthetic demo generator (`SYN ...` vessels). Real AIS recordings, OFAC listing extracts and evidence bundles are not included. The Python package is `ship_tracker` (`backend/ship_tracker/`).

| Opening ship | Fleet comparison |
| --- | --- |
| ![One tanker broadcasting as EL NEO, listed by OFAC as BENEDICT](docs/screenshots/opening.jpg) | ![The 16 OFAC-listed tankers with their broadcast names](docs/screenshots/fleet.jpg) |
| **Anchorage group** | **Case file** |
| ![Seven listed tankers reporting at anchor off Sharjah, UAE](docs/screenshots/anchorage.jpg) | ![The EL NEO case file with a source link under every sentence](docs/screenshots/case-file.jpg) |

Screenshots are frames from the demo video, taken from the real case set. AIS data: AISHub contributors via Open Waters AIS. Sanctions: OFAC SDN. Map: OpenFreeMap, © OpenMapTiles, © OpenStreetMap contributors.

---

## Demo Walkthrough (45-Second Video)

The [45-second walkthrough](https://johnh.ai/) shows four views rendered by the built Svelte + MapLibre frontend from the read-only public API:

1. **Opening vessel identity comparison (`0s–12s`):** Frames a single OFAC-listed tanker over the Strait of Hormuz, surfacing the permanent 7-digit IMO number alongside its `"OFAC listing"` name vs. broadcast `"AIS name"`, MMSI country code caveat, recording window dates (`Replay`), and non-interpolated track gaps.
2. **Fleet-wide comparison (`12s–29s`):** Lists all 16 OFAC-listed tankers detected during the recording windows side by side with their broadcast AIS identities, highlighting name discrepancies and landlocked MMSI MID codes without claiming when or why any difference occurred.
3. **Anchorage group (`29s–37.5s`):** Highlights seven tankers reporting `at anchor` status near Sharjah, UAE, accompanied by explicit caveats that positions are self-reported, last fixes are not simultaneous snapshots, and proximity does not establish ship-to-ship transfer.
4. **Interactive case evidence & practice review (`37.5s–60s`):** Opens an individual vessel's expandable case file where every claim links to expandable `"Source details"` (AIS positions or OFAC SDN extract) and explicit analytical limits. Review actions (`Escalate`, `Needs evidence`, `Dismiss`) operate in browser-tab-only practice mode.

To run the exact same interface locally with labelled synthetic vessels (`SYN ALDER`, `SYN BIRCH`, etc.), see [Quick Start](#quick-start).

---

## Project Overview

Ship Tracker separates **private collection** from an **isolated public demonstration surface**:

- **Private research & ingestion pipeline (`ship_tracker`, `api_only`):** Connects to live AIS WebSockets (AISStream.io) and offline raw frame probes (Open Waters AIS), resolves mutable MMSIs and vessel names to checksum-verified IMO hull numbers in TimescaleDB/PostGIS, runs spatial/temporal anomaly detectors, polls Global Fishing Watch (GFW) v3 events and SAR grid summaries, queries Copernicus Sentinel catalogue metadata, and exports SHA-256-checksummed evidence bundles (`event.json`, `track.geojson`, `timeline.md`, `scene_request.json`, `manifest.json`).
- **Public read-only review API & UI (`public_api`, `frontend/`):** Exposes only four `GET` endpoints over pre-generated identity case packs (plus health checks), strips background vessels and private identifiers, withholds real vessel coordinates by default (`PUBLIC_POSITIONS=withheld`), rejects review writes with HTTP `405`, and renders every claim with explicit source provenance and analytical caveats.

---

## The Investigative Problem

Public Automatic Identification System (AIS) broadcasts are safety-of-navigation transponders, not verified registries:

- **Mutable identifiers:** Ship names, call signs, destinations, draughts, and even 9-digit Maritime Mobile Service Identities (MMSIs) can be edited on the bridge or misconfigured. Matching vessels by name causes false positives when common names collide or ships change names.
- **Identity vs. sanctions correlation:** Vessels listed on the US Treasury OFAC Specially Designated Nationals (SDN) list often broadcast different names over AIS while transmitting the same 7-digit IMO hull number. Establishing that correlation responsibly requires separating what the transponder claimed, what the sanctions entry states, and when static reports may have been synthesized or reordered upstream.
- **Thin terrestrial coverage & false certainty:** Keyless coastal AIS relays in regions like the Strait of Hormuz capture intermittent updates (roughly twice per hour per ship in the reference Hormuz probe). Sparse telemetry can document broadcast identity mismatches, but cannot prove ship-to-ship oil transfers, deliberate transponder shutdowns, vessel tonnage class, or flag state registration.

This system enforces strict epistemic boundaries in both backend data assembly and UI copy: gaps remain dotted rather than interpolated, elapsed time between first and last fix is never conflated with total receiver uptime, and missing corroboration is surfaced verbatim alongside every claim.

---

## Key Capabilities

- **Dual AIS Ingestion & Raw Archival:** Asynchronous AISStream.io regional and global WebSocket consumers (`ingest.py`, `watchlist_streams.py`), gzip-compressed hourly raw JSONL frame archival (`raw_archive.py`), plus offline frame ingestion from `openwaters_probe.py`.
- **IMO-Anchored Identity Resolution:** Strictly matches watchlist entries via IMO checksum (`valid_imo`), maintains `vessel_identities` and append-only `vessel_identity_history`, protects canonical identities against stale or conflicting same-timestamp reports (`identity.py`), and attributes historical positions to the IMO active at observation time.
- **PostGIS / TimescaleDB Behavioral Rules:** Detects >24 h loitering outside exclusion zones (`loitering.py`), >12 h AIS silence with box-edge and local-neighbour coverage safeguards (`ais_gap.py`), >3 h contemporaneous <=200 m ship-to-ship proximity (`sts_proximity.py`), >72 h watchlist reappearances across MMSI changes (`reappearance.py`), and uncorroborated destination claims (`destination_mismatch.py`), merging continuing events deterministically.
- **External Intelligence Integration (Private Pipeline):** Bounded Global Fishing Watch v3 polling with per-scope checkpoints (`gfw.py`, `gfw_poller.py`), curated Iran-linked tanker cohort builders (`fleet_cohort.py`, `fleet_backfill.py`, `fleet_analysis.py`), and Copernicus Data Space Sentinel-1/2 footprint & timing matching without automated pixel downloads (`satellite.py`).
- **Auditable Evidence & Case Packaging:** Generates versioned, SHA-256-verified evidence directories (`evidence.py`), Hormuz identity case packs (`hormuz.py`), batch encounter fact packs (`casework.py`, `factpack.py`), and deterministic 16-vessel synthetic test fixtures (`demo_fixture.py`).
- **Isolated Public Review Interface:** Svelte 5 + MapLibre GL JS desktop/mobile timeline scrubber, fleet comparison, anchorage group view, expandable `"Source details"`, keyboard-accessible controls, and fail-closed HTTP `503` behavior (never substituting mock ships silently).

---

## Architecture

```mermaid
flowchart LR
  subgraph Private["Private Research Pipeline (Loopback Only)"]
    AIS["AISStream / Open Waters AIS"] --> ING["Watcher: Ingest & Raw Archive"]
    GFW["GFW API v3 & Copernicus Catalogue"] --> ING
    WL["watchlist.yaml & Sanctions Extracts"] --> ING
    ING --> DB["TimescaleDB + PostGIS (127.0.0.1:5433)"]
    ING --> EV["evidence/ Checksummed Bundles"]
    DB --> PAPI["Private API: api_only (127.0.0.1:8012)"]
    RAW["Raw AIS Frames + OFAC Rows"] --> HORMUZ["hormuz.py Case Builder"]
    HORMUZ --> PACKS["outputs/cases/hormuz/ (Excluded from Git)"]
  end

  subgraph Public["Public Demo Boundary (Read-Only)"]
    SYNTH["demo_fixture.py (Synthetic Case Data)"] -. "UI & CI Checks" .-> PUB["public_api (GET-only, No DB, Port 8020)"]
    PACKS -. "Optional Owner-Approved Outputs" .-> PUB
    DIST["frontend/dist (Svelte 5 + MapLibre 5)"] --> PUB
    PUB --> TLS["Visitor Browser (via TLS Reverse Proxy)"]
  end
```

### Runtime Services & Default Loopback Ports

| Command | Default Bind | Database | Purpose |
| --- | --- | --- | --- |
| `python -m ship_tracker` | `127.0.0.1:8010` | TimescaleDB/PostGIS (`5433`) | Watcher process: AIS ingest, anomaly runner, GFW poller, evidence writer, REST/WS |
| `python -m ship_tracker.api_only` | `127.0.0.1:8012` | TimescaleDB/PostGIS (`5433`) | **Private API**: all leads, background traffic, shared `decisions.jsonl` (refuses non-loopback) |
| `python -m ship_tracker.public_api` | `127.0.0.1:8020` | None | **Public demo**: read-only `GET` API + static `frontend/dist`; `POST` decisions return `405` |
| `npm run dev` (`frontend/`) | `127.0.0.1:5173` | Proxies `/api` -> `SHIP_API` | Local Svelte dev server only (never expose publicly) |

---

## Technology Stack

| Layer | Technologies |
| --- | --- |
| **Backend API & Workers** | Python `>=3.11` (CI tested on `3.12`), FastAPI, Uvicorn, Pydantic v2, `asyncpg`, `httpx`, `websockets`, `pyais`, PyYAML, `python-dotenv`, `uv` |
| **Database & Spatial** | PostgreSQL 16 + TimescaleDB hypertables (180-day retention on `ais_positions`) + PostGIS (`GEOGRAPHY(POINT, 4326)`, GIST indexes, `ST_DWithin` / `ST_Distance`) via Docker `timescale/timescaledb-ha:pg16` |
| **Frontend** | Svelte 5 (runes), TypeScript 5.9, Vite 7, MapLibre GL JS 5.24, Vitest 4 + jsdom, `svelte-check` |
| **Quality & Security** | Ruff, pytest + pytest-asyncio, `pip-audit`, `npm audit`, `actionlint`, Gitleaks (`v8.30.1`) |

---

## Data Ingestion and Processing Pipeline

1. **Streaming Acquisition & Archival:** In live mode (`MOCK_AIS=0`), `ship_tracker` runs regional bounding-box streams (`config.BOXES`: `hormuz`, `fujairah_opl`, `kerch_approaches`, `laconian_gulf`, `malaysia_eopl`) alongside global static-identity discovery and MMSI-filtered global tracks for resolved watchlist vessels (`watchlist_streams.py`). Raw JSON frames are rotated hourly into `data/raw/aisstream/` without storing secrets. In mock mode (`MOCK_AIS=1`), synthetic scenario tracks (`999000001`–`999000005`) populate the development database for end-to-end verification.
2. **Quality Filtering:** Ingest normalizes vessel type codes (`tanker | cargo | fishing | passenger | tug | other`), rejects non-finite coordinates, negative/unavailable SOG (`>=102.2 kn`), out-of-range headings, and malformed timestamps (`ingest.py`).
3. **Offline Hormuz Identity Pipeline (`hormuz.py`):** Parses raw compressed frames from `scripts/openwaters_probe.py`, segments recording runs at >=3-hour feed silences (`RUN_BREAK_S`), matches broadcast 7-digit IMO numbers against parsed OFAC SDN CSV rows, flags landlocked MMSI MID prefixes, identifies anchorages/clusters off Sharjah without inventing simultaneous snapshots, and builds per-case `facts.json` files.
4. **Batch Encounter Pipeline (`casework.py`, `factpack.py`):** Inside rolled-back PostgreSQL transactions using temporary 10-minute bins, pairs slow tankers within `200 m` for `>=180 min` (standard deviation `<=50 m`), checks AIS gap validity against collector uptime and nearby vessel activity (`>=3` comparable neighbours within `5 km`), attaches Copernicus catalogue nearest-scene metadata (`satellite.py`), and writes structured fact packs plus deterministic `baseline.md` summaries.

---

## Vessel Identity Resolution Methodology

- **IMO Check Digit & Non-Name Matching:** Both `watchlist.py` and `identity.py` enforce standard 7-digit IMO Mod-10 check-digit verification (`valid_imo`). Watchlist matching (`Watchlist.matches`) operates solely on verified IMOs—never vessel names.
- **Temporal Identity Attribution (`identity.py`):** `vessel_identities` records `(imo, current_mmsi, current_name, identity_ts, name_ts)`. Incoming static reports only advance canonical fields when `EXCLUDED.identity_ts >= vessel_identities.identity_ts`, preserving `vessel_identity_history` and preventing delayed broadcasts or same-timestamp static conflicts from reverting an identity silently.
- **Non-Chronological Sanctions Comparison (`hormuz.py`, `leads.py`):** Public case files label fields explicitly as `"OFAC listing"` and `"AIS name"`. When a feed flags static records as `"synthesized"`, chronological sequence cannot be guaranteed; accordingly, the UI states that the names differ without claiming when or in what direction a rename happened. Matching names receive dedicated matching-name copy.
- **Physical & Flag Caution:** Coastline flags are distinguished explicitly as `"MMSI country code"` (derived from the first 3 ITU Maritime Identification Digits, noting that flag state registries were not queried), and tanker size classes (Aframax/VLCC/etc.) are **never** inferred from reported AIS length alone.

---

## Evidence Generation and Validation

- **Cryptographic Integrity & Edit Protection (`evidence.py`):** Live anomaly exports create timestamped directories under `evidence/` containing raw provider JSON, `48 h` pre/post local `track.geojson`, chronological `timeline.md`, Copernicus `scene_request.json`, and `manifest.json` with per-file SHA-256 checksums plus immutable `revisions/<fingerprint>/` snapshots. An atomic pending manifest prevents torn writes, and a digest verification guard refuses to overwrite user-edited files.
- **Eligibility & Suppression Gates:** `EVIDENCE_EXPORT_ALL=0` limits live exports to `high` severity events or non-empty watchlist matches (`pending | exported | skipped`), while suppressing GFW loitering/encounter hits inside anchorages or non-tanker/cargo loitering without watchlist involvement (retaining raw records for auditability).
- **Duration, Speed & Audit Checks:** Track summaries explicitly separate elapsed span from total feed uptime (`"76 positions spanning 102.6 h · 2 recording windows, 94.4 h"`), emit count-only wording for single fixes, report observed median/max speed separately from broadcast `nav_status` (avoiding `"holding position"` inference when underway), and include [`scripts/audit_packs.py`](scripts/audit_packs.py) to recompute raw SQL antenna separations and speeds directly against `ais_positions`.

---

## AI Implementation and Evaluation Methodology

This codebase maintains strict transparency between **deterministic software** and **AI evaluation research**:

1. **Public Demo Narratives Are Deterministic Templates (No Live LLM):** Every sentence currently served by `leads.py` and `public_api.py` is produced deterministically by `_identity_sentences()` and `_sentences()` from structured `facts.json` records, and explicitly tagged `"author": "template"` in API JSON and the UI. **No LLM API is invoked at runtime**, and no artificial accuracy metrics are claimed.
2. **Implemented AI Evaluation Scaffold (Offline Research Track):**
   - **Checked AI Report Ingestion (`leads.py`):** If pre-reviewed report artifacts exist under `reports/<case_id>.json`, `_identity_lead()` and `_lead()` tag `"author": "ai"` and expose `"checker_cuts"` in the API payload so reviewers can inspect claims removed by an automated factuality checker. (No LLM prompts, model runners, or generated AI reports are included in this release.)
   - **Leakage-Resistant Stratified Test Splits (`testsets.py`):** Partitions encounter packs by `(ship_A.mmsi, ship_B.mmsi)` pair so the same ships never cross `development` (15), `timed` (12), and `sealed` (40, including 10 deliberately `"ordinary"` / low-corroboration negative controls) splits. Records `sealed_sha256` commitment hashes while excluding demo cases.
   - **Blind Evaluation Masking (`public_copy.py`):** Strips non-listed vessel identifiers (`"Ship A"` / `"Ship B"`), shifts timestamps to relative `+0.0 h` offsets, deletes lat/lon coordinates, and validates outputs with `check()` against accidental coordinate or ISO-timestamp leakage.
   - **Visual Assets:** Two static tanker cutaway images in `frontend/public/assets/demo/` (`vlcc_hull_blueprint.jpg`, `vlcc_hull_xray.jpg`) were AI-generated (retaining embedded Google Generative AI C2PA Content Credentials) and are excluded from the MIT code license in [`NOTICE`](NOTICE).

---

## Quick Start

### Prerequisites

- **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/)
- **Node.js 22+** and `npm`
- **Docker** (only required for PostgreSQL / TimescaleDB / PostGIS workflows and database integration tests; **not** required for the synthetic public demo)

### 1. Interactive Synthetic Demo (One Command, No Database or API Keys)

```bash
./scripts/public_demo.sh --synthetic
```

Open `http://127.0.0.1:8020` in your browser. This command:
1. Installs locked backend dependencies (`uv sync --locked`) and generates 16 clearly labelled synthetic vessels (`SYN ALDER`, `SYN BIRCH`, synthetic IMO `1000xxx`, MMSI `999xxxxxx`) into `outputs-synthetic/`.
2. Installs frontend dependencies if missing (`npm ci`) and builds `frontend/dist/`.
3. Starts the read-only `ship_tracker.public_api` server on `127.0.0.1:8020` serving the built UI.

> **Important:** The synthetic fixture uses entirely fabricated ships (`SYNTHETIC test data` badge on screen) for UI walkthroughs and contract testing. It is **not** AIS or sanctions evidence.

### 2. Local Backend Development Stack (Docker + Mock Watcher)

```bash
./start.sh
```

Starts TimescaleDB/PostGIS on `127.0.0.1:5433`, runs the watcher in `MOCK_AIS=1` mode against the synthetic `shiptracker` database on `:8010`, runs the loopback-only `api_only` service on `:8012`, and launches the Vite dev proxy on `http://localhost:5173` (requires case data in `outputs/` or `SHIP_TRACKER_OUTPUTS` for Hormuz routes).

### Data Prerequisites

Real investigative datasets (`outputs/`, `data/raw/`, `data/sanctions/`, `evidence/`) are **not included in Git** because AIS source redistribution rights have not been cleared:

- Building the real Hormuz case set via `python -m ship_tracker.hormuz` requires raw AIS JSONL frames collected under `data/raw/openwaters/` (`scripts/openwaters_probe.py`) and an OFAC SDN CSV export passed via `--sdn-rows`.
- Running `./scripts/public_demo.sh` without `--synthetic` against a source-only checkout fails closed with exit code `1` pointing back to this section. Running the UI against an API without `outputs/cases/hormuz/` returns HTTP `503` and displays an explicit error screen rather than substituting fabricated vessels.

---

## Testing and Verification

```bash
# 1. Backend lint & unit tests (from backend/)
uv sync --locked --extra dev
uv run ruff check .
uv run pytest -q -rs              # database tests skip cleanly if no PostGIS URL is set

# 2. Full Backend + Real PostGIS/TimescaleDB integration tests (root, then backend/)
docker compose up -d
docker compose exec -T timescaledb psql -U shiptracker -d shiptracker \
  -c "CREATE EXTENSION IF NOT EXISTS postgis;" \
  -c "CREATE EXTENSION IF NOT EXISTS timescaledb;"
TEST_POSTGIS_DATABASE_URL=postgresql://shiptracker:shiptracker@127.0.0.1:5433/shiptracker \
  uv run pytest -q -rs

# 3. Frontend type-check, unit tests & production build (from frontend/)
npm ci
npm run check
npm test
npm run build

# 4. Dependency & secret audits
(cd frontend && npm audit --audit-level=low)
(cd backend && uv export --locked --no-hashes --all-extras --no-emit-project --format requirements-txt -o req.txt && uvx pip-audit -r req.txt && rm -f req.txt)
gitleaks git --no-banner --redact && gitleaks dir . --no-banner --redact
```

- **Backend <-> Frontend Contract Lock (`test_frontend_snapshot.py`):** Re-generates the synthetic `public_api` JSON responses and verifies exact equality against `frontend/src/lib/demo/__fixtures__/synthetic-api.json` so Python and TypeScript types cannot silently drift.
- **GitHub Actions CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)):** Runs `contents: read` least-privilege checks with `persist-credentials: false`, running frontend checks/tests/`npm audit`, backend `ruff`/PostGIS `pytest`/`pip-audit`, and SHA-256-verified `gitleaks v8.30.1` across full repository history and working tree.

---

## Security and Privacy Considerations

- **Public/Private Isolation:** `public_api.py` never opens PostgreSQL, mounts no WebSockets, disables Swagger/OpenAPI docs (`docs_url=None`, `openapi_url=None`), serves only `GET` routes over allowlisted Hormuz identity packs, removes `traffic` background vessels and `listed_mmsi`, sets `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, and `Referrer-Policy: no-referrer`, returns HTTP `405` on `/api/leads/*/decision`, and returns HTTP `404` on all non-public `/api/*` paths.
- **Default Coordinate Withholding:** Real-data deployments withhold all coordinates (`positions: "withheld"`, empty track points, null lat/lon) unless `PUBLIC_POSITIONS=approved` is explicitly configured after legal clearance.
- **Session-Scoped Practice Mode:** Review decisions on public builds use browser `sessionStorage` keyed per tab; a second tab or visitor sees zero state, and zero network mutations occur.
- **Loopback Enforcement on Private API:** `api_only.py` validates `is_loopback(host)` and refuses to bind to `0.0.0.0` or non-loopback addresses.
- **Production Hosting Guidance:** If deploying publicly, serve only `ship_tracker.public_api --static ../frontend/dist` behind a TLS reverse proxy; never expose Vite (`5173`), watcher APIs (`8010`), `api_only` (`8012`), or PostgreSQL (`5433`).

---

## Data Sources and Attribution

- **AIS Telemetry (Public Demo Architecture):** [Open Waters](https://openwaters.io/) keyless AIS stream (largely relayed from [AISHub](https://www.aishub.net/)). Note that [AISHub terms](https://www.aishub.net/terms) distinguish on-screen credited display from raw position redistribution and introduce updated terms on `2027-01-01` for existing members; see also the [Open Waters License FAQ](https://openwaters.io/ais/faq/license/).
- **Live Streaming Upstream (`aisstream.io` Sunset):** The private watcher's WebSocket client (`ingest.py`) targets `wss://stream.aisstream.io/v0/stream`, which is scheduled to shut down on `2026-12-31` UTC and has disabled new API key sign-ups. [Open Waters AIS](https://openwaters.io/ais/alternatives/aisstream/) provides an AISStream-compatible endpoint (`wss://ais.openwaters.io/v0/stream`) that accepts the same subscription schema and `APIKey` field for live ingestion.
- **Sanctions Listings:** US Department of the Treasury [OFAC Specially Designated Nationals (SDN) List](https://sanctionslistservice.ofac.treas.gov/Home/SdnList) and European Union Regulation (EU) 833/2014 consolidated texts (`watchlist.yaml`, `data/cohorts/`).
- **Basemap:** [OpenFreeMap](https://openfreemap.org/), © OpenMapTiles, © OpenStreetMap contributors.
- **Private Pipeline Sources (Not in Public Demo):**
  - [Global Fishing Watch API v3](https://globalfishingwatch.org/our-apis/): Published outputs using GFW data must carry `"Powered by Global Fishing Watch"`.
  - Copernicus Data Space Ecosystem: Sentinel-1 GRD & Sentinel-2 L2A catalogue search metadata.

On-screen attribution links (`AISHub contributors`, `Open Waters AIS`, `OFAC SDN`, `OpenFreeMap`, `© OpenMapTiles`, `© OpenStreetMap contributors`) remain visible across all viewports in [`CreditsBar.svelte`](frontend/src/lib/demo/CreditsBar.svelte).

---

## Known Limitations

- **Self-Reported Telemetry:** AIS vessel names, IMOs, flags, destinations, draughts, speeds, and coordinates are broadcast by vessel transponders and can be inaccurate, stale, or spoofed. Receiver outages bias observed silence and coverage.
- **Thin Keyless Relay Resolution:** The Hormuz keyless AIS stream averaged ~2 updates/hour per ship—sufficient to observe static identity broadcasts but insufficient to verify STS meetings or AIS shutdowns.
- **Upcoming `aisstream.io` Shutdown (`2026-12-31` UTC):** `ingest.py` still defaults to `wss://stream.aisstream.io/v0/stream` and `aisstream.io` no longer issues new keys; running live WebSocket collection after December 31, 2026 requires pointing the client at a compatible stream such as Open Waters AIS (`wss://ais.openwaters.io/v0/stream`). Synthetic demos and mock/database tests are unaffected.
- **Aggregated GFW SAR Summaries:** The GFW 4Wings SAR report returns `0.01°` grid-cell counts rather than exact hull detections or timestamps; Phase-level SAR-to-dark-vessel cross-matching (`sar` anomalies) intentionally remains disabled.
- **Catalogue-Only Imagery Lookup:** `satellite.py` indexes scene footprints and tile-wide cloud percentages without downloading or inspecting imagery pixels.
- **Approximate Spatial Polygons & MMSI MIDs:** Anchorage exclusion boxes are inherited noise-suppression rectangles rather than surveyed hydrographic anchorage boundaries; MMSI MID codes indicate transmitter assignment rather than verified ship registry.
- **Scale & Tooling Notes:** Real-time broadcasting (`api.py`) uses an in-memory single-process `Broadcaster` (no Redis/bus). On-disk bundle tests in `test_hormuz.py` and archive manifest checksum tests in `test_watchlist.py` skip cleanly when excluded private datasets are absent. Vite emits a bundle chunk-size warning (~1.2 MB uncompressed MapLibre bundle; ~334 kB gzipped), and `ruff format --check` flags formatting differences in seven untouched backend modules.

---

## Future Development Opportunities

1. **Hull-Level SAR Detection Cross-Matching:** Integrate individual SAR ship-detection coordinates and scene acquisition timestamps (rather than `0.01°` binned grid summaries) to unlock dark-vessel candidate matching with uncertainty radii.
2. **Evaluated AI Narrative Pipeline:** Connect constrained LLM drafting against `facts.json`, run deterministic numeric/provenance verification (`checker_cuts`), and benchmark precision/omission rates on `testsets.py`'s committed `sealed` split.
3. **Copernicus Visual Review Queue Integration:** Automate cloud-masked quicklook thumbnail checks for high-priority `scene_request.json` candidates with human verification sign-off.
4. **Horizontal Broadcast & Code-Split Frontend:** Introduce Redis pub/sub for multi-worker FastAPI streaming and lazy-load MapLibre GL JS to reduce initial JS bundle size.

---

## License

Code in this repository is copyright © 2026 John Hendricks and released under the **MIT License** — see [`LICENSE`](LICENSE).

[`NOTICE`](NOTICE) explicitly excludes all third-party AIS recordings and positions, OFAC/EU sanctions extracts, generated investigative outputs/fixtures, the two AI-generated hull illustrations under `frontend/public/assets/demo/`, and third-party map tiles and fonts.
