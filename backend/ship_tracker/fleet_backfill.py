"""Resumable historical job in the watcher's existing GFW coroutine."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .gfw import GFWClient, GFWError

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "outputs/fleet"
log = logging.getLogger(__name__)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, default=str) + "\n")
    tmp.replace(path)


class BudgetPause(GFWError):
    pass


class FleetClient(GFWClient):
    """Persistent conservative account reserve; at most four identity requests in flight."""

    async def _request(self, method, path, **kwargs):
        budget_path = OUT / "request-budget.json"
        budget = json.loads(budget_path.read_text()) if budget_path.exists() else {}
        today = datetime.now(UTC).date().isoformat()
        if budget.get("date") != today:
            budget = {"date": today, "requests": 0}
        if (
            budget["requests"] >= 8000
            or budget.get("provider_remaining", 50000) <= 2000
            or budget.get("monthly_remaining", 1500000) <= 2000
        ):
            raise BudgetPause(
                "Daily backfill allowance exhausted; reserving ordinary watcher capacity"
            )
        budget["requests"] += 1
        save(budget_path, budget)
        await asyncio.sleep(0.3)
        try:
            result = await super()._request(method, path, **kwargs)
        except GFWError as exc:
            if "-> 429" in str(exc):
                budget["provider_remaining"] = 0
                save(budget_path, budget)
                raise BudgetPause("Provider rate limit; wait until next UTC day") from None
            raise
        # Other in-flight identity calls may already have incremented the counter.
        budget = json.loads(budget_path.read_text())
        for name, field in [
            ("x-ratelimit-daily-remaining-requests", "provider_remaining"),
            ("x-ratelimit-monthly-remaining-requests", "monthly_remaining"),
        ]:
            value = self.rate_headers.get(name)
            if value and value.isdigit():
                budget[field] = int(value)
        save(budget_path, budget)
        if budget.get("monthly_remaining", 1500000) <= 2000:
            raise BudgetPause("Monthly provider reserve reached")
        return result


async def run_backfill(pool):
    """Return False while rate-paused; completed IMOs are never fetched again."""
    from .gfw_poller import store_events

    job_path = OUT / "job.json"
    if not job_path.exists():
        return True
    job = json.loads(job_path.read_text())
    if job.get("status") == "complete":
        return True
    cohort = json.loads((OUT / "cohort.json").read_text())
    state_path = OUT / "progress.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"vessels": {}}
    start = datetime.fromisoformat(job["start"])
    end = datetime.fromisoformat(job["query_end_exclusive"])
    pending = [
        v
        for v in cohort
        if state["vessels"].get(str(v["imo"]), {}).get("status") not in ("complete", "unresolved")
        and state["vessels"].get(str(v["imo"]), {}).get("attempts", 0) < 3
    ]
    async with FleetClient() as client:
        for offset in range(0, len(pending), 20):
            batch = pending[offset : offset + 20]
            resolved = []
            client.responses.clear()
            try:
                semaphore = asyncio.Semaphore(4)

                async def resolve(vessel, semaphore=semaphore):
                    async with semaphore:
                        imo = vessel["imo"]
                        identity_path = OUT / "identities" / f"{imo}.json"
                        if identity_path.exists():
                            return json.loads(identity_path.read_text())
                        hits = await client.search_vessels(str(imo), limit=50)
                        save(identity_path, hits)
                        save(OUT / "search-responses" / f"{imo}.json", client.responses[-1])
                        return hits

                results = await asyncio.gather(*(resolve(v) for v in batch), return_exceptions=True)
                # All in-flight requests finish before changing batch state or clearing archives.
                for result in results:
                    if isinstance(result, BaseException):
                        raise result
                for vessel, hits in zip(batch, results, strict=True):
                    imo = vessel["imo"]
                    ids = sorted({h["id"] for h in hits if h.get("imo") == imo and h.get("id")})
                    await pool.execute(
                        """INSERT INTO gfw_identities(imo,raw) VALUES($1,$2::jsonb)
                        ON CONFLICT(imo) DO UPDATE SET raw=EXCLUDED.raw,fetched_at=NOW()""",
                        imo,
                        json.dumps(hits),
                    )
                    if ids:
                        resolved.append((vessel, ids))
                    else:
                        state["vessels"][str(imo)] = {
                            "status": "unresolved",
                            "reason": "No exact IMO identity in GFW search",
                        }
                all_ids = sorted({i for _, ids in resolved for i in ids})
                rows = (
                    await client.events(
                        ["LOITERING", "ENCOUNTER", "GAP", "PORT_VISIT"],
                        start,
                        end,
                        vessel_ids=all_ids,
                        max_pages=100,
                    )
                    if all_ids
                    else []
                )
                batch_scope = "backfill:batch:" + ",".join(str(v["imo"]) for v in batch)
                async with pool.acquire() as conn, conn.transaction():
                    for response in client.responses:
                        await conn.execute(
                            "INSERT INTO gfw_responses(scope,raw) VALUES($1,$2::jsonb)",
                            batch_scope,
                            json.dumps(response),
                        )
                    for vessel, ids in resolved:
                        imo = vessel["imo"]
                        subset = [
                            r
                            for r in rows
                            if (r.get("vessel") or {}).get("id") in ids
                            or ((r.get("encounter") or {}).get("vessel") or {}).get("id") in ids
                        ]
                        await store_events(
                            conn,
                            subset,
                            f"backfill:imo:{imo}",
                            {i: [vessel] for i in ids},
                            backfill=True,
                        )
                        await conn.execute(
                            """INSERT INTO poll_state(scope,last_success,covered_until,next_attempt,record_count)
                            VALUES($1,NOW(),$2,NOW()+INTERVAL '6 hours',$3)
                            ON CONFLICT(scope) DO UPDATE SET last_success=NOW(),covered_until=$2,
                            next_attempt=NOW()+INTERVAL '6 hours',record_count=$3,last_error=NULL""",
                            f"events:imo:{imo}",
                            end - timedelta(days=1),
                            len(subset),
                        )
                # Commit first, then publish checkpoints. A crash safely replays the idempotent SQL.
                for vessel, ids in resolved:
                    imo = vessel["imo"]
                    subset = [
                        r
                        for r in rows
                        if (r.get("vessel") or {}).get("id") in ids
                        or ((r.get("encounter") or {}).get("vessel") or {}).get("id") in ids
                    ]
                    save(OUT / "events" / f"{imo}.json", subset)
                    state["vessels"][str(imo)] = {
                        "status": "complete",
                        "events": len(subset),
                        "gfw_ids": ids,
                        "completed_at": datetime.now(UTC).isoformat(),
                    }
                log.info(
                    "Fleet backfill: %s/%s vessel checkpoints", len(state["vessels"]), len(cohort)
                )
            except BudgetPause as exc:
                state["pause"] = str(exc)
                save(state_path, state)
                return False
            except Exception as exc:
                for vessel in batch:
                    key = str(vessel["imo"])
                    previous = state["vessels"].get(key, {})
                    if previous.get("status") not in ("complete", "unresolved"):
                        state["vessels"][key] = {
                            "status": "failed",
                            "reason": type(exc).__name__,
                            "attempts": previous.get("attempts", 0) + 1,
                        }
                log.warning("Fleet backfill batch failed (%s)", type(exc).__name__)
            state["updated_at"] = datetime.now(UTC).isoformat()
            save(state_path, state)
    unresolved = [
        {"imo": int(imo), **record}
        for imo, record in state["vessels"].items()
        if record["status"] != "complete"
    ]
    save(OUT / "unresolved.json", unresolved)
    if any(r["status"] == "failed" and r.get("attempts", 0) < 3 for r in unresolved):
        return False
    from .fleet_analysis import build_outputs

    await asyncio.to_thread(build_outputs, OUT, job, cohort, state)
    job["status"] = "complete"
    job["completed_at"] = datetime.now(UTC).isoformat()
    save(job_path, job)
    return True
