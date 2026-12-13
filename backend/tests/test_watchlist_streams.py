import pytest

from ship_tracker.watchlist_streams import WORLD, in_configured_area, subscription


def test_discovery_is_global_and_position_filters_are_runtime_only():
    assert subscription()["BoundingBoxes"] == WORLD
    assert subscription()["FilterMessageTypes"] == ["ShipStaticData"]
    assert "FiltersShipMMSI" not in subscription()
    assert subscription({222222222, 111111111})["FiltersShipMMSI"] == ["111111111", "222222222"]
    with pytest.raises(ValueError):
        subscription(set())


def test_global_positions_are_not_duplicated_in_regional_stream():
    assert in_configured_area({"Message": {"PositionReport": {"Latitude": 26, "Longitude": 56}}})
    assert not in_configured_area({"Message": {"PositionReport": {"Latitude": 0, "Longitude": 0}}})
