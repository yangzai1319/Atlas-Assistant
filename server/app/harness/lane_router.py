"""Lane router bridging user messages, tiered memory, Codex harness, approvals, and WS events."""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from app.config import Settings
from app.db.repository import Repository
from app.harness.codex_client import HarnessBackend
from app.harness.context_guard import ContextGuard
from app.memory.retriever import MemoryRetriever
from app.memory.vault_sync import VaultManager, estimate_tokens

EventPublisher = Callable[[str, dict[str, Any], str | None], Awaitable[dict[str, Any]]]


class ApprovalBroker:
    """Tracks live pending approvals so Tauri clients can unblock Codex turns asynchronously."""

    def __init__(self, repo: Repository, publish: EventPublisher) -> None:
        self.repo = repo
        self.publish = publish
        self._waiters: dict[str, asyncio.Future[bool]] = {}

    async def request_approval(
        self,
        *,
        lane_id: str,
        turn_id: str | None,
        kind: str,
        summary: str,
        command_or_payload: str,
        risk_tier: int = 2,
        timeout_sec: float = 300.0,
    ) -> bool:
        record = await self.repo.create_ops_approval(
            lane_id=lane_id,
            turn_id=turn_id,
            kind=kind,
            summary=summary,
            command_or_payload=command_or_payload,
            risk_tier=risk_tier,
        )
        aid = record["approval_id"]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        self._waiters[aid] = fut

        await self.publish("approval.requested", record, lane_id)
        try:
            return await asyncio.wait_for(fut, timeout=timeout_sec)
        except TimeoutError:
            await self.repo.resolve_ops_approval(aid, "expired", "Timed out waiting for human decision")
            await self.publish("approval.resolved", {"approval_id": aid, "status": "expired"}, lane_id)
            return False
        finally:
            self._waiters.pop(aid, None)

    async def decide(
        self,
        approval_id: str,
        *,
        approved: bool,
        actor: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        status = "approved" if approved else "denied"
        updated = await self.repo.resolve_ops_approval(approval_id, status, note)
        if not updated:
            raise KeyError(f"Approval not found: {approval_id}")
        await self.repo.log_audit(
            f"approval.{status}",
            actor,
            approval_id,
            {"note": note or "", "lane_id": updated["lane_id"]},
        )
        fut = self._waiters.get(approval_id)
        if fut and not fut.done():
            fut.set_result(approved)
        await self.publish("approval.resolved", updated, updated["lane_id"])
        return updated


class LaneRouter:
    """Executes turns inside isolated lanes with L0/L1 memory injection and context compaction."""

    def __init__(
        self,
        *,
        settings: Settings,
        repo: Repository,
        vault: VaultManager,
        retriever: MemoryRetriever,
        context_guard: ContextGuard,
        harness: HarnessBackend,
        approvals: ApprovalBroker,
        publish: EventPublisher,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.vault = vault
        self.retriever = retriever
        self.context_guard = context_guard
        self.harness = harness
        self.approvals = approvals
        self.publish = publish

    async def send_user_message(
        self,
        *,
        lane_id: str,
        content_md: str,
        media_ids: list[str] | None = None,
        actor: str = "owner",
    ) -> dict[str, Any]:
        lane = await self.repo.get_lane(lane_id)
        if not lane:
            raise KeyError(f"Lane not found: {lane_id}")

        media_ids = media_ids or []
        attachments: list[dict[str, Any]] = []
        for aid in media_ids:
            asset = await self.repo.get_media_asset(aid)
            if asset:
                attachments.append(asset)

        user_msg = await self.repo.add_message(
            lane_id,
            "user",
            content_md,
            media_ids=media_ids,
            token_estimate=estimate_tokens(content_md),
        )
        await self.publish("message.created", user_msg, lane_id)

        # Build bounded L0 + Checkpoint + targeted L1 recall context
        l0_block = self.vault.build_l0_prompt_block()
        recall = await self.retriever.recall(
            content_md,
            scope="research" if lane["lane_type"] == "ops" else None,
            max_tokens=min(1500, self.settings.recall_max_tokens),
        )
        memory_lines = [
            f"- [{item['fact_id']}] {item['title']}: {item['content']}" for item in recall["items"]
        ]
        system_instructions = (
            f"{l0_block}\n\n"
            f"## [Lane Policy]\n"
            f"- Lane: {lane_id} (type={lane['lane_type']})\n"
            f"- Never send external messages directly; drafts require explicit human approval.\n"
        )
        if lane["checkpoint_summary"]:
            system_instructions += f"\n## [Previous Checkpoint]\n{lane['checkpoint_summary']}\n"

        prompt_parts: list[str] = []
        project_id = lane["metadata"].get("project_id") if lane["lane_type"] == "chat" else None
        if isinstance(project_id, str) and project_id:
            async with self.repo.conn.execute(
                "SELECT name, goal FROM projects WHERE project_id=?", (project_id,)
            ) as cursor:
                project = await cursor.fetchone()
            if project:
                prompt_parts.append(
                    f"[课题背景，仅作参考]\n{project['name']}\n{project['goal'][:600]}"
                )
        if memory_lines:
            prompt_parts.append("[Recalled Long-Term Memory]\n" + "\n".join(memory_lines))
        if attachments:
            att_desc = [
                f"- {a['filename']} ({a['media_kind']}, status={a['parse_status']}): {a['l1_summary'] or 'attached'}"
                for a in attachments
            ]
            prompt_parts.append("[Attached Media Context]\n" + "\n".join(att_desc))
        prompt_parts.append(f"[User Message]\n{content_md}")
        composed_prompt = "\n\n".join(prompt_parts)

        thread_id = await self.harness.ensure_thread(
            existing_thread_id=lane["codex_thread_id"] or None,
            system_instructions=system_instructions,
            cwd=str(self.settings.codex_workdir),
            sandbox_mode=self.settings.codex_sandbox_mode,
        )
        if thread_id != lane["codex_thread_id"]:
            await self.repo.update_lane_runtime(lane_id, codex_thread_id=thread_id)

        async def _on_delta(ev: dict[str, Any]) -> None:
            await self.publish("turn.delta", {"lane_id": lane_id, **ev}, lane_id)

        async def _on_approval(req: dict[str, Any]) -> bool:
            return await self.approvals.request_approval(
                lane_id=lane_id,
                turn_id=req.get("turn_id"),
                kind=req.get("kind", "command"),
                summary=req.get("summary", "High-risk execution approval"),
                command_or_payload=req.get("command_or_payload", ""),
            )

        result = await self.harness.run_turn(
            thread_id=thread_id,
            prompt=composed_prompt,
            attachments=attachments,
            on_delta=_on_delta,
            on_approval_request=_on_approval,
        )

        assistant_msg = await self.repo.add_message(
            lane_id,
            "assistant",
            result.text,
            structured={
                "turn_id": result.turn_id,
                "cited_memory_ids": [item["fact_id"] for item in recall["items"]],
                "tool_events": result.tool_events,
                **result.structured,
            },
            token_estimate=estimate_tokens(result.text),
        )
        budget_status = await self.context_guard.record_usage_and_check(
            lane_id,
            composed_prompt + "\n" + result.text,
        )
        await self.publish("message.created", assistant_msg, lane_id)
        await self.publish(
            "turn.completed",
            {
                "lane_id": lane_id,
                "turn_id": result.turn_id,
                "message_id": assistant_msg["message_id"],
                "context_budget": budget_status,
            },
            lane_id,
        )
        await self.repo.log_audit("lane.turn", actor, lane_id, {"turn_id": result.turn_id})
        return {
            "user_message": user_msg,
            "assistant_message": assistant_msg,
            "context_budget": budget_status,
            "recalled_memories": recall["items"],
        }
