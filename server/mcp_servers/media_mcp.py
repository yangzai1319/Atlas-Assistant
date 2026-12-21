"""media-mcp: Bounded inspection of parsed images, video timelines, and academic documents."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db.repository import Repository

TOOL_DEFS = [
    {
        "name": "media_inspect_asset",
        "description": "Inspect media asset metadata and compact L1 summary without loading raw binary.",
        "inputSchema": {
            "type": "object",
            "properties": {"asset_id": {"type": "string"}},
            "required": ["asset_id"],
        },
    },
    {
        "name": "media_read_parsed_range",
        "description": "Read a bounded line range of an asset's parsed Markdown / video transcript.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "asset_id": {"type": "string"},
                "start_line": {"type": "integer", "default": 1},
                "end_line": {"type": "integer", "default": 120},
            },
            "required": ["asset_id"],
        },
    },
]


async def dispatch_tool(name: str, args: dict[str, Any], repo: Repository) -> dict[str, Any]:
    asset = await repo.get_media_asset(args["asset_id"])
    if not asset:
        return {"error": f"Media asset not found: {args['asset_id']}"}
    if name == "media_inspect_asset":
        return {
            "asset_id": asset["asset_id"],
            "filename": asset["filename"],
            "media_kind": asset["media_kind"],
            "parse_status": asset["parse_status"],
            "l1_summary": asset["l1_summary"],
            "metadata": asset["metadata"],
        }
    if name == "media_read_parsed_range":
        md_path = asset.get("l2_markdown_path")
        if not md_path or not Path(md_path).exists():
            return {"asset_id": asset["asset_id"], "lines": [], "note": "No L2 parsed artifact yet"}
        all_lines = Path(md_path).read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(args.get("start_line", 1)))
        end = min(len(all_lines), max(start, int(args.get("end_line", start + 119))))
        return {
            "asset_id": asset["asset_id"],
            "total_lines": len(all_lines),
            "range": [start, end],
            "text": "\n".join(all_lines[start - 1 : end]),
        }
    raise ValueError(f"Unknown media tool: {name}")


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
                    "serverInfo": {"name": "atlas-media-mcp", "version": "0.1.0"},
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
