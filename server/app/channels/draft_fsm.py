"""Deterministic Human-in-the-Loop (HITL) Draft -> Review -> Revise -> Send state machine."""

from __future__ import annotations

import asyncio
import difflib
import re
import uuid
from typing import Any, Awaitable, Callable

from app.auth import sign_approval_token, verify_approval_token
from app.channels.base import ChannelRegistry, SendPayload
from app.config import Settings
from app.db.repository import Repository, utc_now
from app.memory.distiller import extract_preference_candidate
from app.memory.retriever import MemoryRetriever
from app.memory.vault_sync import VaultManager

EventPublisher = Callable[[str, dict[str, Any], str | None], Awaitable[dict[str, Any]]]


class OutboxDispatcher:
    """ONLY component permitted to dispatch external messages, strictly gated by human approval proof."""

    def __init__(self, settings: Settings, repo: Repository, channels: ChannelRegistry) -> None:
        self.settings = settings
        self.repo = repo
        self.channels = channels

    async def dispatch_approved_draft(
        self,
        *,
        draft: dict[str, Any],
        actor: str,
        approval_token: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        if not verify_approval_token(
            self.settings,
            approval_token,
            draft["draft_id"],
            int(draft["current_version"]),
            actor,
        ):
            raise PermissionError("Invalid human approval proof; outbound dispatch blocked")

        ext_msg = draft.get("external_message") or {}
        adapter = self.channels.get(draft["channel"])
        payload = SendPayload(
            draft_id=draft["draft_id"],
            channel=draft["channel"],
            recipients=draft["recipients"],
            subject=draft["subject"],
            body_text=draft["body_text"],
            attachments=draft["attachments"],
            external_thread_id=ext_msg.get("external_thread_id", draft["draft_id"]),
            idempotency_key=idempotency_key,
        )
        if self.settings.send_undo_window_sec > 0:
            await asyncio.sleep(self.settings.send_undo_window_sec)
        receipt = await adapter.send(payload)
        await self.repo.log_audit(
            "outbox.sent",
            actor,
            draft["draft_id"],
            {"channel": draft["channel"], "idempotency_key": idempotency_key, "receipt": receipt},
        )
        return receipt


def _compose_draft_body(
    *,
    sender_name: str,
    subject: str,
    incoming_body: str,
    contact: dict[str, Any] | None,
    recalled_items: list[dict[str, Any]],
) -> str:
    salutation = f"{sender_name} 您好，" if sender_name else "您好，"
    if contact and contact.get("relationship") == "advisor":
        salutation = f"{contact['display_name']} 老师您好，"
    elif contact and contact.get("language_pref", "").startswith("en"):
        salutation = f"Hi {contact['display_name']},"

    mem_hint = ""
    if recalled_items:
        top = recalled_items[0]
        mem_hint = f"结合我这边记录的最新进展（{top['title']}：{top['content'][:90]}），"

    style_note = ""
    if contact and contact.get("style_rules_md"):
        style_note = f"\n（已参考联系人偏好：{contact['style_rules_md'].splitlines()[0][:60]}）"

    snippet = re.sub(r"\s+", " ", incoming_body.strip())[:80]
    return (
        f"{salutation}\n\n"
        f"收到您关于「{subject or '相关事项'}」的消息（{snippet}）。"
        f"{mem_hint}我已核对当前状态并整理好要点，稍后将把完整数据与附图同步给您。\n\n"
        f"如有其他补充要求，请随时告知。\n"
        f"祝好！{style_note}"
    )


def _apply_natural_language_revision(
    *,
    previous_body: str,
    user_feedback: str,
    recalled_items: list[dict[str, Any]],
) -> str:
    lines = [ln for ln in previous_body.splitlines() if not ln.strip().startswith("（已参考联系人偏好：")]
    body = "\n".join(lines).strip()
    fb = user_feedback.strip()

    if any(k in fb for k in ("简短", "直接", "别太客气", "精简", "concise", "direct")):
        body = body.replace("如有其他补充要求，请随时告知。\n", "").replace("祝好！", "谢谢。")
    if any(k in fb for k in ("正式", "礼貌", "敬语", "formal")):
        body = body.replace("谢谢。", "此致\n敬礼！")
    if any(k in fb for k in ("英文", "english", "英语")):
        body = (
            "Hi,\n\n"
            "Thank you for your message. I have reviewed the latest status and will share the updated results shortly.\n\n"
            "Best regards,"
        )

    extra_note = f"\n\n补充说明：{fb}"
    if recalled_items and ("记忆" in fb or "进度" in fb or "数据" in fb):
        top = recalled_items[0]
        extra_note += f"（参考记录：{top['title']} — {top['content'][:80]}）"
    return body + extra_note


class DraftOrchestrator:
    """Coordinates isolated draft lanes, revision diffs, preference learning, and gated sending."""

    def __init__(
        self,
        *,
        settings: Settings,
        repo: Repository,
        vault: VaultManager,
        retriever: MemoryRetriever,
        outbox: OutboxDispatcher,
        publish: EventPublisher,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.vault = vault
        self.retriever = retriever
        self.outbox = outbox
        self.publish = publish

    async def ingest_and_create_draft(
        self,
        *,
        channel: str,
        sender_address: str,
        sender_name: str,
        subject: str,
        body_text: str,
        external_thread_id: str | None = None,
        media_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        contact = await self.repo.find_contact_by_address(sender_address)
        ext_msg = await self.repo.create_external_message(
            channel=channel,
            external_thread_id=external_thread_id or f"th_{uuid.uuid4().hex[:10]}",
            sender_address=sender_address,
            sender_name=sender_name or (contact["display_name"] if contact else sender_address),
            subject=subject,
            body_text=body_text,
            contact_id=contact["contact_id"] if contact else None,
            media_ids=media_ids,
        )

        # Dedicated isolated draft lane prevents external threads from polluting personal chat context
        lane = await self.repo.create_lane(
            lane_type="draft",
            title=f"草稿审核：{subject or sender_address}",
            metadata={"ext_msg_id": ext_msg["ext_msg_id"], "channel": channel},
        )
        recall = await self.retriever.recall(
            f"{subject} {body_text}",
            contact_id=contact["contact_id"] if contact else None,
            max_tokens=min(1500, self.settings.recall_max_tokens),
        )
        draft_body = _compose_draft_body(
            sender_name=ext_msg["sender_name"],
            subject=subject,
            incoming_body=body_text,
            contact=contact,
            recalled_items=recall["items"],
        )
        cited_ids = [item["fact_id"] for item in recall["items"]]
        draft = await self.repo.create_draft_task(
            ext_msg_id=ext_msg["ext_msg_id"],
            lane_id=lane["lane_id"],
            channel=channel,
            recipients=[sender_address],
            subject=f"Re: {subject}" if subject and not subject.lower().startswith("re:") else (subject or "回复"),
            body_text=draft_body,
            cited_memory_ids=cited_ids,
            state="PENDING_REVIEW",
        )
        await self.publish("draft.updated", draft, lane["lane_id"])
        return draft

    async def revise_draft(self, draft_id: str, *, user_feedback: str, actor: str = "owner") -> dict[str, Any]:
        current = await self.repo.get_draft_task(draft_id)
        if not current:
            raise KeyError(f"Draft not found: {draft_id}")
        if current["state"] not in {"PENDING_REVIEW", "SNOOZED", "SEND_FAILED"}:
            raise ValueError(f"Draft in state {current['state']} cannot be revised")

        await self.repo.update_draft_state(draft_id, state="REVISING")
        ext_msg = current.get("external_message") or {}
        recall = await self.retriever.recall(
            f"{current['subject']} {user_feedback}",
            contact_id=ext_msg.get("contact_id"),
            max_tokens=1000,
        )
        revised_body = _apply_natural_language_revision(
            previous_body=current["body_text"],
            user_feedback=user_feedback,
            recalled_items=recall["items"],
        )
        diff = "\n".join(
            difflib.unified_diff(
                current["body_text"].splitlines(),
                revised_body.splitlines(),
                fromfile=f"v{current['current_version']}",
                tofile=f"v{current['current_version'] + 1}",
                lineterm="",
            )
        )
        pref_candidate = extract_preference_candidate(user_feedback)
        cited_ids = list(dict.fromkeys(current["cited_memory_ids"] + [i["fact_id"] for i in recall["items"]]))
        updated = await self.repo.record_draft_revision(
            draft_id,
            new_body=revised_body,
            user_feedback=user_feedback,
            diff_unified=diff,
            cited_memory_ids=cited_ids,
            proposed_pref_update=pref_candidate,
        )
        await self.repo.log_audit("draft.revised", actor, draft_id, {"version": updated["current_version"]})
        await self.publish("draft.updated", updated, updated["lane_id"])
        return updated

    async def approve_and_send(
        self,
        draft_id: str,
        *,
        actor: str,
        idempotency_key: str | None = None,
        edited_body: str | None = None,
        edited_subject: str | None = None,
        commit_preference: bool = False,
    ) -> dict[str, Any]:
        idem_key = idempotency_key or f"send_{draft_id}_{uuid.uuid4().hex[:8]}"
        duplicate = await self.repo.find_draft_by_idempotency_key(idem_key)
        if duplicate and duplicate["state"] == "SENT":
            return duplicate

        current = await self.repo.get_draft_task(draft_id)
        if not current:
            raise KeyError(f"Draft not found: {draft_id}")
        if current["state"] not in {"PENDING_REVIEW", "SNOOZED", "SEND_FAILED"}:
            raise ValueError(f"Draft in state {current['state']} cannot be sent")

        if edited_body is not None and edited_body.strip() != current["body_text"].strip():
            diff = "\n".join(
                difflib.unified_diff(
                    current["body_text"].splitlines(),
                    edited_body.splitlines(),
                    fromfile=f"v{current['current_version']}",
                    tofile=f"v{current['current_version'] + 1}(manual)",
                    lineterm="",
                )
            )
            current = await self.repo.record_draft_revision(
                draft_id,
                new_body=edited_body,
                user_feedback="[手动微调后发送]",
                diff_unified=diff,
                subject=edited_subject,
                proposed_pref_update=current["proposed_pref_update"],
            )

        approved_at = utc_now()
        approval_token = sign_approval_token(
            self.settings,
            current["draft_id"],
            int(current["current_version"]),
            actor,
        )
        await self.repo.update_draft_state(
            draft_id,
            state="SENDING",
            idempotency_key=idem_key,
            approval_actor=actor,
            approved_at=approved_at,
        )

        try:
            receipt = await self.outbox.dispatch_approved_draft(
                draft=current,
                actor=actor,
                approval_token=approval_token,
                idempotency_key=idem_key,
            )
        except Exception as exc:  # noqa: BLE001
            failed = await self.repo.update_draft_state(draft_id, state="SEND_FAILED", last_error=str(exc))
            await self.publish("draft.updated", failed or current, current["lane_id"])
            raise

        sent = await self.repo.update_draft_state(
            draft_id,
            state="SENT",
            sent_at=utc_now(),
            send_receipt=receipt,
            last_error=None,
        )
        assert sent is not None

        # Commit interaction summary & optional learned preference into long-term memory, then archive draft lane
        ext_msg = sent.get("external_message") or {}
        scope = f"contact:{ext_msg['contact_id']}" if ext_msg.get("contact_id") else "global"
        await self.retriever.remember(
            title=f"已回复：{sent['subject']}",
            content=f"已向 {', '.join(sent['recipients'])} 发送回复：{sent['body_text'][:220]}",
            scope=scope,
            tier="L1",
            tags=["outbox", sent["channel"]],
            source_ref=sent["draft_id"],
        )
        if commit_preference and sent["proposed_pref_update"]:
            await self.retriever.remember(
                title="已确认沟通偏好",
                content=sent["proposed_pref_update"],
                scope=scope,
                tier="L1",
                tags=["preference", "style"],
                source_ref=sent["draft_id"],
                confidence=0.98,
            )
        await self.repo.update_lane_runtime(sent["lane_id"], status="archived")
        await self.publish("draft.sent", sent, sent["lane_id"])
        return sent

    async def dismiss_draft(self, draft_id: str, *, actor: str) -> dict[str, Any]:
        updated = await self.repo.update_draft_state(draft_id, state="DISMISSED")
        if not updated:
            raise KeyError(f"Draft not found: {draft_id}")
        await self.repo.update_lane_runtime(updated["lane_id"], status="archived")
        await self.repo.log_audit("draft.dismissed", actor, draft_id)
        await self.publish("draft.updated", updated, updated["lane_id"])
        return updated
