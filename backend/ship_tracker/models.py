"""Pydantic v2 wire models shared by the REST and WebSocket APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _WireModel(BaseModel):
    """Base model: allow population by field name, serialise datetimes with Z."""

    model_config = ConfigDict(
        populate_by_name=True,
        json_encoders={
            datetime: lambda v: (
                v.astimezone().strftime("%Y-%m-%dT%H:%M:%SZ")
                if v.tzinfo is None
                else v.strftime("%Y-%m-%dT%H:%M:%SZ")
            ),
        },
    )


class Vessel(_WireModel):
    """Canonical vessel JSON shape used on REST and WebSocket.

    This is both an identity record (name/imo/flag/etc.) and the most recent
    kinematic report (lat/lon/course/speed/ts). It is emitted unchanged on
    `GET /api/vessels/live`, nested inside `GET /api/vessels/{mmsi}`, and used
    as the `data` payload for the `position` WebSocket message.
    """

    mmsi: int
    imo: int | None = None
    name: str | None = None
    ship_type: str | None = Field(default=None, description="Normalised: tanker/cargo/...")
    flag: str | None = None
    lat: float
    lon: float
    course: float | None = None
    speed: float | None = None
    heading: int | None = None
    destination: str | None = None
    ts: datetime
    watchlisted: bool = Field(default=False, description="On the OFAC-derived watchlist")


class TrailPoint(_WireModel):
    """A single historical position in a vessel's trail."""

    ts: datetime
    lat: float
    lon: float


class VesselDetail(_WireModel):
    """Response shape for `GET /api/vessels/{mmsi}`."""

    vessel: Vessel
    trail: list[TrailPoint]


class WSMessage(_WireModel):
    """Envelope for messages pushed over the WebSocket."""

    type: Literal["position", "error", "ack"]
    data: Any | None = None
