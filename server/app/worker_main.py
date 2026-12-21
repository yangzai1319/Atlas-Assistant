"""Standalone 24/7 background worker for Linux systemd (heartbeat probes + pending media parsing)."""

from __future__ import annotations

import asyncio
import logging

from app.config import Settings
from app.comparisons import process_comparisons
from app.harness.codex_client import build_harness
from app.db.autonomy import scan
from app.db.projects import summarize_projects
from app.db.repository import Repository
from app.media.parser import MediaParser
from app.ops.probes import run_readonly_probe

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("atlas.worker")


async def comparison_loop(cfg, harness):
    while True:
        try:
            await process_comparisons(cfg, harness)
        except Exception:
            logger.exception("Comparison job interrupted")
        await asyncio.sleep(15)


async def run_worker_loop(settings: Settings | None = None) -> None:
    cfg = settings or Settings()
    cfg.ensure_dirs()
    repo = Repository(cfg.db_path)
    await repo.open()
    harness = build_harness(cfg)
    parser = MediaParser(repo, cfg, harness=harness)
    comparisons = asyncio.create_task(comparison_loop(cfg, harness)) if cfg.harness_mode == "codex" else None
    last_probe = float("-inf")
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
                try:
                    snap = await run_readonly_probe(repo, cfg)
                    await repo.append_event("ops.snapshot", snap)
                    await summarize_projects(repo)
                except Exception:
                    await repo.conn.rollback()
                    logger.exception("Probe or project digest failed")
                try:
                    await scan(cfg)
                except Exception:
                    logger.exception("Autonomy scan failed, retrying next heartbeat")
                last_probe = now

            await asyncio.sleep(3.0)
    finally:
        if comparisons:
            comparisons.cancel()
            await asyncio.gather(comparisons, return_exceptions=True)
        await repo.close()


if __name__ == "__main__":
    asyncio.run(run_worker_loop())
