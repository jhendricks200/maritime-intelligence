"""Database reachability gate shared by the watcher's loops.

When Postgres goes away (Docker stopped, laptop asleep) every loop would
otherwise log a traceback per AIS frame or per cycle; in September that wrote
21 GB in ten weeks. Instead the first connection error marks the database down,
loops wait here with exponential backoff (5 s doubling to 10 min), and the
outage is reported once when it starts, once an hour while it lasts, and once
when it ends.
"""

from __future__ import annotations

import asyncio
import logging
import time

import asyncpg

from . import db

logger = logging.getLogger(__name__)

FIRST_RETRY_S = 5.0
MAX_BACKOFF_S = 600.0
REPORT_EVERY_S = 3600.0

_CONNECTION_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    ConnectionError,
    TimeoutError,
    asyncpg.PostgresConnectionError,
    asyncpg.InterfaceError,
    asyncpg.CannotConnectNowError,
)


class DatabaseDown(Exception):
    """Raised by a loop body to hand control to :func:`wait_until_up`."""


class _State:
    down_since: float | None = None
    last_report: float = 0.0
    dropped: int = 0


_state = _State()
_lock: asyncio.Lock | None = None


def is_connection_error(exc: BaseException) -> bool:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        if isinstance(cur, (DatabaseDown, *_CONNECTION_ERRORS)):
            return True
        seen.add(id(cur))
        cur = cur.__cause__ or cur.__context__
    return False


def is_down() -> bool:
    return _state.down_since is not None


def mark_down(exc: BaseException | None = None) -> None:
    if _state.down_since is None:
        _state.down_since = time.monotonic()
        _state.last_report = _state.down_since
        _state.dropped = 0
        logger.warning(
            "Postgres unreachable (%s); pausing collection and retrying with backoff up to %d min",
            type(exc).__name__ if exc else "unknown",
            int(MAX_BACKOFF_S // 60),
        )


def note_dropped(n: int = 1) -> None:
    _state.dropped += n


async def _ping() -> bool:
    try:
        pool = await db.init_pool()
        await asyncio.wait_for(pool.fetchval("SELECT 1"), timeout=10)
        return True
    except Exception:
        return False


async def wait_until_up() -> None:
    """Return at once if the database is up; otherwise block until it is."""
    global _lock
    if _state.down_since is None:
        return
    if _lock is None:
        _lock = asyncio.Lock()
    async with _lock:
        delay = FIRST_RETRY_S
        while _state.down_since is not None:
            if await _ping():
                hours = (time.monotonic() - _state.down_since) / 3600
                logger.info(
                    "Postgres reachable again after %.1f h; %d AIS frames dropped during the outage",
                    hours,
                    _state.dropped,
                )
                _state.down_since = None
                return
            now = time.monotonic()
            if now - _state.last_report >= REPORT_EVERY_S:
                logger.warning(
                    "Postgres still unreachable after %.1f h; next check in %d s",
                    (now - _state.down_since) / 3600,
                    int(delay),
                )
                _state.last_report = now
            await asyncio.sleep(delay)
            delay = min(delay * 2, MAX_BACKOFF_S)


class RateLimitedTraceback:
    """Log a traceback at most once per ``every`` seconds; count the rest."""

    def __init__(self, log: logging.Logger, message: str, every: float = 60.0) -> None:
        self.log, self.message, self.every = log, message, every
        self.last = 0.0
        self.suppressed = 0

    def __call__(self) -> None:
        now = time.monotonic()
        if now - self.last >= self.every:
            suffix = f" ({self.suppressed} similar suppressed)" if self.suppressed else ""
            self.log.exception("%s%s", self.message, suffix)
            self.last, self.suppressed = now, 0
        else:
            self.suppressed += 1
