"""Demo identity, invitations, permissions and review boundaries."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.demo import create_app


MASTER = "offline-demo-key"
BOOTSTRAP = "offline-teacher-hash"


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_ACCESS_HASH", hashlib.sha256(MASTER.encode()).hexdigest())
    monkeypatch.setenv("ATLAS_TEACHER_HASH", hashlib.sha256(BOOTSTRAP.encode()).hexdigest())
    monkeypatch.setenv("ATLAS_RUNNER_TOKEN", "offline-runner-token-long-enough")
    monkeypatch.setenv("ATLAS_RUNNER_MODE", "mock")

    def runner(request):
        assert request.headers["Authorization"] == "Bearer offline-runner-token-long-enough"
        return httpx.Response(200, text=json.dumps({"type": "result", "agent": "main",
                                                     "text": "离线结果"}, ensure_ascii=False) + "\n")

    database = tmp_path / "demo.sqlite3"
    app = create_app(database=database, transport=httpx.MockTransport(runner))
    with TestClient(app) as client:
        def login(name: str, invite: str):
            payload = {"name": name, "key": MASTER}
            if invite:
                payload["invite"] = invite
            response = client.post("/demo/login", json=payload)
            assert response.status_code == 200
            token = response.json()["token"]
            return token, {"Authorization": "Bearer " + token}

        yield client, login, database


def test_preassigned_teacher_and_invitations_are_single_use(context):
    client, login, _ = context
    assert client.post("/demo/login", json={"name":"First", "key":MASTER}).status_code == 401
    teacher, th = login("Teacher", BOOTSTRAP)
    assert client.post("/demo/login", json={"name":"Other", "key":MASTER,
                                             "invite":BOOTSTRAP}).status_code == 401
    assert client.get("/demo/state", headers=th).json()["me"]["role"] == "teacher"
    project = client.get("/demo/state", headers=th).json()["projects"][0]["id"]
    invite = client.post("/demo/invites", json={"project_ids": [project]}, headers=th).json()["invite"]
    student, sh = login("Student", invite)
    assert client.post("/demo/login", json={"name": "Other", "key": MASTER,
                                             "invite": invite}).status_code == 401
    assert client.post("/demo/login", json={"name": "Fake", "key": "wrong"}).status_code == 401
    assert client.get("/demo/state", headers=sh).json()["me"]["role"] == "student"
    assert teacher != student


def test_logout_requires_reauthentication_and_device_is_not_a_session(context):
    client, _, database = context
    auth = {"name": "Teacher", "key": MASTER}
    result = client.post("/demo/login", json={**auth, "invite": BOOTSTRAP}).json()
    token, device = result["token"], result["device"]
    assert device and token and token != device
    headers = {"Authorization": "Bearer " + token}
    assert client.get("/demo/state", headers={"Authorization": "Bearer " + device}).status_code == 401
    assert client.post("/demo/logout", headers=headers, json={}).is_success
    assert client.get("/demo/state", headers=headers).status_code == 401
    assert client.post("/demo/login", json={**auth, "device": token}).status_code == 401
    assert client.post("/demo/login", json={**auth, "key":"wrong", "device":device}).status_code == 401
    new = client.post("/demo/login", json={**auth, "device":device}).json()
    assert new["token"] != token and new["device"] == device
    headers = {"Authorization": "Bearer " + new["token"]}
    assert client.get("/demo/state", headers=headers).is_success
    with sqlite3.connect(database) as db:
        db.execute("UPDATE sessions SET expires=0")
    assert client.get("/demo/state", headers=headers).status_code == 401


def test_student_scope_teacher_review_and_revocation(context):
    client, login, database = context
    _, th = login("Teacher", BOOTSTRAP)
    project_a = client.get("/demo/state", headers=th).json()["projects"][0]["id"]
    project_b = client.post("/demo/projects", headers=th, json={"name": "Independent"}).json()["id"]
    invite = client.post("/demo/invites", headers=th,
                         json={"project_ids": [project_a]}).json()["invite"]
    _, sh = login("Student", invite)
    assert client.get("/demo/state", headers=sh).json()["projects"] == [
        {"id": project_a, "name": "课题组科研训练"}
    ]

    outside = client.post("/demo/tasks", headers=sh, json={
        "request_id": str(uuid.uuid4()), "project_id": project_b,
        "domain": "paper", "prompt": "检查摘要"
    })
    assert outside.status_code == 403

    pending = client.post("/demo/tasks", headers=sh, json={
        "request_id": str(uuid.uuid4()), "project_id": project_a,
        "domain": "admin", "prompt": "替我给导师发邮件并提交申请"
    }).json()
    scope = client.get("/demo/state", headers=sh).json()
    task = next(task for task in scope["tasks"] if task["id"] == pending["id"])
    assert task["status"] == "review" and "邮件" not in task["result"]

    assert client.post(f"/demo/tasks/{task['id']}/share", headers=sh,
                       json={"text": "unauthorized"}).status_code == 403
    assert client.post(f"/demo/tasks/{task['id']}/rule", headers=sh,
                       json={"text": "student rule"}).status_code == 403
    assert client.get("/demo/state", headers=th).json()["tasks"][0]["id"] == task["id"]
    assert client.post(f"/demo/tasks/{task['id']}/reply", headers=th,
                       json={"text": "先讨论，再确认"}).status_code == 200
    assert client.get("/demo/state", headers=sh).json()["tasks"][0]["reply"] == "先讨论，再确认"
    _, peer = login("Peer", client.post("/demo/invites", headers=th,
                      json={"project_ids":[project_a]}).json()["invite"])
    assert client.get("/demo/state", headers=peer).json()["tasks"] == []
    sid = client.post(f"/demo/tasks/{task['id']}/share", headers=th,
                      json={"text":"edited"}).json()["id"]
    snapshot = client.get("/demo/state", headers=peer)
    assert "先讨论" not in snapshot.text and "邮件" not in snapshot.text
    assert snapshot.json()["shares"] == [{"project_id":project_a,"text":"edited","id":sid}]
    assert client.delete(f"/demo/shares/{sid}", headers=peer).status_code == 403
    assert client.delete(f"/demo/shares/{sid}", headers=th).is_success
    assert client.get("/demo/state", headers=peer).json()["shares"] == []

    member_id = next(member["id"] for member in client.get("/demo/state", headers=th).json()["members"]
                     if member["name"] == "Student")
    assert client.post(f"/demo/members/{member_id}", headers=th,
                       json={"project_ids": []}).status_code == 200
    assert client.get("/demo/state", headers=sh).status_code == 403


def test_malformed_input_does_not_echo_secrets_and_worker_uses_approved_share(context):
    client, login, database = context
    _, th = login("Teacher", BOOTSTRAP)
    project_id = client.get("/demo/state", headers=th).json()["projects"][0]["id"]
    invalid = "sample-not-a-credential-7f0e"
    response = client.post("/demo/login", json={"name": "x", "key": invalid * 100})
    assert response.status_code == 422 and invalid not in response.text

    _, sh = login("Student", client.post("/demo/invites", headers=th,
                         json={"project_ids": [project_id]}).json()["invite"])
    text = "shared citation"
    teacher_task = client.post("/demo/tasks", headers=th, json={
        "request_id": str(uuid.uuid4()), "project_id": project_id,
        "domain": "knowledge", "prompt": "record a source"
    }).json()["id"]
    assert client.post(f"/demo/tasks/{teacher_task}/share", headers=th,
                       json={"text": text}).status_code == 200
    rid = client.post(f"/demo/tasks/{teacher_task}/rule", headers=th,
                      json={"text": "facts require a source"}).json()["id"]
    assert client.post("/demo/tasks", headers=sh, json={
        "request_id": str(uuid.uuid4()), "project_id": project_id,
        "domain": "knowledge", "prompt": "explain the shared sources"
    }).status_code == 200
    with sqlite3.connect(database) as db:
        db.row_factory = sqlite3.Row
        import app.demo_dispatch as dispatch

        task = dict(db.execute("SELECT * FROM tasks WHERE owner_id=(SELECT id FROM members WHERE role='student')").fetchone())
        prompt = dispatch._authorized_prompt(db, task)
        assert text in prompt and "facts require a source" not in prompt
        assert client.post(f"/demo/rules/{rid}/activate", headers=sh).status_code == 403
        assert client.post(f"/demo/rules/{rid}/activate", headers=th).is_success
        assert "facts require a source" in dispatch._authorized_prompt(db, task)
        newer = client.post(f"/demo/tasks/{teacher_task}/rule", headers=th,
                            json={"text":"second version"}).json()["id"]
        assert client.post(f"/demo/rules/{newer}/activate", headers=th).is_success
        assert "second version" in dispatch._authorized_prompt(db, task)
        assert client.post(f"/demo/rules/{rid}/activate", headers=th).is_success
        prompt = dispatch._authorized_prompt(db, task)
        assert "facts require a source" in prompt and "second version" not in prompt
        assert db.execute("SELECT count(*) FROM activations").fetchone()[0] == 3
        assert db.execute("SELECT device_hash FROM members").fetchone()[0] != MASTER
