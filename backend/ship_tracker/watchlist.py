"""Validated operator configuration and identity matching; no name-only matches."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Box(_Model):
    min_lat: float = Field(ge=-90, le=90)
    max_lat: float = Field(ge=-90, le=90)
    min_lon: float = Field(ge=-180, le=180)
    max_lon: float = Field(ge=-180, le=180)
    description: str = Field(min_length=1)

    @field_validator("min_lat", "max_lat", "min_lon", "max_lon", mode="before")
    @classmethod
    def numeric(cls, value):
        if isinstance(value, bool) or not isinstance(value, (float, int)):
            raise ValueError("bounds must be numeric")
        return value

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.min_lat >= self.max_lat or self.min_lon >= self.max_lon:
            raise ValueError("box bounds must increase; split antimeridian boxes")
        return self

    def bounds(self) -> dict[str, float]:
        return self.model_dump(exclude={"description"})


class Source(_Model):
    url: str
    authority: str = Field(min_length=1)
    record_id: str | None = None
    retrieved_at: datetime

    @field_validator("url")
    @classmethod
    def source_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("source must be an HTTP(S) URL")
        return value

    @field_validator("retrieved_at")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("retrieval timestamp must include timezone")
        return value


class WatchedVessel(_Model):
    imo: Annotated[StrictInt, Field(ge=1000000, le=9999999)]
    cohort: str = Field(min_length=1)
    cohorts: list[str] = Field(default_factory=list)
    source_name: str | None = None
    why: str = Field(min_length=1)
    sources: list[Source] = Field(min_length=1)

    @model_validator(mode="after")
    def identifiers(self) -> Self:
        if self.imo is not None:
            digits = [int(d) for d in str(self.imo)]
            if (
                sum(d * w for d, w in zip(digits[:6], range(7, 1, -1), strict=True)) % 10
                != digits[-1]
            ):
                raise ValueError("invalid IMO check digit")
        return self

    def matches(self, imo: int | None) -> bool:
        return self.imo == imo


class Watchlist(_Model):
    version: Literal[1]
    boxes: dict[str, Box] = Field(min_length=1)
    exclusions: dict[str, Box] = Field(default_factory=dict)
    vessels: list[WatchedVessel] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique(self) -> Self:
        for field in ("imo",):
            values = [getattr(v, field) for v in self.vessels if getattr(v, field) is not None]
            if len(values) != len(set(values)):
                raise ValueError(f"duplicate {field}; combine source records into one entry")
        for name in (*self.boxes, *self.exclusions):
            if not name or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in name):
                raise ValueError("area names must use lowercase letters, digits and underscores")
        return self

    def matches(self, imo: int | None) -> list[WatchedVessel]:
        return [v for v in self.vessels if v.matches(imo)]


class _UniqueLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise ValueError(f"duplicate YAML key: {key}")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load_watchlist(path: Path) -> Watchlist:
    try:
        data = yaml.load(path.read_text(), Loader=_UniqueLoader)
        return Watchlist.model_validate(data)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"Invalid watchlist {path}: {exc}") from exc
