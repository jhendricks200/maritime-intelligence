from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from ship_tracker.watchlist import Watchlist, load_watchlist


def sample():
    return dict(
        version=1,
        boxes={"test": dict(min_lat=0, max_lat=1, min_lon=0, max_lon=1, description="test")},
        vessels=[
            dict(
                cohort="test",
                imo=9074729,
                why="test fixture only",
                sources=[
                    dict(
                        url="https://example.org/record",
                        authority="fixture",
                        retrieved_at="2026-09-19T00:00:00Z",
                    )
                ],
            )
        ],
    )


def test_identifier_matching_rejects_conflicting_imo_and_ignores_names():
    watch = Watchlist.model_validate(sample())
    assert watch.matches(9074729)
    assert not watch.matches(None)
    assert not watch.matches(9773421)
    assert not watch.matches(None)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["boxes"]["test"].update(max_lat=0),
        lambda d: d["boxes"]["test"].update(min_lat=float("nan")),
        lambda d: d["boxes"]["test"].update(min_lon=True),
        lambda d: d["vessels"][0].update(imo=9074720),
        lambda d: d["vessels"][0].update(imo=None),
        lambda d: d["vessels"][0].update(mmsi="123456789"),
        lambda d: d["vessels"][0]["sources"][0].update(url="file:///etc/passwd"),
        lambda d: d["vessels"].append(deepcopy(d["vessels"][0])),
    ],
)
def test_invalid_config_fails_before_startup(mutate):
    data = sample()
    mutate(data)
    with pytest.raises(ValidationError):
        Watchlist.model_validate(data)


def test_duplicate_yaml_keys_fail(tmp_path):
    path = tmp_path / "watchlist.yaml"
    path.write_text("version: 1\nversion: 1\nboxes: {}\n")
    with pytest.raises(ValueError, match="duplicate YAML key"):
        load_watchlist(path)


def test_shipped_boxes_feed_both_clients():
    from ship_tracker.config import BOXES, aisstream_boxes
    from ship_tracker.gfw import _parse_box

    assert set(BOXES) == {
        "hormuz",
        "fujairah_opl",
        "kerch_approaches",
        "laconian_gulf",
        "malaysia_eopl",
    }
    assert len(aisstream_boxes()) == 5
    for name, box in BOXES.items():
        assert _parse_box(name) == box
    assert load_watchlist(Path(__file__).resolve().parents[2] / "watchlist.yaml")


def test_seed_provenance_matches_archives():
    import hashlib
    import json

    root = Path(__file__).resolve().parents[2]
    directory = root / "data" / "sanctions"
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        pytest.skip(
            f"sanctions archive manifest not present ({manifest_path.relative_to(root)} "
            "is git-ignored and absent on clean checkouts)"
        )
    manifest = json.loads(manifest_path.read_text())
    for record in manifest["snapshots"]:
        assert (
            hashlib.sha256((directory / record["path"]).read_bytes()).hexdigest()
            == record["sha256"]
        )
    watch = load_watchlist(root / "watchlist.yaml")
    assert {"OFAC", "European Union"} <= {
        source.authority for vessel in watch.vessels for source in vessel.sources
    }
    archive_urls = {record["url"] for record in manifest["snapshots"]}
    assert all(source.url in archive_urls for vessel in watch.vessels for source in vessel.sources)
