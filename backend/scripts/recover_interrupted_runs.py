"""Offline recovery: stop ALL API workers before using --apply --workers-stopped."""

from __future__ import annotations

import argparse
import asyncio
import json

from backend.app.adapters.sql.database import create_engine, create_session_factory
from backend.app.adapters.sql.repository import SqlPlatformRepository
from backend.app.application.run_recovery import fail_interrupted_run
from backend.app.core.config import Settings
from backend.app.repositories.ports import PlatformRepository


async def recover(repository: PlatformRepository, *, apply: bool, limit: int) -> list[str]:
    """One bounded transaction; default caller uses dry run, never invokes an LLM."""
    async with repository.transaction() as tx:
        runs = await tx.list_active_runs(limit=limit)
        result = []
        for run in runs:
            if not apply or await fail_interrupted_run(tx, run.id, request_id="offline-recovery"):
                result.append(str(run.id))
        return result


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--workers-stopped", action="store_true")
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    if args.apply and not args.workers_stopped:
        parser.error("--apply requires --workers-stopped; stop ALL workers first")
    if not 1 <= args.limit <= 1000:
        parser.error("--limit must be between 1 and 1000")
    engine = create_engine(Settings())
    repository = SqlPlatformRepository(create_session_factory(engine), engine)
    try:
        runs = await recover(repository, apply=args.apply, limit=args.limit)
        print(json.dumps({"mode": "apply" if args.apply else "dry-run", "run_ids": runs}))
    finally:
        await repository.close()


if __name__ == "__main__":
    asyncio.run(main())
