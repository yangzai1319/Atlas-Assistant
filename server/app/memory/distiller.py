"""Memory distiller for pre-compaction flush and HITL draft preference extraction."""

from __future__ import annotations

import re
from typing import Any

from app.db.repository import Repository
from app.memory.retriever import MemoryRetriever

PREFERENCE_HINTS = (
    "以后",
    "不要",
    "别用",
    "语气",
    "更直接",
    "简短",
    "客气",
    "正式",
    "落款",
    "称呼",
    "prefer",
    "avoid",
    "tone",
    "concise",
)


def extract_preference_candidate(user_feedback: str) -> str:
    """Detect whether natural-language revision feedback implies a reusable style preference."""
    text = user_feedback.strip()
    if not text:
        return ""
    # Keep style requests separate from one-time delivery commitments.
    clauses = (part.strip() for part in re.split(r"[，。；,;\n]+", text))
    return "，".join(
        part for part in clauses
        if any(hint in part.lower() for hint in PREFERENCE_HINTS)
        and not part.removeprefix("请").lstrip().startswith(("补充", "加上", "加一句", "补一句"))
    )



async def build_compaction_checkpoint(
    repo: Repository,
    retriever: MemoryRetriever,
    lane_id: str,
) -> dict[str, Any]:
    """Flush durable bullet summary before rotating an overgrown Codex thread."""
    messages = await repo.list_messages(lane_id, limit=40)
    if not messages:
        return {"checkpoint_summary": "", "flushed_fact_id": None}

    recent_lines: list[str] = []
    for msg in messages[-12:]:
        snippet = msg["content_md"].replace("\n", " ").strip()
        if len(snippet) > 180:
            snippet = snippet[:177] + "..."
        speaker = {"assistant": "Atlas", "user": "我"}.get(msg["role"], "提示")
        recent_lines.append(f"- {speaker}  {snippet}")

    checkpoint = "历史对话压缩摘要：\n" + "\n".join(recent_lines)
    lane = await repo.get_lane(lane_id)
    title = f"对话摘录「{lane['title']}」" if lane else "对话摘录"
    scope = "research" if (lane and lane["lane_type"] == "ops") else "global"

    flushed = await retriever.remember(
        title=title,
        content="\n".join(recent_lines[-6:]),
        scope=scope,
        tier="L1",
        tags=["compaction", lane["lane_type"] if lane else "chat"],
        source_ref=lane_id,
        confidence=0.85,
    )
    return {"checkpoint_summary": checkpoint, "flushed_fact_id": flushed["fact_id"]}
