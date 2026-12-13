"""The frontend tests read a snapshot of the public API built from the synthetic fixture.

This test rebuilds that snapshot and compares it with the committed file, so the
Python responses and the TypeScript tests cannot drift apart silently.

Refresh after an intended API change:
    UPDATE_FRONTEND_SNAPSHOT=1 uv run pytest tests/test_frontend_snapshot.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ship_tracker import demo_fixture, leads, public_api

SNAPSHOT = (
    Path(__file__).resolve().parents[2] / "frontend/src/lib/demo/__fixtures__/synthetic-api.json"
)


def build_snapshot(out: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    demo_fixture.generate(out)
    monkeypatch.setattr(leads, "HORMUZ", out / "cases" / "hormuz")
    monkeypatch.setattr(leads, "DEMO", out / "cases" / "demo_cases.json")
    monkeypatch.setattr(leads, "PACKS", out / "cases" / "sep" / "packs")
    monkeypatch.setattr(leads, "DECISIONS", out / "decisions.jsonl")
    monkeypatch.setenv("PUBLIC_POSITIONS", "approved")
    monkeypatch.delenv("PUBLIC_CASE_ALLOWLIST", raising=False)
    client = TestClient(public_api.create_public_app())
    snap: dict = {}
    opening = client.get("/api/opening?area=hormuz")
    assert opening.status_code == 200, opening.text
    snap["/api/opening?area=hormuz"] = opening.json()
    index = client.get("/api/leads").json()
    snap["/api/leads"] = index
    for lead in index["leads"]:
        r = client.get(f"/api/leads/{lead['id']}")
        assert r.status_code == 200, r.text
        snap[f"/api/leads/{lead['id']}"] = r.json()
    return snap


def test_frontend_snapshot_matches_public_api(tmp_path, monkeypatch):
    snap = build_snapshot(tmp_path / "synth", monkeypatch)
    text = json.dumps(snap, indent=1, sort_keys=True) + "\n"
    if os.environ.get("UPDATE_FRONTEND_SNAPSHOT") == "1":
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(text)
    assert SNAPSHOT.exists(), "run with UPDATE_FRONTEND_SNAPSHOT=1 to create it"
    assert json.loads(SNAPSHOT.read_text()) == snap, (
        "frontend snapshot is stale; rerun with UPDATE_FRONTEND_SNAPSHOT=1"
    )
