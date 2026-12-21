"""Pluggable ChannelAdapter interface & built-in Sandbox adapter (email/IM adapters plug in later)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from app.db.repository import utc_now


@dataclass
class SendPayload:
    draft_id: str
    channel: str
    recipients: list[str]
    subject: str
    body_text: str
    attachments: list[str]
    external_thread_id: str
    idempotency_key: str


class ChannelAdapter(Protocol):
    name: str

    async def send(self, payload: SendPayload) -> dict[str, Any]: ...


class SandboxChannelAdapter:
    """Built-in safe outbound adapter for validating the full HITL approval flow before connecting real email/IM."""

    name = "sandbox"

    def __init__(self) -> None:
        self.sent_ledger: list[dict[str, Any]] = []

    async def send(self, payload: SendPayload) -> dict[str, Any]:
        receipt = {
            "provider": self.name,
            "external_message_id": f"sbx_sent_{uuid.uuid4().hex[:10]}",
            "recipients": payload.recipients,
            "subject": payload.subject,
            "idempotency_key": payload.idempotency_key,
            "delivered_at": utc_now(),
        }
        self.sent_ledger.append({**receipt, "body_text": payload.body_text})
        return receipt


class ChannelRegistry:
    """Holds registered outbound adapters. Future Email/Feishu/WeCom adapters register here cleanly."""

    def __init__(self) -> None:
        self._adapters: dict[str, ChannelAdapter] = {}

    def register(self, adapter: ChannelAdapter) -> None:
        self._adapters[adapter.name] = adapter

    def get(self, channel_name: str) -> ChannelAdapter:
        if channel_name in self._adapters:
            return self._adapters[channel_name]
        # Fall back to sandbox if an unconfigured external channel is tested in dry-run mode
        if "sandbox" in self._adapters:
            return self._adapters["sandbox"]
        raise KeyError(f"No outbound adapter registered for channel: {channel_name}")

    def list_channels(self) -> list[str]:
        return sorted(self._adapters.keys())
