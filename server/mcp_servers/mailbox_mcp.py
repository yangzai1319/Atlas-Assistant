"""mailbox-mcp: Read-only external inbox & draft creation ONLY.

SECURITY INVARIANT:
This MCP server MUST NEVER expose any tool that sends external messages directly.
All outbound sends require explicit human approval in the Gateway OutboxDispatcher.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import sys
from typing import Any

from app.config import Settings
from app.db.repository import Repository

TOOL_DEFS = [
    {
        "name": "mailbox_read_message",
        "description": "Read an ingested external message and its parsed attachment metadata (read-only).",
        "inputSchema": {
            "type": "object",
            "properties": {"ext_msg_id": {"type": "string"}},
            "required": ["ext_msg_id"],
        },
    },
    {
        "name": "mailbox_create_draft",
        "description": "Create a PENDING_REVIEW reply draft for human approval. Never sends directly.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ext_msg_id": {"type": "string"},
                "lane_id": {"type": "string"},
                "subject": {"type": "string"},
                "body_text": {"type": "string"},
                "cited_memory_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["ext_msg_id", "lane_id", "subject", "body_text"],
        },
    },
    {
        "name": "mailbox_revise_draft",
        "description": "Write a new revision of an existing draft for re-review by the human owner.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "draft_id": {"type": "string"},
                "body_text": {"type": "string"},
                "user_feedback": {"type": "string"},
                "proposed_pref_update": {"type": "string"},
            },
            "required": ["draft_id", "body_text", "user_feedback"],
        },
    },
]


async def dispatch_tool(name: str, args: dict[str, Any], repo: Repository) -> dict[str, Any]:
    if name == "mailbox_read_message":
        msg = await repo.get_external_message(args["ext_msg_id"])
        return {"external_message": msg}
    if name == "mailbox_create_draft":
        msg = await repo.get_external_message(args["ext_msg_id"])
        if not msg:
            raise ValueError(f"External message not found: {args['ext_msg_id']}")
        draft = await repo.create_draft_task(
            ext_msg_id=msg["ext_msg_id"],
            lane_id=args["lane_id"],
            channel=msg["channel"],
            recipients=[msg["sender_address"]],
            subject=args["subject"],
            body_text=args["body_text"],
            cited_memory_ids=args.get("cited_memory_ids") or [],
            state="PENDING_REVIEW",
        )
        return {"draft_id": draft["draft_id"], "state": draft["state"], "version": draft["current_version"]}
    if name == "mailbox_revise_draft":
        current = await repo.get_draft_task(args["draft_id"])
        if not current:
            raise ValueError(f"Draft not found: {args['draft_id']}")
        diff = "\n".join(
            difflib.unified_diff(
                current["body_text"].splitlines(),
                args["body_text"].splitlines(),
                fromfile=f"v{current['current_version']}",
                tofile=f"v{current['current_version'] + 1}",
                lineterm="",
            )
        )
        updated = await repo.record_draft_revision(
            args["draft_id"],
            new_body=args["body_text"],
            user_feedback=args["user_feedback"],
            diff_unified=diff,
            proposed_pref_update=args.get("proposed_pref_update", ""),
        )
        return {"draft_id": updated["draft_id"], "state": updated["state"], "version": updated["current_version"]}
    raise ValueError(f"Unknown or forbidden mailbox tool: {name}")


async def _serve_stdio() -> None:
    settings = Settings()
    settings.ensure_dirs()
    repo = Repository(settings.db_path)
    await repo.open()
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            req = json.loads(line)
            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params") or {}
            if method == "initialize":
                resp = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "atlas-mailbox-draft-only-mcp", "version": "0.1.0"},
                }
            elif method == "tools/list":
                resp = {"tools": TOOL_DEFS}
            elif method == "tools/call":
                result = await dispatch_tool(params["name"], params.get("arguments") or {}, repo)
                resp = {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}
            else:
                continue
            if req_id is not None:
                sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": resp}, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        await repo.close()


if __name__ == "__main__":
    asyncio.run(_serve_stdio())
