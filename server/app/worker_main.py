"""Standalone 24/7 background worker for Linux systemd (heartbeat probes + pending media parsing)."""

from __future__ import annotations

import asyncio
import logging

from app.config import Settings
from app.db.projects import summarize_projects
from app.db.repository import Repository
from app.media.parser import MediaParser
from app.ops.probes import run_readonly_probe

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("atlas.worker")


async def run_worker_loop(settings: Settings | None = None) -> None:
    cfg = settings or Settings()
    cfg.ensure_dirs()
    repo = Repository(cfg.db_path)
    await repo.open()
    parser = MediaParser(repo, cfg)
    last_probe = 0.0
    try:
        while True:
            # 1. Process any pending media parsing jobs
            assets = await repo.list_media_assets(limit=50)
            for asset in assets:
                if asset["parse_status"] == "pending":
                    logger.info("Parsing media asset %s (%s)", asset["asset_id"], asset["filename"])
                    updated = await parser.parse_asset(asset["asset_id"])
                    await repo.append_event("media.parsed", updated)

            # 2. Periodic read-only server telemetry probe (zero LLM tokens when healthy)
            now = asyncio.get_running_loop().time()
            if now - last_probe >= cfg.heartbeat_interval_sec:
                snap = await run_readonly_probe(repo, cfg)
                await repo.append_event("ops.snapshot", snap)
                changed = await summarize_projects(repo)
                if changed:
                    logger.info("Updated heartbeat digests for %d projects", changed)
                logger.info("Ops heartbeat: %s (%s)", snap["status"], snap["summary"])
                last_probe = now

            await asyncio.sleep(3.0)
    finally:
        await repo.close()


if __name__ == "__main__":
    asyncio.run(run_worker_loop())
