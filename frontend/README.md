# Frontend (`ship-tracker-frontend`)

Vite 7 + Svelte 5 + TypeScript + MapLibre GL JS 5 evidence-review interface for the Hormuz tanker identity demo: opening vessel comparison, 16-vessel fleet overview, Sharjah anchorage group, expandable case files, and interactive timeline playback.

## Development (with the Vite proxy)

```bash
npm ci
npm run dev          # http://localhost:5173
```

The Vite dev server proxies `/api/*` (REST and WebSocket) to `SHIP_API`, which defaults to `http://127.0.0.1:8012` (`uv run python -m ship_tracker.api_only` in `../backend`). To target another service:

```bash
SHIP_API=http://127.0.0.1:8020 npm run dev    # public read-only API (practice review)
SHIP_API=http://127.0.0.1:8010 npm run dev    # watcher API (no case endpoints)
```

For a clean checkout without real datasets, launch the public demo with the synthetic fixture from the repository root:

```bash
./scripts/public_demo.sh --synthetic
```

The Vite dev server is for local development only; never expose it directly to visitors.

## Public demo mode

In production/public deployments, the built app (`dist/`) is served directly by `ship_tracker.public_api`:

```bash
npm run build
cd ../backend
uv run python -m ship_tracker.public_api --static ../frontend/dist   # 127.0.0.1:8020
```

Or run `../scripts/public_demo.sh` (`--synthetic` for fabricated UI demo fixtures). When `review_mode: "practice"` is returned, review buttons store choices solely in browser-tab `sessionStorage` without making any backend write requests. When positions are withheld (`positions: "withheld"`), no coordinates or tracks are sent and the map displays a withholding notice. Synthetic datasets render an explicit `SYNTHETIC test data` badge on screen.

## Fail-closed API policy (no mock fallback)

The UI renders strictly what the API returns. When the API is unreachable or case files are absent (`HTTP 503`), the app renders an explicit error screen naming the failed request instead of inventing vessels. Do not add silent mock fallbacks; use `ship_tracker.demo_fixture` when testing UI behavior offline.

## Scripts

- `npm run dev` — Vite dev server with hot reload
- `npm run check` — `svelte-check` TypeScript and template check
- `npm run build` — production build into `dist/`
- `npm test` — Vitest unit test suite (`store.test.ts`, `vesselLookup.test.ts`, `mapPadding.test.ts`)

## Contract sync

API payload schemas originate in `backend/ship_tracker/leads.py` and `public_api.py`; TypeScript types live under `src/lib/demo/`. Backend snapshot test `backend/tests/test_frontend_snapshot.py` verifies `src/lib/demo/__fixtures__/synthetic-api.json` remains synchronized with the Python API.

## Credits and visual assets

- **Basemap:** [OpenFreeMap](https://openfreemap.org/), © OpenMapTiles, © OpenStreetMap contributors.
- **AIS & Sanctions:** Credits and links (`AISHub contributors`, `Open Waters AIS`, `OFAC SDN`) remain rendered in [`CreditsBar.svelte`](src/lib/demo/CreditsBar.svelte).
- **Illustrations:** The two tanker hull illustrations in `public/assets/demo/` (`vlcc_hull_blueprint.jpg`, `vlcc_hull_xray.jpg`) were AI-generated (retaining C2PA metadata) and are excluded from the MIT code licence — see [`../NOTICE`](../NOTICE).
