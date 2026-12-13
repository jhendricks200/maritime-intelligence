"""Runtime configuration + shared geographic constants."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from .watchlist import load_watchlist

# Load .env from the backend/ directory (parent of this package).
_BACKEND_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_BACKEND_ROOT / ".env")


# --- Geography --------------------------------------------------------------

# Strait of Hormuz bounding box. These coordinates intentionally cover a
# rectangle spanning the entrance to the Persian Gulf — the eastern-UAE coast
# (Fujairah) out through the strait into the northern Gulf of Oman, and up the
# southern Iranian coast toward Bandar Abbas. All downstream queries use this
# rectangle as the default spatial filter.
HORMUZ_BBOX = {
    "min_lat": 24.5,
    "max_lat": 27.0,
    "min_lon": 55.5,
    "max_lon": 58.5,
}


def hormuz_bbox_tuple() -> tuple[float, float, float, float]:
    """Return the Hormuz bbox as ``(min_lon, min_lat, max_lon, max_lat)``.

    This ordering matches the GeoJSON / WebSocket subscribe convention.
    """
    return (
        HORMUZ_BBOX["min_lon"],
        HORMUZ_BBOX["min_lat"],
        HORMUZ_BBOX["max_lon"],
        HORMUZ_BBOX["max_lat"],
    )


def hormuz_aisstream_boxes() -> list[list[list[float]]]:
    """Return the Hormuz bbox in AISStream's ``[[[lat, lon], [lat, lon]]]`` form."""
    return [
        [
            [HORMUZ_BBOX["min_lat"], HORMUZ_BBOX["min_lon"]],
            [HORMUZ_BBOX["max_lat"], HORMUZ_BBOX["max_lon"]],
        ]
    ]


WATCHLIST_PATH = Path(os.getenv("WATCHLIST_PATH", str(_BACKEND_ROOT.parent / "watchlist.yaml")))
WATCHLIST = load_watchlist(WATCHLIST_PATH)
BOXES = {name: box.bounds() for name, box in WATCHLIST.boxes.items()}
EXCLUSION_ZONES = {name: box.bounds() for name, box in WATCHLIST.exclusions.items()}

# Positions closer than this to a box edge are not trusted for gap detection
# (the vessel may simply have left the subscribed area).
BOX_EDGE_MARGIN_DEG = 0.1


def aisstream_boxes() -> list[list[list[float]]]:
    """All BOXES in AISStream's ``[[[lat, lon], [lat, lon]], ...]`` form."""
    return [[[b["min_lat"], b["min_lon"]], [b["max_lat"], b["max_lon"]]] for b in BOXES.values()]


# --- Settings ---------------------------------------------------------------


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


@dataclass(frozen=True)
class Settings:
    """Runtime settings, loaded once from environment variables."""

    database_url: str
    aisstream_api_key: str | None
    gfw_api_token: str | None
    mock_ais: bool
    host: str
    port: int

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=os.getenv(
                "DATABASE_URL",
                "postgresql://shiptracker:shiptracker@localhost:5433/shiptracker",
            ),
            aisstream_api_key=os.getenv("AISSTREAM_API_KEY") or None,
            gfw_api_token=os.getenv("GFW_API_TOKEN") or None,
            mock_ais=_env_bool("MOCK_AIS", default=True),
            host=os.getenv("HOST", "127.0.0.1"),
            port=int(os.getenv("PORT", "8010")),
        )


settings = Settings.from_env()
