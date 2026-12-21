"""memory-mcp: Tiered long-term memory retrieval & temporal fact proposal for Codex."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from app.config import Settings
from app.db.repository import Repository
from app.memory.retriever import MemoryRetriever
from app.memory.vault_sync import VaultManager

TOOL_DEFS = [
    {
        "name": "memory_recall",
        "description": "Search tiered L1 long-term memories with hybrid BM25 + vector + temporal ranking within a strict token budget.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "scope": {"type": "string"},
                "contact_id": {"type": "string"},
                "max_tokens": {"type": "integer", "default": 2000},
            },
            "required": ["query"],
        },
    },
    {
        "name": "memory_read_l0",
        "description": "Read core L0 identity, preferences, and active research state.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "memory_propose_fact",
        "description": "Record a durable L1 fact or preference (optionally superseding an outdated fact_id).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "scope": {"type": "string", "default": "global"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "supersede_fact_id": {"type": "string"},
            },
            "required": ["title", "content"],
        },
    },
    {
        "name": "memory_get_contact",
        "description": "Look up a contact profile and personalized communication style rules.",
        "inputSchema": {
            "type": "object",
            "properties": {"address": {"type": "string"}, "contact_id": {"type": "string"}},
        },
    },
]


async def dispatch_tool(name: str, args: dict[str, Any], repo: Repository, settings: Settings) -> dict[str, Any]:
    retriever = MemoryRetriever(repo, settings)
    vault = VaultManager(settings)
    if name == "memory_recall":
        return await retriever.recall(
            args["query"],
            scope=args.get("scope"),
            contact_id=args.get("contact_id"),
            max_tokens=args.get("max_tokens", settings.recall_max_tokens),
        )
    if name == "memory_read_l0":
        return {"l0_docs": vault.list_core_docs()}
    if name == "memory_propose_fact":
        fact = await retriever.remember(
            title=args["title"],
            content=args["content"],
            scope=args.get("scope", "global"),
            tags=args.get("tags") or [],
            source_ref="mcp:codex",
            supersede_fact_id=args.get("supersede_fact_id"),
        )
        return {"stored_fact_id": fact["fact_id"], "title": fact["title"]}
    if name == "memory_get_contact":
        if args.get("contact_id"):
            contact = await repo.get_contact(args["contact_id"])
        elif args.get("address"):
            contact = await repo.find_contact_by_address(args["address"])
        else:
            contact = None
        return {"contact": contact}
    raise ValueError(f"Unknown tool: {name}")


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
                    "serverInfo": {"name": "atlas-memory-mcp", "version": "0.1.0"},
                }
            elif method == "tools/list":
                resp = {"tools": TOOL_DEFS}
            elif method == "tools/call":
                result = await dispatch_tool(params["name"], params.get("arguments") or {}, repo, settings)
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
