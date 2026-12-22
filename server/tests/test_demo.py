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
            payload = {"name": name, "key": MASTER if invite == BOOTSTRAP else "student-test-pass"}
            if invite:
                payload["invite"] = invite
            response = client.post("/demo/login", json=payload)
            assert response.status_code == 200
            token = response.json()["token"]
            return token, {"Authorization": "Bearer " + token}

        yield client, login, database


def test_preassigned_teacher_and_invitations_are_single_use(context):
    client, login, _ = context
    direct = client.post("/demo/login", json={"name":"Teacher", "key":MASTER})
    assert direct.status_code == 200
    teacher = direct.json()["token"]
    th = {"Authorization": "Bearer " + teacher}
    assert client.get("/demo/state", headers=th).json()["me"]["role"] == "teacher"
    assert client.get("/demo/state").status_code == 401
    second = client.post("/demo/login", json={"name":"Teacher", "key":MASTER})
    assert second.status_code == 200 and second.json()["token"] != teacher
    assert client.get("/demo/state", headers={"Authorization": "Bearer " + second.json()["token"]}).is_success
    assert second.json()["id"] == direct.json()["id"]
    assert client.get("/demo/state", headers=th).json()["session_count"] == 2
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


def test_cookie_sessions_preserve_teacher_and_do_not_confuse_identities(context):
    client, login, database = context
    _, old = login("Original", BOOTSTRAP)
    prior = client.get("/demo/state", headers=old).json()["me"]
    web = {"X-Atlas-Web":"1"}
    direct = client.post("/demo/login", json={"key":MASTER}, headers=web)
    assert direct.status_code == 200
    assert "token" not in direct.json() and "device" not in direct.json()
    assert "HttpOnly" in direct.headers["set-cookie"] and "SameSite=strict" in direct.headers["set-cookie"]
    assert client.get("/demo/state", headers=web).json()["me"] == prior
    assert client.get("/demo/state").status_code == 401
    assert client.get("/demo/state", headers={**web,"Authorization":"Bearer invalid"}).status_code == 401
    assert client.get("/demo/state", headers={**web,"X-Atlas-Member":"other"}).status_code == 401
    assert client.post("/demo/logout-others", headers=web, json={}).json()["count"] == 1
    assert client.get("/demo/state", headers=old).status_code == 401
    assert client.get("/demo/session", headers=web).json()["id"] == prior["id"]
    assert client.post("/demo/logout", headers=web, json={}).is_success
    assert client.get("/demo/session", headers=web).status_code == 401
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT count(*) FROM members").fetchone()[0] == 1


def test_student_password_is_independent_of_teacher_key(context):
    client, login, _ = context
    _, th = login("Teacher", BOOTSTRAP)
    invite = client.post("/demo/invites", headers=th, json={"project_ids":["research"]}).json()["invite"]
    path = "/demo/login"
    new = {"name":"Student", "invite":invite}
    for invalid in (MASTER, "short"):
        assert client.post(path, json={**new, "key":invalid}).status_code == 422
    password = "student-local-test"
    student = client.post(path, json={**new,"key":password}).json()
    assert student["role"] == "student"
    assert client.post(path, json={"key":password}).status_code == 401
    for invalid in (MASTER, "other-password"):
        assert client.post(path, json={"device":student["device"], "key":invalid}).status_code == 401
    relogin = client.post(path, json={"device":student["device"], "key":password}).json()
    assert relogin["id"] == student["id"]
    assert client.post(path, json={**new,"key":password}).status_code == 401


def test_preferences_are_private_versioned_and_used_in_one_request(context):
    from app.demo_dispatch import _authorized_prompt
    client, login, database = context
    _, teacher = login("Teacher", BOOTSTRAP)
    invite = client.post('/demo/invites', headers=teacher, json={'project_ids':['research']}).json()
    _, student = login('Student',invite['invite'])
    updated = {"style":"actions", "review":True, "version":0}
    assert client.post('/demo/preferences', headers=teacher, json=updated).json()['version'] == 1
    assert client.post('/demo/preferences', headers=teacher, json=updated).status_code == 409
    assert client.post('/demo/preferences', headers=teacher, json=dict(updated,style="custom")).status_code == 422
    assert client.get('/demo/state',headers=student).json()['preferences']['version'] == 0
    with sqlite3.connect(database) as db:
        db.row_factory = sqlite3.Row
        for headers in [teacher,student]:
            owner = client.get('/demo/state',headers=headers).json()['me']['id']
            task = dict(id="p", owner_id=owner, project_id=None, prompt="拟定工作内容", domain="auto",
                        owner_role="teacher" if headers==teacher else "student")
            result = _authorized_prompt(db,task)
            assert ('复核数字' in result) == (headers == teacher)
            assert ('完成条件' in result) == (headers == teacher)
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_old_shared_key_stays_device_bound_on_legacy_student_database(context):
    client, login, database = context
    _, old = login("Teacher", BOOTSTRAP)
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO members VALUES ('prior','prior','student','legacy',0)")
    assert client.post("/demo/login", json={"key":MASTER}).status_code == 409
    assert client.get("/demo/state", headers=old).status_code == 200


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

    assert client.post("/demo/tasks", headers=sh, json={
        "request_id": str(uuid.uuid4()), "project_id": project_a,
        "domain": "admin", "prompt": "替我给导师发邮件并提交申请"
    }).status_code == 403
    pending = client.post("/demo/tasks", headers=sh, json={
        "request_id": str(uuid.uuid4()), "project_id": project_a,
        "domain": "auto", "prompt": "替我给导师发邮件并提交申请"
    }).json()
    scope = client.get("/demo/state", headers=sh).json()
    task = next(task for task in scope["tasks"] if task["id"] == pending["id"])
    assert task["status"] == "draft" and task["briefing"] and task["result"]
    assert client.get("/demo/state", headers=th).json()["tasks"] == []
    assert client.post(f"/demo/tasks/{task['id']}/reply", headers=th, json={"text":"preempt"}).status_code == 404
    assert client.post(f"/demo/tasks/{task['id']}/confirm",headers=sh,json={"remarks":"附说明"}).is_success
    assert client.get("/demo/state",headers=th).json()["tasks"][0]["remarks"]=="附说明"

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

        task = dict(db.execute("SELECT * FROM tasks WHERE owner_id=(SELECT id FROM members WHERE role='student')").fetchone(),owner_role='student')
        prompt = dispatch._authorized_prompt(db, task)
        assert text in prompt and "facts require a source" not in prompt
        assert client.post(f"/demo/rules/{rid}/activate", headers=sh).status_code == 403
        assert client.post(f"/demo/rules/{rid}/activate", headers=th).is_success
        assert "facts require a source" in dispatch._authorized_prompt(db, task)
        newer = client.post("/demo/rules", headers=th,
                            json={"project_id":project_id,"previous":rid,"text":"second version"}).json()["id"]
        assert client.post(f"/demo/rules/{newer}/activate", headers=th).is_success
        assert "second version" in dispatch._authorized_prompt(db, task)
        assert client.post(f"/demo/rules/{rid}/activate", headers=th).is_success
        prompt = dispatch._authorized_prompt(db, task)
        assert "facts require a source" in prompt and "second version" not in prompt
        assert db.execute("SELECT count(*) FROM activations").fetchone()[0] == 3
        assert db.execute("SELECT device_hash FROM members").fetchone()[0] != MASTER


def test_invitation_list_uses_revocable_handles_without_secret(context):
    client, login, _ = context
    _, th = login('Teacher', BOOTSTRAP)
    invite = client.post('/demo/invites', headers=th, json={'project_ids':['research']}).json()
    state = client.get('/demo/state', headers=th)
    assert invite['invite'] not in state.text
    assert state.json()['invitations'][0]['id'] == invite['id']
    assert client.delete('/demo/invites/'+str(invite['id']), headers=th).is_success
    assert client.post('/demo/login', json={'name':'A','key':MASTER,'invite':invite['invite']}).status_code == 401
    assert client.get('/demo/state', headers=th).json()['invitations'] == []


def test_precheck_context_followup_and_source_withdrawal(context):
    from app.demo_dispatch import _authorized_prompt
    client, login, database = context
    _, th = login('Teacher', BOOTSTRAP)
    def join(name):
        invite = client.post('/demo/invites', headers=th, json={'project_ids':['research']}).json()
        return login(name, invite['invite'])[1]
    sh, peer = join('Author'), join('Other')
    report = client.post('/demo/reports',headers=sh,json={
        'project_id':'research', 'title':'r1', 'request_id':str(uuid.uuid4()),
        'progress':'private observation', 'blockers':'', 'plan':'check samples'}).json()['id']
    precheck = dict(project_id='research',domain='weekly',request_id=str(uuid.uuid4()),
                    report_id=report,prompt='请核对进展')
    assert client.post('/demo/tasks',json=precheck,headers=peer).status_code == 404
    t = client.post('/demo/tasks',json=precheck,headers=th).json()['id']
    assert client.get('/demo/state',headers=sh).json()['tasks'] == []
    shared = client.post('/demo/tasks/'+t+'/share',json={'text':'authorized note'},headers=th).json()['id']
    first = client.post('/demo/tasks',json=precheck,headers=sh).json()['id']
    def fetch(headers):
        return client.get('/demo/state',headers=headers).json()['tasks']
    import time
    def complete(task_id):
        for _ in range(100):
            task = next(row for row in fetch(sh) if row['id']==task_id)
            if task['status']=='done':
                return task
            time.sleep(.01)
        pytest.fail('offline task did not finish')
    assert complete(first)['sources'][0]['id']==shared
    follow = dict(precheck,request_id=str(uuid.uuid4()),parent_id=first,prompt='还有什么待核项')
    assert client.post('/demo/tasks',json=dict(follow,report_id=None),headers=peer).status_code==404
    second = client.post('/demo/tasks',json=follow,headers=sh).json()['id']
    assert complete(second)['parent_id']==first
    with sqlite3.connect(database) as db:
        db.row_factory=sqlite3.Row
        row=dict(db.execute('SELECT * FROM tasks WHERE id=?',(second,)).fetchone(),owner_role='student')
        prompt=_authorized_prompt(db,row)
        assert 'private observation' in prompt and 'authorized note' in prompt and '请核对进展' in prompt
    assert client.delete('/demo/shares/'+shared,headers=th).is_success
    assert all(row['unavailable'] and '离线结果' not in row['result'] for row in fetch(sh))
    assert client.post('/demo/tasks',json=dict(follow,request_id=str(uuid.uuid4())),headers=sh).status_code==404
    assert fetch(peer)==[]
