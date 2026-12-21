"""Project API integration tests using the temporary database and sandbox channel."""

import pytest
from fastapi.testclient import TestClient

from app.db.projects import summarize_projects
from app.db.repository import Repository


P = "/api/v1/projects"
PROJECT = {"name": "样本复核", "goal": "核对两份记录"}
MANUAL = {"source_type": "manual", "source_ref": "复核笔记第 2 页", "summary": "两份记录一致"}
ACTION = {"title": "复核草稿", "acceptance": "核对所有数字", "approval": "manual"}


@pytest.fixture()
def api(client: TestClient, auth_headers: dict[str, str]) -> TestClient:
    client.headers.update(auth_headers)
    return client


def _create(api: TestClient, path: str, data: dict) -> dict:
    response = api.post(path, json=data)
    assert response.status_code == 201, response.text
    return response.json()["project" if path == P else "item"]


@pytest.fixture()
def project(api: TestClient) -> str:
    return f"{P}/{_create(api, P, PROJECT)['project_id']}"


def _detail(api: TestClient, project: str) -> dict:
    response = api.get(project)
    assert response.status_code == 200, response.text
    return response.json()


def _edit(api: TestClient, project: str, collection: str, item_id: str, data: dict) -> None:
    response = api.put(f"{project}/{collection}/{item_id}", json=data)
    assert response.is_success, response.text
    [stored] = _detail(api, project)[collection]
    assert stored["id"] == item_id
    assert {key: stored[key] for key in data} == data


def test_projects_require_authentication(client: TestClient) -> None:
    assert client.get(P).status_code in (401, 403)
    assert client.get("/api/v1/desk").status_code in (401, 403)
    assert client.get("/api/v1/drafts?summary=true").status_code in (401, 403)
    assert client.post(P, json=PROJECT).status_code in (401, 403)


def test_desk_shows_only_open_active_work(api: TestClient, project: str) -> None:
    ev = _create(api, f"{project}/evidence", MANUAL)
    decision = _create(api, f"{project}/decisions", {"title": "复测吗", "evidence_id": ev["id"]})
    _create(api, f"{project}/actions", {**ACTION, "status": "blocked", "prerequisite": "缺原图"})
    _create(api, f"{project}/milestones", {"title": "交稿", "due_date": "2030-04-01"})
    _create(api, f"{project}/milestones", {"title": "无日期"})
    _create(api, f"{project}/actions", ACTION)
    items = {i["section"]: i for i in api.get("/api/v1/desk").json()["items"]}
    assert items["decisions"]["id"] == decision["id"]
    assert items["decisions"]["detail"] == MANUAL["summary"]
    assert items["actions"]["detail"] == "缺原图"
    assert items["milestones"]["due_date"] == "2030-04-01"
    assert len(api.get("/api/v1/desk").json()["items"]) == 3
    assert api.put(project, json={**PROJECT, "status": "paused"}).is_success
    assert api.get("/api/v1/desk").json()["items"] == []


def test_discussion_gets_only_its_own_project_context(api: TestClient, project: str, monkeypatch) -> None:
    from unittest.mock import AsyncMock

    harness = api.app.state.harness
    turn = AsyncMock(wraps=harness.run_turn)
    monkeypatch.setattr(harness, "run_turn", turn)
    pid = project.split("/")[-1]
    topic = api.post("/api/v1/lanes", json={"title": "讨论", "metadata": {"project_id": pid}}).json()["lane"]
    for lane in [topic["lane_id"], "chat:general"]:
        assert api.post(f"/api/v1/lanes/{lane}/messages", json={"content_md": "从哪里开始？"}).is_success
    first, second = [call.kwargs["prompt"] for call in turn.await_args_list]
    assert PROJECT["goal"] in first and PROJECT["name"] in first
    assert "[课题背景" not in second and PROJECT["goal"] not in second


def test_new_project_has_actionable_suggestions(api: TestClient, project: str) -> None:
    detail = _detail(api, project)
    assert {"project", "milestones", "evidence", "decisions", "actions", "suggestions", "digest"} <= detail.keys()
    project_id = detail["project"]["project_id"]
    assert project == f"{P}/{project_id}"
    assert {key: detail["project"][key] for key in PROJECT} == PROJECT
    assert project_id in {item["project_id"] for item in api.get(P).json()["projects"]}
    assert detail["suggestions"]
    for suggestion in detail["suggestions"]:
        assert suggestion["reason"].strip() and suggestion["acceptance"].strip()


def test_blank_fields_are_rejected(api: TestClient, project: str) -> None:
    for path, data, fields in [
        (P, PROJECT, ("name", "goal")),
        (f"{project}/milestones", {"title": "初审"}, ("title",)),
        (f"{project}/evidence", MANUAL, ("source_ref", "summary")),
        (f"{project}/decisions", {"title": "是否通过"}, ("title",)),
        (f"{project}/actions", ACTION, ("title", "acceptance")),
    ]:
        for field in fields:
            response = api.post(path, json={**data, field: " \t "})
            assert 400 <= response.status_code < 500, (path, field, response.text)
    detail = _detail(api, project)
    assert all(not detail[key] for key in ("milestones", "evidence", "decisions", "actions"))


def test_milestone_and_decision_completion(api: TestClient, project: str) -> None:
    milestone = _create(api, f"{project}/milestones", {"title": "初审"})
    _edit(api, project, "milestones", milestone["id"], {"title": "复审", "status": "done"})

    evidence = _create(api, f"{project}/evidence", MANUAL)
    data = {"title": "是否通过", "evidence_id": evidence["id"]}
    decision = _create(api, f"{project}/decisions", data)
    assert decision["status"] == "pending"
    decided = {**data, "status": "decided", "rationale": "两份记录一致", "outcome": "通过"}
    path = f"{project}/decisions/{decision['id']}"
    for field in ("outcome", "rationale"):
        assert 400 <= api.put(path, json={**decided, field: "  "}).status_code < 500
    assert _detail(api, project)["decisions"][0]["status"] == "pending"
    _edit(api, project, "decisions", decision["id"], decided)


@pytest.mark.parametrize("collection,data", [("decisions", {"title": "是否通过"}), ("actions", ACTION)])
def test_rejects_cross_project_evidence_and_edits(api: TestClient, project: str, collection: str, data: dict) -> None:
    other = _create(api, P, {**PROJECT, "name": "独立复核"})
    other_path = f"{P}/{other['project_id']}"
    evidence = _create(api, f"{other_path}/evidence", MANUAL)
    foreign = {**data, "evidence_id": evidence["id"]}
    path = f"{project}/{collection}"
    assert 400 <= api.post(path, json=foreign).status_code < 500
    item = _create(api, path, data)
    edit = {**data, "status": item["status"], "title": "越界修改"}
    assert 400 <= api.put(f"{path}/{item['id']}", json={**foreign, **edit}).status_code < 500
    assert 400 <= api.put(f"{other_path}/{collection}/{item['id']}", json=edit).status_code < 500
    [stored] = _detail(api, project)[collection]
    assert stored["title"] == data["title"] and not stored.get("evidence_id")


def test_real_sources_and_completing_draft_action_never_sends(api: TestClient, project: str) -> None:
    lane = api.post("/api/v1/lanes", json={"lane_type": "chat", "title": "复核记录"}).json()["lane"]
    turn = api.post(f"/api/v1/lanes/{lane['lane_id']}/messages", json={"content_md": "已核对两份记录"})
    upload = api.post("/api/v1/media/upload", files={"file": ("sample.csv", b"id,count\n1,2\n", "text/csv")})
    draft = api.post(
        "/api/v1/inbox/ingest",
        json={"channel": "sandbox", "sender_address": "review@example.test", "body_text": "请确认复核结果。"},
    ).json()["draft"]
    [summary] = api.get("/api/v1/drafts?summary=true").json()["drafts"]
    assert summary["draft_id"] == draft["draft_id"]
    assert set(summary) == {"draft_id", "state", "updated_at", "contact_id", "sender_name", "subject", "received_at"}
    assert not api.get("/api/v1/drafts?summary=true&state=SENT").json()["drafts"]
    refs = {
        "message": turn.json()["user_message"]["message_id"],
        "media": upload.json()["asset"]["asset_id"],
        "snapshot": api.get("/api/v1/ops/snapshots").json()["snapshots"][0]["snapshot_id"],
        "draft": draft["draft_id"],
    }
    path = f"{project}/evidence"
    for kind, ref in refs.items():
        candidates = api.get(f"/api/v1/project-sources/{kind}", params={"q": ref}).json()["sources"]
        assert [source["id"] for source in candidates] == [ref]
        assert set(candidates[0]) == {"id", "label", "excerpt", "source_time"}
        data = {"source_type": kind, "source_ref": ref, "summary": "复核记录"}
        missing = ref[:-1] + ("0" if ref[-1] != "0" else "1")
        response = api.post(path, json={**data, "source_ref": missing})
        assert 400 <= response.status_code < 500, (kind, response.text)
        _create(api, path, data)
    records = _detail(api, project)["evidence"]
    assert len(records) == len(refs)
    assert {row["source_type"]: row["source_ref"] for row in records} == refs
    draft_evidence = next(row for row in records if row["source_type"] == "draft")
    assert not api.app.state.sandbox_adapter.sent_ledger

    action = {**ACTION, "approval": "required", "evidence_id": draft_evidence["id"]}
    item = _create(api, f"{project}/actions", action)
    assert item["status"] == "todo"
    blocked = {**action, "status": "blocked"}
    assert 400 <= api.put(f"{project}/actions/{item['id']}", json=blocked).status_code < 500
    _edit(api, project, "actions", item["id"], {**blocked, "prerequisite": "等待第二份记录"})
    done = {**action, "status": "done", "result": "数字已核对"}
    response = api.put(f"{project}/actions/{item['id']}", json={**done, "result": "  "})
    assert 400 <= response.status_code < 500
    assert _detail(api, project)["actions"][0]["status"] == "blocked"
    _edit(api, project, "actions", item["id"], done)
    assert api.get(f"/api/v1/drafts/{draft['draft_id']}").json()["draft"]["state"] == "PENDING_REVIEW"
    assert not api.app.state.sandbox_adapter.sent_ledger


def test_stale_update_does_not_overwrite_a_newer_record(api: TestClient, project: str) -> None:
    version = _detail(api, project)["project"]["updated_at"]
    headers = {"If-Match": f'"{version}"'}
    paused = {**PROJECT, "status": "paused"}
    assert api.put(project, headers=headers, json=paused).is_success
    assert api.put(project, headers=headers, json=PROJECT).status_code == 409
    detail = _detail(api, project)
    assert detail["project"]["status"] == "paused"
    assert not detail["suggestions"]
    assert len(detail["changes"]) == 2


def test_event_failure_rolls_back_the_item_and_change(api, project, monkeypatch):
    async def fail_event(*args, **kwargs):
        raise RuntimeError("event write interrupted")

    before = _detail(api, project)
    with monkeypatch.context() as patch:
        patch.setattr(api.app.state.repo, "insert_event", fail_event)
        with pytest.raises(RuntimeError, match="event write interrupted"):
            api.post(project + "/evidence", json=MANUAL)
    assert _detail(api, project) == before
    _create(api, project + "/evidence", MANUAL)
    assert len(_detail(api, project)["evidence"]) == 1


def test_project_events_are_durable_and_contain_only_refresh_hints(api, project, settings):
    with api.websocket_connect(f"/api/v1/ws?after_seq=0&token={settings.dev_token}") as ws:
        initial = ws.receive_json()
        assert initial["event_type"] == "project.updated"
        _create(api, project + "/evidence", MANUAL)
        live = ws.receive_json()
        assert live["payload"] == {"project_id": project.split("/")[-1], "section": "evidence"}
        assert live["lane_id"] is None
    with api.websocket_connect(f"/api/v1/ws?after_seq={initial['seq']}&token={settings.dev_token}") as ws:
        assert ws.receive_json() == live


async def test_heartbeat_is_incremental_and_survives_restart(api: TestClient, project: str, settings) -> None:
    _create(api, project + "/decisions", {"title": "是否需要复测"})
    other = f"{P}/{_create(api, P, {**PROJECT, 'name': '另一项目'})['project_id']}"
    worker = Repository(settings.db_path)
    await worker.open()
    try:
        assert await summarize_projects(worker) == 2
        first = _detail(api, project)
        assert first["digest"]["last_seq"] == first["changes"][0]["seq"]
        assert "2 处变化" in first["digest"]["summary"]
        assert "是否需要复测" in first["digest"]["summary"]
        independent = _detail(api, other)["digest"]
    finally:
        await worker.close()
    await worker.open()
    try:
        assert await summarize_projects(worker) == 0
        _create(api, project + "/actions", {**ACTION, "status": "blocked", "prerequisite": "等待批准"})
        assert await summarize_projects(worker) == 1
        updated = _detail(api, project)
        assert "1 处变化" in updated["digest"]["summary"]
        assert "受阻 1 项" in updated["digest"]["summary"]
        assert updated["digest"]["last_seq"] > first["digest"]["last_seq"]
        assert _detail(api, other)["digest"] == independent
        assert any(s["reason"] == "等待批准" for s in updated["suggestions"])
        assert await worker.list_messages("chat:general") == []
    finally:
        await worker.close()
