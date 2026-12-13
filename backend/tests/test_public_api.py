"""The public demo boundary: read-only, approved cases only, no shared review state."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from ship_tracker import api_only, demo_fixture, leads, public_api


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    out = tmp_path_factory.mktemp("synthetic-public")
    r = demo_fixture.generate(out)
    # A private identity pack outside the listed fleet and a private encounter pack:
    # neither may ever be served publicly.
    extra = dict(r["packs"][1], case_id="h1999990", imo=1999990)
    d = out / "cases" / "hormuz" / "packs" / "h1999990"
    d.mkdir(parents=True)
    (d / "facts.json").write_text(json.dumps(extra))
    enc = out / "cases" / "sep" / "packs" / "e-private"
    enc.mkdir(parents=True)
    (enc / "facts.json").write_text(json.dumps({"case_id": "e-private", "kind": "encounter"}))
    return out, r


@pytest.fixture
def env(synth, tmp_path, monkeypatch):
    out, r = synth
    monkeypatch.setattr(leads, "HORMUZ", out / "cases" / "hormuz")
    monkeypatch.setattr(leads, "DEMO", out / "cases" / "demo_cases.json")
    monkeypatch.setattr(leads, "PACKS", out / "cases" / "sep" / "packs")
    monkeypatch.setattr(leads, "DECISIONS", tmp_path / "decisions.jsonl")
    monkeypatch.delenv("PUBLIC_POSITIONS", raising=False)
    monkeypatch.delenv("PUBLIC_CASE_ALLOWLIST", raising=False)
    return out, r, monkeypatch, tmp_path


@pytest.fixture
def client(env):
    return TestClient(public_api.create_public_app())


def test_index_lists_only_the_listed_fleet(client, env):
    _, r, _, _ = env
    ids = {x["id"] for x in client.get("/api/leads").json()["leads"]}
    assert ids == {p["case_id"] for p in r["packs"]}
    assert len(ids) == 16
    assert "h1999990" not in ids and "e-private" not in ids


def test_unrelated_cases_and_private_routes_are_404(client):
    for path in (
        "/api/leads/h1999990",
        "/api/leads/e-private",
        "/api/leads/..%2F..%2Fdecisions",
        "/api/leads/h1000100/tracks",
        "/api/vessels",
        "/api/healthz/../vessels",
        "/api/opening?area=singapore",
    ):
        assert client.get(path).status_code == 404, path


def test_public_host_cannot_save_decisions(client, env):
    _, _, _, tmp = env
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        r = client.request(method, "/api/leads/h1000100/decision", json={"decision": "escalate"})
        assert r.status_code == 405
    assert not (tmp / "decisions.jsonl").exists()
    assert client.post("/api/leads", json={}).status_code == 404


def test_second_browser_sees_no_review_state(env):
    a = TestClient(public_api.create_public_app())
    b = TestClient(public_api.create_public_app())
    a.post("/api/leads/h1000100/decision", json={"decision": "escalate"})
    for c in (a, b):
        d = c.get("/api/leads/h1000100").json()
        assert d["decision"] is None and d["review_mode"] == "practice"
        assert "browser tab" in d["review_note"]
    assert all(x["decision"] is None for x in b.get("/api/leads").json()["leads"])


def test_opening_drops_background_traffic_and_private_fields(client):
    o = client.get("/api/opening?area=hormuz").json()
    assert "traffic" not in o
    assert "listed_mmsi" not in o["identity"]
    assert o["review_mode"] == "practice"
    assert o["synthetic"] is True
    assert {s["case_id"] for s in o["fleet"]} <= {
        x["id"] for x in client.get("/api/leads").json()["leads"]
    }


def test_positions_are_withheld_by_default(client):
    o = client.get("/api/opening?area=hormuz").json()
    assert o["positions"] == "withheld" and "withheld" in o["positions_note"]
    assert o["track"]["points"] == []
    assert all(s["lon"] is None and s["lat"] is None for s in o["fleet"])
    assert o["cluster"]["center"] is None
    assert all(m["lon"] is None for m in o["cluster"]["members"])
    body = json.dumps(o)
    assert not re.search(r'"(lon|lat)": -?\d', body)
    lead = client.get("/api/leads/h1000100").text
    assert '"points"' not in lead


def test_positions_are_served_once_approved(env):
    _, _, mp, _ = env
    mp.setenv("PUBLIC_POSITIONS", "approved")
    o = TestClient(public_api.create_public_app()).get("/api/opening?area=hormuz").json()
    assert o["positions"] == "approved"
    assert len(o["track"]["points"]) > 10
    assert all(isinstance(s["lon"], float) for s in o["fleet"])


def test_allowlist_narrows_cases(env):
    _, r, mp, tmp = env
    keep = [r["opening"], r["packs"][3]["case_id"]]
    f = tmp / "allow.txt"
    f.write_text("# approved\n" + "\n".join([*keep, "h1999990"]) + "\n")
    mp.setenv("PUBLIC_CASE_ALLOWLIST", str(f))
    c = TestClient(public_api.create_public_app())
    assert {x["id"] for x in c.get("/api/leads").json()["leads"]} == set(keep)
    assert c.get(f"/api/leads/{r['packs'][5]['case_id']}").status_code == 404
    assert c.get("/api/leads/h1999990").status_code == 404
    o = c.get("/api/opening").json()
    assert {s["case_id"] for s in o["fleet"]} == set(keep)
    assert o["stats"]["listed_heard"] == 2


def test_missing_data_reports_clearly(tmp_path, monkeypatch):
    monkeypatch.setattr(leads, "HORMUZ", tmp_path / "none")
    monkeypatch.setattr(leads, "DEMO", tmp_path / "demo_cases.json")
    c = TestClient(public_api.create_public_app())
    h = c.get("/api/healthz").json()
    assert h["ok"] is False and "source-only checkout" in h["problems"][0]
    assert c.get("/api/opening").status_code == 503
    assert c.get("/api/leads").json()["leads"] == []


def test_api_responses_are_not_cached(client):
    r = client.get("/api/leads")
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_serves_built_frontend(env, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>demo</title>")
    c = TestClient(public_api.create_public_app(str(dist)))
    assert "demo" in c.get("/").text
    assert c.get("/api/leads").status_code == 200


def test_private_api_refuses_non_loopback_hosts():
    assert api_only.is_loopback("127.0.0.1")
    assert api_only.is_loopback("::1")
    assert api_only.is_loopback("localhost")
    assert not api_only.is_loopback("0.0.0.0")
    assert not api_only.is_loopback("192.168.1.5")


@pytest.mark.parametrize("count", [1, 2, 3])
def test_filtered_anchorage_and_fleet_totals(env, count):
    _, r, mp, tmp = env
    watch = leads._watch()
    members = watch["cluster"]["members"]
    keep = [r["opening"], *(f"h{m['imo']}" for m in members[:count])]
    allow = tmp / "restricted.txt"
    allow.write_text("\n".join(keep))
    mp.setenv("PUBLIC_CASE_ALLOWLIST", str(allow))
    for s in watch["fleet"]:
        s["mmsi_landlocked"] = s["imo"] in {members[0]["imo"], members[-1]["imo"]}
    watch["area"]["listed_landlocked_flag"] = 2
    mp.setattr(leads, "_watch", lambda: json.loads(json.dumps(watch)))
    o = public_api.public_opening(True)
    assert o["stats"]["listed_heard"] == count + 1
    assert o["stats"]["listed_name_differs"] == sum(s["name_differs"] for s in o["fleet"])
    assert o["stats"]["listed_landlocked_flag"] == 1
    assert sum(s["in_cluster"] for s in o["fleet"]) == (count if count >= 3 else 0)
    if count < 3:
        assert o["cluster"] is None
        return
    group = o["cluster"]
    assert group["ships"] == 3
    assert group["center"] is None
    assert group["report_spread_min"] == 6
    assert "6 minutes apart" in group["note"]
    assert all(m["t"] is None and m["lon"] is None for m in group["members"])
    mp.setenv("PUBLIC_POSITIONS", "approved")
    visible = public_api.public_opening(False)["cluster"]
    assert visible["center"] == [
        round(sum(m[k] for m in members[:3]) / 3, 4) for k in ("lon", "lat")
    ]
    assert visible["span_km"] == group["span_km"] < watch["cluster"]["span_km"]
