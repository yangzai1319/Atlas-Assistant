"""Context window budget enforcement, tool output spill-to-disk, and pre-compaction flush."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db.repository import Repository
from app.memory.distiller import build_compaction_checkpoint
from app.memory.retriever import MemoryRetriever
from app.memory.vault_sync import estimate_tokens


def truncate_tool_output(
    raw_output: str,
    *,
    artifacts_dir: Path,
    max_chars: int = 2500,
    label: str = "tool",
) -> dict[str, Any]:
    """Keep tool output compact inline; spill full payload to artifact file when oversized."""
    if len(raw_output) <= max_chars:
        return {"text": raw_output, "truncated": False, "artifact_path": None}

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    spill_path = artifacts_dir / f"{label}_{uuid.uuid4().hex[:10]}.txt"
    spill_path.write_text(raw_output, encoding="utf-8")

    head_len = int(max_chars * 0.65)
    tail_len = max(120, max_chars - head_len - 160)
    compact = (
        f"{raw_output[:head_len]}\n\n"
        f"... [truncated {len(raw_output) - head_len - tail_len} chars; full output saved at {spill_path}] ...\n\n"
        f"{raw_output[-tail_len:]}"
    )
    return {"text": compact, "truncated": True, "artifact_path": str(spill_path)}


class ContextGuard:
    """Monitors per-lane token growth and triggers memory flush + thread rotation at soft cap."""

    def __init__(self, repo: Repository, retriever: MemoryRetriever, settings: Settings) -> None:
        self.repo = repo
        self.retriever = retriever
        self.settings = settings

    async def record_usage_and_check(
        self,
        lane_id: str,
        added_text: str,
    ) -> dict[str, Any]:
        lane = await self.repo.get_lane(lane_id)
        if not lane:
            raise KeyError(f"Lane not found: {lane_id}")

        delta_tokens = estimate_tokens(added_text)
        new_total = int(lane["est_context_tokens"]) + delta_tokens
        compacted = False
        flushed_fact_id: str | None = None

        if new_total >= self.settings.context_soft_limit:
            result = await build_compaction_checkpoint(self.repo, self.retriever, lane_id)
            checkpoint = result["checkpoint_summary"]
            flushed_fact_id = result["flushed_fact_id"]
            reset_tokens = estimate_tokens(checkpoint) + self.settings.l0_max_tokens
            await self.repo.update_lane_runtime(
                lane_id,
                codex_thread_id="",  # Force fresh slim Codex thread on next turn
                est_context_tokens=reset_tokens,
                compaction_count=int(lane["compaction_count"]) + 1,
                checkpoint_summary=checkpoint,
            )
            new_total = reset_tokens
            compacted = True
        else:
            await self.repo.update_lane_runtime(lane_id, est_context_tokens=new_total)

        return {
            "lane_id": lane_id,
            "est_context_tokens": new_total,
            "soft_limit": self.settings.context_soft_limit,
            "utilization_pct": round(min(100.0, (new_total / max(1, self.settings.context_soft_limit)) * 100), 1),
            "compacted": compacted,
            "flushed_fact_id": flushed_fact_id,
        }
