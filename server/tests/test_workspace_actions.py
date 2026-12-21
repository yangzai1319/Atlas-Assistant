"""Workspace actions use the registered app, a temporary vault and sandbox mail only."""
import json
import sqlite3
from pathlib import Path

import pytest

BASE = "/api/v1"
MEDIA = BASE + "/media/"
SEARCH = BASE + "/workspace/media"
LANES = BASE + "/lanes"


@pytest.fixture()
def api(client, auth_headers):
    client.headers.update(auth_headers)
    return client


def upload(api, name="data.txt", payload=b"unique summary"):
    response = api.post(MEDIA + "upload", files={"file": (name, payload, "text/plain")})
    assert response.status_code == 200
    return response.json()["asset"]


def incoming(api, ids=None):
    result = api.post(BASE + "/inbox/ingest", json={
        "sender_address": "reader@example.invalid", "sender_name": "林同学",
        "body_text": "请看曲线。", "channel": "sandbox", "media_ids": ids or [],
    })
    assert result.status_code == 201
    return result.json()["draft"]


def test_actions_require_authentication(client):
    assert client.patch(LANES + "/chat:general", json={"status": "archived"}).status_code == 401
    assert client.get(SEARCH).status_code == 401
    assert client.delete(MEDIA + "unknown").status_code == 401
    assert client.post(MEDIA + "unknown/restore").status_code == 401
    assert client.get(BASE + "/drafts/unknown/english-option").status_code == 401


def test_chat_only_archive_keeps_project_and_history(api):
    meta = {"project_id": "project-test"}
    lane = api.post(LANES, json={"metadata": meta, "title": "旧名称"}).json()["lane"]
    url = LANES + "/" + lane["lane_id"]
    assert api.post(url + "/messages", json={"content_md": "对照记录"}).status_code == 200
    messages = api.get(url + "/messages").json()["messages"]
    for invalid in ({"title": "  "}, {"title": "x" * 161}, {"status": "deleted"},
                    {"title": "测试", "metadata": {}}, {"status": "archived", "title": "测试"}):
        assert api.patch(url, json=invalid).status_code == 422
    assert api.patch(url, json={"title": " 测试 "}).json()["lane"]["title"] == "测试"
    assert api.patch(url, json={"status": "archived"}).status_code == 200
    assert not any(l["lane_id"] == lane["lane_id"] for l in api.get(LANES).json()["lanes"])
    history = api.get(LANES, params={"include_archived": True, "lane_type": "chat"}).json()["lanes"]
    assert any(l["lane_id"] == lane["lane_id"] and l["status"] == "archived" for l in history)
    assert api.patch(url, json={"title": "改归档"}).status_code == 409
    restored = api.patch(url, json={"status": "active"}).json()["lane"]
    assert restored["metadata"] == meta and restored["title"] == "测试"
    assert api.get(url + "/messages").json()["messages"] == messages
    for kind in ("ops", "draft", "heartbeat"):
        other = api.post(LANES, json={"lane_type": kind}).json()["lane"]
        for data in ({"title": "修改"}, {"status": "archived"}):
            assert api.patch(LANES + "/" + other["lane_id"], json=data).status_code == 404


def test_search_delete_shared_blob_restore(api):
    assert api.get(SEARCH, params={"trash": True}).json()["assets"] == []
    first = upload(api, "Alpha_100%.txt")
    other = upload(api, "Beta.txt")
    assert first["storage_path"] == other["storage_path"]
    url = MEDIA + first["asset_id"]
    assert api.get(SEARCH, params={"q": "alpha_100%"}).json()["assets"] == [first]
    assert api.get(SEARCH, params={"q": "%"}).json()["assets"] == [first]
    assert api.get(SEARCH, params={"q": "ALPHA", "media_kind": "video"}).json()["assets"] == []
    assert api.get(SEARCH, params={"q": "unique summary", "limit": 1}).json() == {"assets": [other], "more": True}
    assert api.get(SEARCH, params={"offset": 1}).json()["assets"] == [first]
    assert api.delete(url).status_code == 200
    assert api.delete(url).status_code == 404
    assert api.get(url).status_code == 404
    assert api.get(SEARCH).json()["assets"] == [other]
    assert api.get(SEARCH, params={"trash": True}).json()["assets"] == [first]
    assert Path(first["storage_path"]).read_bytes() == b"unique summary"
    assert api.get(MEDIA + other["asset_id"] + "/stream").content == b"unique summary"
    assert api.post(url + "/restore").status_code == 200
    assert api.get(url).json()["asset"] == first
    assert api.post(url + "/restore").status_code == 404
    assert api.get(SEARCH, params={"trash": True}).json()["assets"] == []


@pytest.mark.parametrize("reason", ["周报", "来信", "邮件附件", "课题证据", "对话", "整理中"])
def test_delete_refused_without_losing_original(api, settings, reason):
    asset = upload(api)
    aid = asset["asset_id"]
    if reason == "来信":
        incoming(api, [aid])
    elif reason == "课题证据":
        project = api.post(BASE + "/projects", json={"name": "课题", "goal": "保存附件"}).json()["project"]
        result = api.post(BASE + "/projects/" + project["project_id"] + "/evidence",
                          json={"source_type": "media", "source_ref": aid, "summary": "原始记录"})
        assert result.status_code == 201
    elif reason == "对话":
        url = LANES + "/chat:general"
        assert api.post(url + "/messages", json={"media_ids": [aid], "content_md": "核对"}).is_success
        assert api.patch(url, json={"status": "archived"}).is_success
    else:
        with sqlite3.connect(settings.db_path) as db:
            if reason == "周报":
                db.execute("""INSERT INTO weekly_reports(id,sha256,asset_id,person,basis,anchor,created_at,updated_at)
                               VALUES('report',?,?,'','','','','')""", (asset["sha256"], aid))
            elif reason == "邮件附件":
                draft = incoming(api)
                db.execute("UPDATE draft_tasks SET attachments_json=? WHERE draft_id=?",
                           (json.dumps([aid]), draft["draft_id"]))
            else:
                db.execute("UPDATE media_assets SET parse_status='processing' WHERE asset_id=?", (aid,))
    result = api.delete(MEDIA + aid)
    assert result.status_code == 409 and reason in result.json()["detail"]
    assert api.get(MEDIA + aid).is_success and Path(asset["storage_path"]).exists()
    assert not api.get(SEARCH, params={"trash": True}).json()["assets"]


def test_audit_error_rolls_back_removal(api, settings):
    asset = upload(api)
    with sqlite3.connect(settings.db_path) as db:
        db.execute("""CREATE TRIGGER abort_removal BEFORE INSERT ON audit_log WHEN NEW.action='media.removed'
                      BEGIN SELECT RAISE(ABORT, 'test rollback'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="test rollback"):
        api.delete(MEDIA + asset["asset_id"])
    assert api.get(MEDIA + asset["asset_id"]).json()["asset"] == asset
    assert not api.get(SEARCH, params={"trash": True}).json()["assets"]


def test_shortcuts_use_saved_version_and_never_approve(api):
    draft = incoming(api)
    url = BASE + "/drafts/" + draft["draft_id"]
    assert api.get(url + "/english-option").json() == {"enabled": True, "version": 1, "model": False}
    assert api.get(url).json()["draft"] == draft
    edit = {"expected_version": 1, "edited_body": "非常感谢，保留数字 17。\n\n祝好！", "user_feedback": "去掉落款"}
    revised = api.post(url + "/revise", json=edit).json()["draft"]
    assert revised["revisions"][-2]["body_text"] == edit["edited_body"]
    assert revised["body_text"] == "非常感谢，保留数字 17。"
    assert api.get(url + "/english-option").json() == {"enabled": False, "version": 3, "model": False}
    assert api.post(url + "/revise", json=edit).status_code == 409
    short = api.post(url + "/revise", json={"expected_version": 3, "edited_body": revised["body_text"],
                                            "user_feedback": "简短一点"}).json()["draft"]
    assert short["body_text"] == "感谢，保留数字 17。" and short["state"] == "PENDING_REVIEW"
    assert not api.app.state.sandbox_adapter.sent_ledger
