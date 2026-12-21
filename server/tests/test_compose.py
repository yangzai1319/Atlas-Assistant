"""Compose, edit and approve using only the test database and sandbox adapter."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest


COMPOSE = "/api/v1/drafts/compose"
MAIL = {
    "recipients": ["student@example.invalid"],
    "subject": "组会讨论",
    "body_text": "林同学你好，\n\n请带上测量记录。\n\n祝好！",
}


@pytest.fixture
def api(client, auth_headers):
    client.headers.update(auth_headers)
    return client


def test_compose_enters_review_and_only_approves_once(api):
    result = api.post(COMPOSE, json={**MAIL, "recipients": [*MAIL["recipients"], "peer@example.invalid"]})
    assert result.status_code == 201
    draft = result.json()["draft"]
    assert draft["channel"] == "sandbox"
    assert draft["state"] == "PENDING_REVIEW"
    assert draft["lane_id"].startswith("draft:")
    assert draft["subject"] == MAIL["subject"]
    assert draft["external_message"]["body_text"] == ""
    assert draft["external_message"]["external_thread_id"].startswith("compose_")
    assert draft["revisions"][0]["body_text"] == MAIL["body_text"]
    assert api.get("/api/v1/drafts?summary=true").json()["drafts"][0]["subject"] == MAIL["subject"]
    ledger = api.app.state.sandbox_adapter.sent_ledger
    assert not ledger

    url = "/api/v1/drafts/" + draft["draft_id"]
    approval = {"expected_version": 1, "idempotency_key": "compose-once", "edited_body": "只发送这一版。  \n"}
    for _ in range(2):
        sent = api.post(url + "/approve-send", json=approval).json()["draft"]
        assert sent["current_version"] == 2
        assert sent["state"] == "SENT"
        assert sent["send_receipt"]["provider"] == "sandbox"
    assert len(ledger) == 1
    assert ledger[0]["body_text"] == approval["edited_body"]
    assert ledger[0]["recipients"] == [*MAIL["recipients"], "peer@example.invalid"]
    assert api.post(url + "/approve-send", json={**approval, "edited_body": "不同的手改"}).status_code == 409
    assert api.post(url + "/dismiss").status_code == 409
    assert api.post(url + "/revise", json={"user_feedback": "正式"}).status_code == 409
    other = api.post(COMPOSE, json=MAIL).json()["draft"]
    assert other["lane_id"] != draft["lane_id"]
    assert api.post(f"/api/v1/drafts/{other['draft_id']}/approve-send", json=approval).status_code == 409
    assert len(ledger) == 1
    facts = api.get("/api/v1/memory/facts").json()["facts"]
    assert any("模拟发送" in fact["title"] for fact in facts)


@pytest.mark.parametrize("invalid", [
    {"channel": "unconfigured"}, {"recipients": []}, {"recipients": ["missing-address"]},
    {"recipients": ["one@example.invalid\r\nBcc: two@example.invalid"]},
    {"recipients": MAIL["recipients"] * 2}, {"subject": "\t"}, {"subject": "主题\n第二行"}, {"body_text": " \n "},
])
def test_invalid_compose_leaves_no_mail(api, invalid):
    assert api.post(COMPOSE, json={**MAIL, **invalid}).status_code == 422
    assert api.get("/api/v1/drafts").json()["drafts"] == []
    assert not api.app.state.sandbox_adapter.sent_ledger


def test_revision_preserves_custom_body_in_history_and_keeps_original_incoming(api):
    incoming = {"sender_address": "student@example.invalid", "sender_name": "林同学", "body_text": "请看曲线。"}
    draft = api.post("/api/v1/inbox/ingest", json=incoming).json()["draft"]
    url = "/api/v1/drafts/" + draft["draft_id"]
    manual = "林同学你好，\n\n麻烦您保留 77 K 的原始曲线。\n\n另附第 3 组数据。  \n\n祝好！"
    edit = {"edited_body": manual, "expected_version": 1}
    for instruction, code in [("改成英文", "REVISION_UNSUPPORTED"), ("不要承诺时间", "REVISION_NO_CHANGE")]:
        response = api.post(url + "/revise", json={**edit, "user_feedback": instruction})
        assert response.status_code == 409
        assert response.json()["detail"].startswith(code)
        assert api.get(url).json()["draft"] == draft

    result = api.post(url + "/revise", json={**edit, "user_feedback": "简短一点，去掉落款"})
    revised = result.json()["draft"]
    assert revised["external_message"] == draft["external_message"]
    assert revised["current_version"] == 3
    assert revised["state"] == "PENDING_REVIEW"
    assert revised["body_text"] == manual.replace("麻烦您", "请").removesuffix("\n\n祝好！")
    assert [r["body_text"] for r in revised["revisions"]] == [draft["body_text"], manual, revised["body_text"]]
    assert "-麻烦您保留 77 K" in revised["revisions"][-1]["diff_unified"]
    assert not api.app.state.sandbox_adapter.sent_ledger


def test_manual_save_rejects_stale_edits_approval_and_dismissal(api):
    draft = api.post(COMPOSE, json=MAIL).json()["draft"]
    url = "/api/v1/drafts/" + draft["draft_id"]
    manual = "改过的第一段。\n\n第二段。\n"
    result = api.post(url + "/revise", json={"edited_body": manual, "expected_version": 1})
    updated = result.json()["draft"]
    assert updated["current_version"] == 2
    assert updated["body_text"] == manual
    for path, payload in [
        ("/revise", {"edited_body": "缺少版本号"}),
        ("/revise", {"expected_version": 1, "edited_body": "旧版正文", "user_feedback": "正式"}),
        ("/approve-send", {"expected_version": 1, "idempotency_key": "stale-send"}),
        ("/dismiss?expected_version=1", {}),
    ]:
        response = api.post(url + path, json=payload)
        assert response.status_code == 409
        assert response.json()["detail"].startswith("DRAFT_CONFLICT:")
        assert api.get(url).json()["draft"] == updated
    assert not api.app.state.sandbox_adapter.sent_ledger


@pytest.mark.parametrize("second_action", ["revise", "approve-send"])
def test_competing_writers_cannot_overwrite_a_version(api, monkeypatch, second_action):
    draft = api.post(COMPOSE, json=MAIL).json()["draft"]
    url = "/api/v1/drafts/" + draft["draft_id"]
    orchestrator = api.app.state.drafts
    transition = orchestrator._transition
    barrier = asyncio.Barrier(2)

    async def simultaneous(*args, **kwargs):
        await asyncio.wait_for(barrier.wait(), timeout=5)
        return await transition(*args, **kwargs)

    monkeypatch.setattr(orchestrator, "_transition", simultaneous)
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(api.post, url + "/revise", json={"expected_version": 1, "edited_body": "甲的修改"}),
            pool.submit(api.post, url + "/" + second_action, json={"expected_version": 1, "edited_body": "乙的修改"}),
        ]
        results = [call.result() for call in calls]
    assert sorted(r.status_code for r in results) == [200, 409]
    saved = api.get(url).json()["draft"]
    assert saved == next(r for r in results if r.is_success).json()["draft"]
    assert [r["version"] for r in saved["revisions"]] == [1, 2]
    ledger = api.app.state.sandbox_adapter.sent_ledger
    if saved["state"] == "SENT":
        assert len(ledger) == 1
        assert ledger[0]["body_text"] == saved["body_text"] == "乙的修改"
    else:
        assert saved["state"] == "PENDING_REVIEW"
        assert not ledger
