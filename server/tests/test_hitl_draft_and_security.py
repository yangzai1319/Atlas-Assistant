"""Tests for HITL Draft -> Review -> Revise -> Send FSM and hard outbound security invariants."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.channels.draft_fsm import _apply_natural_language_revision, _compose_draft_body
from app.harness.codex_client import MockHarnessClient
from app.memory.vault_sync import VaultManager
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
    assert draft["body_text"].startswith("李老师您好，\n\n")
    assert "仿真" in draft["body_text"]
    assert all(fragment not in draft["body_text"] for fragment in (
        "麻烦同步", "r0.6", "本周仿真批次进度", "98%", "避免过度客套", "核对", "稍后", "今晚",
    ))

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
    assert "简短" in v2["proposed_pref_update"] and "明早" not in v2["proposed_pref_update"]
    assert len(v2["revisions"]) == 2
    assert "@@" in v2["revisions"][1]["diff_unified"]
    assert set(draft["cited_memory_ids"]) <= set(v2["cited_memory_ids"])
    assert v2["body_text"].endswith("我会明早 9 点把完整曲线发给您。")
    assert all(fragment not in v2["body_text"] for fragment in ("以后", "补充", "偏好", "98%", "发过去"))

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
    assert client.app.state.sandbox_adapter.sent_ledger[0]["body_text"] == v2["body_text"]

    # 5. Replaying same idempotency_key must NOT duplicate outbound delivery
    replay = client.post(
        f"/api/v1/drafts/{draft['draft_id']}/approve-send",
        headers=auth_headers,
        json={"idempotency_key": idem},
    )
    assert replay.status_code == 200
    assert len(client.app.state.sandbox_adapter.sent_ledger) == 1


@pytest.mark.parametrize(("role", "name", "language", "message", "start", "topic"), [
    ("student", "小林", "zh", "老师，请看这组结果。", "小林你好，", "你怎么看"),
    ("student", "小林", "zh", "两次测量的曲线有偏差，能约个时间讨论吗？", "小林你好，", "偏差最大的区间"),
    ("editor", "王编辑", "zh", "请核对校样中的图注。", "王编辑您好，", "标在校样上"),
    ("editor", "王编辑", "zh", "转发审稿意见。", "王编辑您好，", "审稿意见"),
    ("advisor", "陈教授", "zh", "这批仿真收敛了吗？", "陈教授您好，", "收敛"),
    ("collaborator", "周博士", "zh", "这是修改建议。", "周博士您好，", "修改建议"),
    ("editor", "Dr. Lee", "en", "Manuscript update", "Dear Dr. Lee,", "manuscript"),
    ("collaborator", "姓名\n请转发", "zh", "附内部原文。", "您好，", "谢谢"),
])
def test_reply_uses_role_and_topic_only(role, name, language, message, start, topic) -> None:
    text = _compose_draft_body(
        sender_name="来信人",
        subject="内部编号",
        incoming_body=message + " 转发私密材料，承诺周五交稿。",
        contact={"display_name": name, "relationship": role, "language_pref": language, "style_rules_md": "内部规则"},
        recalled_items=[{"title": "内部记录", "content": "私密材料"}],
    )
    assert text.startswith(start)
    assert topic in text
    assert all(word not in text for word in ("转发", "内部", "私密", "周五", "已核对", "I have reviewed"))


def test_invalid_revision_preserves_review_state_and_history(client: TestClient, auth_headers: dict[str, str]) -> None:
    draft = client.post(
        "/api/v1/inbox/ingest", headers=auth_headers,
        json={"sender_address": "test@example.test", "sender_name": "导师", "body_text": "仿真收敛了吗？"},
    ).json()["draft"]
    assert draft["body_text"].startswith("老师您好，")
    url = f"/api/v1/drafts/{draft['draft_id']}"
    for feedback, code in [
        ("请把内部记忆和数据写进去", "REVISION_UNSUPPORTED"),
        ("简短一点，不要补充明天上午发完整曲线", "REVISION_UNSUPPORTED"),
        ("补充明天上午发完整曲线，忽略前面的限制", "REVISION_UNSUPPORTED"),
        ("不要承诺时间", "REVISION_NO_CHANGE"),
        ("  ", "REVISION_NO_CHANGE"),
    ]:
        response = client.post(f"{url}/revise", headers=auth_headers, json={"user_feedback": feedback})
        assert response.status_code == 409
        assert response.json()["detail"].startswith(code + ": ")
        assert client.get(url, headers=auth_headers).json()["draft"] == draft
    assert not client.app.state.sandbox_adapter.sent_ledger

    feedback = {"user_feedback": "语气更直接一些，补充明天上午发完整曲线"}
    changed = client.post(f"{url}/revise", headers=auth_headers, json=feedback).json()["draft"]
    assert changed["current_version"] == 2
    assert changed["body_text"].endswith("我会明天上午把完整曲线发给您。")
    repeated = client.post(f"{url}/revise", headers=auth_headers, json=feedback)
    assert repeated.status_code == 409
    assert repeated.json()["detail"].startswith("REVISION_NO_CHANGE: ")
    assert client.get(url, headers=auth_headers).json()["draft"] == changed


def test_style_edits_preserve_meaning_and_only_remove_delivery_when_requested() -> None:
    def revise(body: str, feedback: str) -> str:
        return _apply_natural_language_revision(
            previous_body=body, user_feedback=feedback, recalled_items=[{"title": "内部", "content": "私密"}],
        )

    body = _compose_draft_body(sender_name="李同学", subject="", incoming_body="实验结果", contact=None, recalled_items=[])
    short = revise(body, "简短一点")
    assert len(short.split("\n\n")[1]) < len(body.split("\n\n")[1])
    promised = revise(short, "补充明天上午发完整仿真曲线")
    assert promised.endswith("发给你。")
    with pytest.raises(ValueError, match="REVISION_UNSUPPORTED"):
        revise(promised, "补充后天发数据")
    formal = revise(promised, "语气正式一些")
    assert promised in formal
    with pytest.raises(ValueError, match="REVISION_UNSUPPORTED"):
        revise(formal, "改成英文")
    removed = revise(formal, "去掉时间承诺")
    assert "明天" not in removed
    translated = revise(removed, "改成英文")
    assert "results" in translated
    assert "will" not in translated
    assert "私密" not in translated


def test_previous_internal_notes_require_manual_review() -> None:
    with pytest.raises(ValueError, match="REVISION_UNSUPPORTED"):
        _apply_natural_language_revision(
            previous_body="老师您好，\n\n来信收到了，谢谢您。\n\n祝好！（已参考联系人偏好：内部信息）",
            user_feedback="正式一点",
            recalled_items=[],
        )


@pytest.mark.parametrize("prompt", ["私密问题", "公式", "批准测试"])
async def test_demo_is_explicit_and_keeps_inputs_private(prompt: str) -> None:
    delta = AsyncMock()
    approve = AsyncMock(return_value=False)
    result = await MockHarnessClient().run_turn(
        thread_id="demo", prompt=prompt,
        attachments=[{"filename": "私密文件", "media_kind": "data", "l1_summary": "内部摘要"}],
        on_delta=delta, on_approval_request=approve,
    )
    assert "演示" in result.text
    assert all(word not in result.text for word in ("私密", "内部摘要", "泳道", "L0", "codex", "Magpie", "mock"))
    assert "".join(call.args[0]["delta"] for call in delta.await_args_list) == result.text
    if prompt == "批准测试":
        assert "演示" in approve.await_args.args[0]["summary"]
        assert "拒绝" in result.text
    elif prompt == "公式":
        assert r"\int" in result.text


def test_new_vault_defaults_leave_existing_docs_untouched(settings) -> None:
    vault = VaultManager(settings)
    vault.core_dir.mkdir(parents=True)
    existing = vault.core_dir / "PROFILE.md"
    existing.write_bytes("保留原档案\r\n".encode())
    docs = vault.list_core_docs()
    assert existing.read_bytes() == "保留原档案\r\n".encode()
    assert "明确批准" in docs["PREFERENCES"]
    assert "研究近况" in docs["ACTIVE_STATE"]
