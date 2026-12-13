"""Append every raw AISStream frame to hourly gzip JSON-lines files.

The database keeps only parsed fields; the raw frames let later work re-parse
anything we did not store (dimensions, ETA, class B reports) without having to
re-collect. Files land in data/raw/aisstream/<stream>/YYYY-MM-DD/HH.jsonl.gz
(UTC), one line per frame, prefixed with the receive time. Frames never carry
the API key, so nothing secret is written.
"""

from __future__ import annotations

import gzip
import logging
import os
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

logger = logging.getLogger(__name__)

ROOT = Path(os.getenv("RAW_ARCHIVE_DIR", Path(__file__).resolve().parents[2] / "data" / "raw" / "aisstream"))
ENABLED = os.getenv("RAW_ARCHIVE", "1") not in ("0", "false", "no")

_open: dict[str, tuple[str, IO[bytes]]] = {}
_failed = False
_last_flush = 0.0
FLUSH_EVERY_S = 30.0


def save(raw: str | bytes, stream: str = "regional") -> None:
    """Write one frame. Never raises: archiving must not stop collection."""
    global _failed, _last_flush
    if not ENABLED:
        return
    try:
        now = datetime.now(tz=UTC)
        key = now.strftime("%Y-%m-%d/%H")
        cur = _open.get(stream)
        if cur is None or cur[0] != key:
            if cur is not None:
                cur[1].close()
            path = ROOT / stream / f"{key}.jsonl.gz"
            path.parent.mkdir(parents=True, exist_ok=True)
            _open[stream] = cur = (key, gzip.open(path, "ab", compresslevel=6))  # noqa: SIM115 kept open for the hour
        body = raw if isinstance(raw, bytes) else raw.encode("utf-8")
        cur[1].write(now.isoformat().encode() + b"\t" + body.rstrip(b"\n") + b"\n")
        mono = time.monotonic()
        if mono - _last_flush >= FLUSH_EVERY_S:
            # Sync-flush so a crash loses at most ~30 s and the file stays readable.
            for _, fh in _open.values():
                fh.flush()
            _last_flush = mono
        _failed = False
    except Exception:
        if not _failed:
            logger.exception("Raw AIS archive write failed (collection continues)")
        _failed = True


def close_all() -> None:
    for _, fh in _open.values():
        with suppress(Exception):
            fh.close()
    _open.clear()
