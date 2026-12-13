"""Read-only public demo API: the approved Hormuz identity cases and nothing else.

This is the only process meant to face visitors. It never opens the database,
never mounts the private REST/WebSocket API or the case-review endpoint, and
never writes a file. The private research service (``api_only`` and the
watcher) stays on loopback.

    SHIP_TRACKER_OUTPUTS=../outputs uv run python -m ship_tracker.public_api --port 8020

What it serves:

* ``GET /api/opening?area=hormuz``: the opening case, the listed fleet and the
  Sharjah group, without the background traffic positions.
* ``GET /api/leads`` and ``GET /api/leads/{id}``: permitted identity cases only.
  Any other id is a 404. Review decisions are not stored here: the response
  says ``review_mode: "practice"`` and the browser keeps practice choices in
  its own tab.
* ``GET /api/healthz``: whether the case data is present.

Permitted cases are the identity packs whose IMO is in the listed fleet,
narrowed by ``PUBLIC_CASE_ALLOWLIST`` (a file with one case id per line) when
set.

Positions are withheld unless ``PUBLIC_POSITIONS=approved``. Redistributing
AIS coordinates depends on each data source's terms, so the default sends no
track points, fleet positions or group coordinates. Set ``approved`` only after
the rights for every included source are confirmed.

If ``PUBLIC_STATIC_DIR`` points at a built frontend (``frontend/dist``), it is
served from ``/`` so one process is the whole public surface. Never put the Vite
development proxy in front of visitors.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import leads

log = logging.getLogger(__name__)

POSITIONS_WITHHELD_NOTE = (
    "Positions are withheld in this public demo until the rights to redistribute "
    "each AIS source are confirmed. Names, identifiers and case text are shown."
)
PRACTICE_NOTE = "Practice review: choices stay in this browser tab and are not sent to anyone."


def positions_mode() -> str:
    return (
        "approved" if os.environ.get("PUBLIC_POSITIONS", "").lower() == "approved" else "withheld"
    )


def _allowlist() -> set[str] | None:
    path = os.environ.get("PUBLIC_CASE_ALLOWLIST")
    if not path:
        return None
    lines = Path(path).read_text().splitlines()
    return {x.strip() for x in lines if x.strip() and not x.startswith("#")}


def permitted_ids() -> set[str]:
    """Identity cases for the listed Hormuz fleet, optionally narrowed by the allowlist."""
    watch = leads.HORMUZ / "watch.json"
    if not watch.is_file():
        return set()
    fleet = {f"h{s['imo']}" for s in json.loads(watch.read_text()).get("fleet", [])}
    ids = {
        p.parent.name
        for p in (leads.HORMUZ / "packs").glob("*/facts.json")
        if p.parent.name in fleet
    }
    allow = _allowlist()
    return ids & allow if allow is not None else ids


def _permitted_pack(case_id: str) -> dict:
    if case_id not in permitted_ids():
        raise HTTPException(404, "no such case")
    f = leads._pack(case_id)
    if f.get("kind") != "identity":
        raise HTTPException(404, "no such case")
    return f


def public_opening(record: bool) -> dict[str, Any]:
    ids = permitted_ids()
    case = leads._demo().get("hormuz_case", leads.DEFAULT_HORMUZ_CASE)
    if case not in ids:
        raise HTTPException(503, leads.MISSING_DATA)
    o = leads._hormuz_opening(record, case, allowed=ids)
    o.pop("traffic", None)
    o["identity"].pop("listed_mmsi", None)
    o["positions"] = positions_mode()
    if o["positions"] == "withheld":
        o["positions_note"] = POSITIONS_WITHHELD_NOTE
        o["track"] = {"points": [], "gaps": []}
        for s in o["fleet"]:
            s["lon"] = s["lat"] = None
        if o.get("cluster"):
            o["cluster"]["center"] = None
            for m in o["cluster"]["members"]:
                m["lon"] = m["lat"] = None
    o["review_mode"] = "practice"
    return o


def public_lead(case_id: str, record: bool) -> dict[str, Any]:
    d = leads._identity_lead(_permitted_pack(case_id), record)
    d["review_mode"] = "practice"
    d["review_note"] = PRACTICE_NOTE
    d["decision"] = None
    return d


def public_leads() -> dict[str, Any]:
    out = []
    for cid in sorted(permitted_ids()):
        f = leads._pack(cid)
        if f.get("kind") == "identity":
            out.append(leads._identity_summary(f) | {"decision": None})
    return {"leads": out, "demo": None, "review_mode": "practice"}


def create_public_app(static_dir: str | None = None) -> FastAPI:
    app = FastAPI(
        title="Ship Tracker public demo",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def _headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/api/healthz")
    async def healthz() -> dict[str, Any]:
        problems = leads.data_problems()
        return {
            "ok": not problems,
            "problems": problems,
            "cases": len(permitted_ids()),
            "positions": positions_mode(),
        }

    @app.get("/api/opening")
    async def opening(record: int = 0, area: str | None = None) -> dict[str, Any]:
        if area not in (None, "hormuz"):
            raise HTTPException(404, "only the Hormuz demo is public")
        return public_opening(bool(record))

    @app.get("/api/leads")
    async def leads_index(record: int = 0) -> dict[str, Any]:
        return public_leads()

    @app.get("/api/leads/{case_id}")
    async def lead(case_id: str, record: int = 0) -> dict[str, Any]:
        return public_lead(case_id, bool(record))

    @app.api_route("/api/leads/{case_id}/decision", methods=["POST", "PUT", "PATCH", "DELETE"])
    async def no_decisions(case_id: str) -> JSONResponse:
        return JSONResponse(
            {"detail": "The public demo does not store review decisions. " + PRACTICE_NOTE},
            status_code=405,
            headers={"Allow": ""},
        )

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def not_public(rest: str) -> JSONResponse:
        return JSONResponse({"detail": "not part of the public demo"}, status_code=404)

    static = static_dir or os.environ.get("PUBLIC_STATIC_DIR")
    if static and Path(static, "index.html").is_file():
        app.mount("/", StaticFiles(directory=static, html=True), name="static")
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8020)
    parser.add_argument("--static", help="built frontend folder to serve from / (frontend/dist)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    for p in leads.data_problems():
        log.warning("%s", p)
    log.info("positions: %s; permitted cases: %d", positions_mode(), len(permitted_ids()))
    uvicorn.run(create_public_app(args.static), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
