"""Tests for HITL Draft -> Review -> Revise -> Send FSM and hard outbound security invariants."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mcp_servers import mailbox_mcp


def test_mailbox_mcp_never_exposes_direct_send_tool() -> None:
    """Hard security invariant: Codex MCP MUST NOT have any direct external send tool."""
    tool_names = [t["name"].lower() for t in mailbox_mcp.TOOL_DEFS]
    assert len(tool_names) >= 3
    for name in tool_names:
        assert "send" not in name
        assert "dispatch" not in name
        assert "smtp" not in name


@pytest.mark.asyncio
async def test_outbox_rejects_forged_approval_token(client: TestClient, auth_headers: dict[str, str]) -> None:
    draft = client.post(
        "/api/v1/inbox/ingest",
        headers=auth_headers,
        json={
            "channel": "sandbox",
            "sender_address": "advisor@univ.example",
            "sender_name": "张教授",
            "subject": "仿真进展询问",
            "body_text": "请问本周 r0.6 批次结果整理好了吗？",
        },
    ).json()["draft"]

    outbox = client.app.state.outbox
    with pytest.raises(PermissionError):
        await outbox.dispatch_approved_draft(
            draft=draft,
            actor="owner",
            approval_token="forged-invalid-token",
            idempotency_key="idem-forged-1",
        )


def test_hitl_full_draft_revise_and_idempotent_send(client: TestClient, auth_headers: dict[str, str]) -> None:
    # 1. Register contact + relevant long-term memory
    contact = client.post(
        "/api/v1/contacts",
        headers=auth_headers,
        json={
            "display_name": "李老师",
            "relationship": "advisor",
            "addresses": ["prof.li@univ.example"],
            "style_rules_md": "称呼老师，正文直接给数据结论，避免过度客套。",
        },
    ).json()["contact"]

    client.post(
        "/api/v1/memory/facts",
        headers=auth_headers,
        json={
            "title": "本周仿真批次进度",
            "content": "r0.6 批次 120 个工况已完成 98%，剩余 2 个收敛点预计今晚结束。",
            "scope": f"contact:{contact['contact_id']}",
            "tags": ["r0.6", "progress"],
        },
    )

    # 2. Ingest external message -> auto-creates isolated draft lane + PENDING_REVIEW v1
    ingested = client.post(
        "/api/v1/inbox/ingest",
        headers=auth_headers,
        json={
            "channel": "sandbox",
            "sender_address": "prof.li@univ.example",
            "sender_name": "李老师",
            "subject": "r0.6 批次进度",
            "body_text": "麻烦同步一下 r0.6 仿真进度和交付时间。",
        },
    )
    assert ingested.status_code == 201
    draft = ingested.json()["draft"]
    assert draft["state"] == "PENDING_REVIEW"
    assert draft["current_version"] == 1
    assert draft["lane_id"].startswith("draft:")
    assert len(draft["cited_memory_ids"]) >= 1

    # 3. User gives natural-language critique -> generates v2 with diff + preference candidate
    revised = client.post(
        f"/api/v1/drafts/{draft['draft_id']}/revise",
        headers=auth_headers,
        json={"user_feedback": "以后语气更直接简短一些，补充明早 9 点把完整曲线发过去。"},
    )
    assert revised.status_code == 200
    v2 = revised.json()["draft"]
    assert v2["current_version"] == 2
    assert v2["state"] == "PENDING_REVIEW"
    assert v2["proposed_pref_update"] != ""
    assert len(v2["revisions"]) == 2
    assert "@@" in v2["revisions"][1]["diff_unified"]

    # 4. User approves and sends with explicit idempotency key + commits learned preference
    idem = "idem-li-001"
    sent = client.post(
        f"/api/v1/drafts/{draft['draft_id']}/approve-send",
        headers=auth_headers,
        json={"idempotency_key": idem, "commit_preference": True},
    )
    assert sent.status_code == 200
    sent_body = sent.json()["draft"]
    assert sent_body["state"] == "SENT"
    assert sent_body["send_receipt"]["idempotency_key"] == idem
    assert len(client.app.state.sandbox_adapter.sent_ledger) == 1

    # 5. Replaying same idempotency_key must NOT duplicate outbound delivery
    replay = client.post(
        f"/api/v1/drafts/{draft['draft_id']}/approve-send",
        headers=auth_headers,
        json={"idempotency_key": idem},
    )
    assert replay.status_code == 200
    assert len(client.app.state.sandbox_adapter.sent_ledger) == 1
