"""Offline account routes with the real demo schema and password verifier."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import secrets
import sqlite3
from threading import Event
import time

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
import pytest

from app import demo_accounts as accounts


MASTER = "offline-teacher"
PASSWORD = "offline-personal"
NEW_PASSWORD = "offline-replacement"
LOGIN = "/demo/login"
RESET = "/demo/account/reset"
USERNAME = "/demo/account/username"


def auth(result):
    return {"Authorization": "Bearer " + result["token"]}


@pytest.fixture
def context():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript(Path(accounts.__file__).with_name("demo.sql").read_text(encoding="utf-8"))
    accounts.init_accounts(db)
    app = FastAPI()

    async def actor(authorization: str = Header(default="")):
        row = db.execute("""SELECT m.* FROM members m JOIN sessions s ON m.id=s.member_id
                            WHERE s.hash=? AND s.expires>? AND m.role!='revoked'""",
                         (accounts.digest(authorization.removeprefix("Bearer ")), time.time())).fetchone()
        if not row:
            raise HTTPException(401)
        return row

    async def teacher(user=Depends(actor)):
        if user["role"] != "teacher":
            raise HTTPException(403)
        return user

    accounts.register_accounts(app, actor, teacher, lambda: db, lambda: (accounts.digest(MASTER), "mock"))
    try:
        with TestClient(app) as client:
            teacher_login = client.post(LOGIN, json={"key": MASTER}).json()
            yield client, db, teacher_login
    finally:
        db.close()


def invitation(db):
    value = secrets.token_urlsafe(24)
    with db:
        db.execute("""INSERT INTO invites VALUES (?,'student','["research"]',?)""",
                   (accounts.digest(value), int(time.time()) + 1800))
        db.execute("INSERT INTO invite_handles(invite_hash) VALUES (?)", (accounts.digest(value),))
    return value


def join(client, db, name="小林"):
    response = client.post(LOGIN, json={"invite": invitation(db), "name": name, "key": PASSWORD})
    assert response.status_code == 200
    return response.json()


def issue(client, teacher, uid):
    response = client.post(f"/demo/members/{uid}/reset-code", headers=auth(teacher), json={})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert time.time() < response.json()["expires"] <= time.time() + 900
    return response.json()["code"]


def test_cross_device_and_registration_conflict_preserves_invitation(context):
    client, db, teacher = context
    student = join(client, db, "Lin")
    assert accounts.account_name(db, student["id"]) == "Lin"
    assert accounts.account_name(db, teacher["id"]) is None
    web = client.post(LOGIN, json={"username": " ＬＩＮ ", "key": PASSWORD}, headers={"X-Atlas-Web": "1"})
    assert web.json() == {"id": student["id"], "name": "Lin", "role": "student", "username": "Lin"}
    assert "HttpOnly" in web.headers["set-cookie"] and "SameSite=strict" in web.headers["set-cookie"]
    assert web.headers["cache-control"] == "no-store"
    payload = {"invite": invitation(db), "name": "Lin", "key": PASSWORD}
    assert client.post(LOGIN, json=payload).status_code == 409
    assert db.execute("SELECT count(*) FROM invite_handles").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM members").fetchone()[0] == 2
    other = client.post(LOGIN, json={**payload, "username": "lin-2"}).json()
    assert other["name"] == "Lin" and other["id"] != student["id"]
    assert client.post(LOGIN, json=payload).status_code == 401
    assert client.post(LOGIN, json={"key": MASTER}).json()["id"] == teacher["id"]
    assert client.post(LOGIN, json={"username": "Lin", "key": MASTER}).status_code == 401


def test_legacy_device_claims_username_without_changing_identity(context):
    client, db, teacher = context
    student = join(client, db)
    with db:
        db.execute("DELETE FROM student_accounts")
    accounts.init_accounts(db)
    login = client.post(LOGIN, json={"device": student["device"], "key": PASSWORD}).json()
    assert login["id"] == student["id"] and login["username"] is None
    payload = {"username": "lin"}
    assert client.post(USERNAME, headers=auth(teacher), json=payload).status_code == 403
    assert client.post(USERNAME, headers=auth(login), json=payload).json() == payload
    assert client.post(USERNAME, headers=auth(login), json={"username": "someone"}).status_code == 409
    assert client.post(LOGIN, json={**payload, "key": PASSWORD}).json()["id"] == student["id"]
    assert client.post(LOGIN, json={"device": student["device"], "key": PASSWORD}).json()["id"] == student["id"]


def test_reset_is_identity_bound_one_time_and_preserves_history(context):
    client, db, teacher = context
    student = join(client, db)
    uid = student["id"]
    peer = join(client, db, "同学")
    assert client.post(LOGIN, json={"username": "小林", "key": PASSWORD}).is_success
    with db:
        db.execute("INSERT INTO tasks(id,owner_id,prompt) VALUES ('past',?,'history')", (uid,))
    assert client.post(f"/demo/members/{uid}/reset-code", headers=auth(peer)).status_code == 403
    teacher_id = teacher["id"]
    assert client.post(f"/demo/members/{teacher_id}/reset-code", headers=auth(teacher)).status_code == 404
    old = issue(client, teacher, uid)
    code = issue(client, teacher, uid)
    assert db.execute("SELECT count(*) FROM student_resets").fetchone()[0] == 1
    stored = db.execute("SELECT code_hash FROM student_resets").fetchone()[0]
    assert stored == accounts.digest(code.replace("-", ""))
    payload = dict(username="小林", code=code, key=NEW_PASSWORD)
    for change in (dict(username="同学"), dict(code=old)):
        response = client.post(RESET, json={**payload, **change})
        assert response.status_code == 401
        assert all(value not in response.text for value in (code, old, NEW_PASSWORD))
    for invalid in (MASTER, "short"):
        assert client.post(RESET, json={**payload, "key": invalid}).status_code == 422
    assert db.execute("SELECT count(*) FROM sessions WHERE member_id=?", (uid,)).fetchone()[0] == 2
    assert client.post(RESET, json=payload).json() == {"username": "小林"}
    assert client.post(RESET, json=payload).status_code == 401
    assert {r[0] for r in db.execute("SELECT member_id FROM sessions")} == {peer["id"], teacher_id}
    assert db.execute("SELECT owner_id FROM tasks WHERE id='past'").fetchone()[0] == uid
    assert db.execute("SELECT project_id FROM membership WHERE member_id=?", (uid,)).fetchone()[0] == "research"
    for identity in ({"username": "小林"}, {"device": student["device"]}):
        assert client.post(LOGIN, json={**identity, "key": PASSWORD}).status_code == 401
        assert client.post(LOGIN, json={**identity, "key": NEW_PASSWORD}).json()["id"] == uid


def test_legacy_reset_can_claim_unique_username_and_rejects_expired_or_revoked(context):
    client, db, teacher = context
    join(client, db)
    uid = join(client, db, "旧账号")["id"]
    with db:
        db.execute("DELETE FROM student_accounts WHERE member_id=?", (uid,))
    payload = dict(username="旧账号", code=issue(client, teacher, uid), key=NEW_PASSWORD)
    with db:
        db.execute("UPDATE student_resets SET expires=0")
    assert client.post(RESET, json=payload).status_code == 401
    payload["code"] = issue(client, teacher, uid)
    assert client.post(RESET, json={**payload, "username": "小林"}).status_code == 409
    assert client.post(RESET, json=payload).is_success
    assert accounts.account_name(db, uid) == "旧账号"
    payload["code"] = issue(client, teacher, uid)
    with db:
        db.execute("UPDATE members SET role='revoked' WHERE id=?", (uid,))
    assert client.post(RESET, json=payload).status_code == 401
    assert client.post(f"/demo/members/{uid}/reset-code", headers=auth(teacher)).status_code == 404
    assert client.post(LOGIN, json={"username": "旧账号", "key": NEW_PASSWORD}).status_code == 401


def test_rate_limit_and_generic_login_errors(context):
    client, db, teacher = context
    join(client, db)
    wrong = client.post(LOGIN, json={"username": "小林", "key": "incorrect"})
    unknown = client.post(LOGIN, json={"username": "unknown", "key": "incorrect"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()
    for _ in range(10):
        assert client.post(LOGIN, json={"key": "incorrect"}).status_code == 401
    limited = client.post(LOGIN, json={"key": "incorrect"})
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
    assert client.post(LOGIN, json={"username": "小林", "key": PASSWORD}).is_success


def test_inflight_old_password_cannot_create_a_session_after_reset(context, monkeypatch):
    client, db, teacher = context
    uid = join(client, db)["id"]
    code = issue(client, teacher, uid)
    started, resume = Event(), Event()
    scrypt = accounts.hashlib.scrypt

    def delayed(password, **kwargs):
        if password == PASSWORD.encode():
            started.set()
            assert resume.wait(10)
        return scrypt(password, **kwargs)

    monkeypatch.setattr(accounts.hashlib, "scrypt", delayed)
    with ThreadPoolExecutor(max_workers=1) as executor:
        login = executor.submit(client.post, LOGIN, json={"username": "小林", "key": PASSWORD})
        try:
            assert started.wait(5)
            assert client.post(RESET, json=dict(username="小林", code=code, key=NEW_PASSWORD)).is_success
        finally:
            resume.set()
        assert login.result().status_code == 401
    assert not db.execute("SELECT 1 FROM sessions WHERE member_id=?", (uid,)).fetchone()
