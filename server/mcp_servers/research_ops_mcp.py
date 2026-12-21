"""research-ops-mcp: Read-only research & simulation telemetry plus approval-gated ops."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from app.config import Settings
from app.db.repository import Repository

TOOL_DEFS = [
    {
        "name": "ops_latest_snapshots",
        "description": "Fetch the latest read-only host and simulation status snapshots.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 10}},
        },
    },
    {
        "name": "ops_request_tier2_action",
        "description": "Queue a Tier-2 high-impact operational action for explicit human approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lane_id": {"type": "string"},
                "summary": {"type": "string"},
                "command": {"type": "string"},
            },
            "required": ["lane_id", "summary", "command"],
        },
    },
]


async def dispatch_tool(name: str, args: dict[str, Any], repo: Repository) -> dict[str, Any]:
    if name == "ops_latest_snapshots":
        return {"snapshots": await repo.list_ops_snapshots(limit=int(args.get("limit", 10)))}
    if name == "ops_request_tier2_action":
        approval = await repo.create_ops_approval(
            lane_id=args["lane_id"],
            kind="ops.tier2_action",
            summary=args["summary"],
            command_or_payload=args["command"],
            risk_tier=2,
        )
        return {"approval_id": approval["approval_id"], "status": approval["status"]}
    raise ValueError(f"Unknown ops tool: {name}")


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
                    "serverInfo": {"name": "atlas-research-ops-mcp", "version": "0.1.0"},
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
