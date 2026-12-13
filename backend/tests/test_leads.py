import json
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from synthetic_packs import write_packs

from ship_tracker import leads


@pytest.fixture
def client(tmp_path, monkeypatch):
    packs = sorted(leads.PACKS.glob("*/facts.json"))
    if not packs:
        # Clean checkout: the real packs are private. Use a SYNTHETIC pack instead.
        monkeypatch.setattr(leads, "PACKS", tmp_path / "packs")
        monkeypatch.setattr(leads, "REPORTS", tmp_path / "reports")
        packs = [write_packs(tmp_path / "packs")]
    monkeypatch.setattr(leads, "DECISIONS", tmp_path / "decisions.jsonl")
    app = FastAPI()
    app.include_router(leads.router)
    return TestClient(app), json.loads(packs[0].read_text())


def test_record_mode_masks_identity_times_and_coordinates(client):
    c, f = client
    body = c.get(f"/api/leads/{f['case_id']}?record=1").text
    for tag in ("A", "B"):
        if not f["status"][f"ship_{tag}_listed"]:
            assert str(f["evidence"][f"ship_{tag}"]["mmsi"]) not in body
            name = f["evidence"][f"ship_{tag}"]["name"]
            assert not name or name not in body
    assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}", body)
    assert '"lat"' not in body and '"lon"' not in body


def test_every_sentence_has_a_source_and_no_cargo_claim(client):
    c, f = client
    d = c.get(f"/api/leads/{f['case_id']}?record=1").json()
    assert d["sentences"]
    for s in d["sentences"]:
        assert s["source"]["label"] and s["source"]["layer"]
        assert not re.search(r"\b(transferred|loaded|offloaded|smuggl)", s["text"], re.I)


def test_decisions_are_recorded_and_undoable(client):
    c, f = client
    cid = f["case_id"]
    assert (
        c.post(f"/api/leads/{cid}/decision", json={"decision": "escalate"}).json()["decision"]
        == "escalate"
    )
    assert (
        c.post(f"/api/leads/{cid}/decision", json={"decision": "undo"}).json()["decision"] is None
    )
    assert c.post(f"/api/leads/{cid}/decision", json={"decision": "bogus"}).status_code == 400
