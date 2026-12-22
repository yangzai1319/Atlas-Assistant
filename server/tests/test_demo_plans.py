from uuid import uuid4
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.demo_plans import init_plans, register_plans, visible_plans


@pytest.fixture
def plans():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE members(id TEXT PRIMARY KEY, role TEXT);
        CREATE TABLE projects(id TEXT PRIMARY KEY);
        CREATE TABLE membership(member_id TEXT, project_id TEXT);
        CREATE TABLE tasks(id TEXT PRIMARY KEY, owner_id TEXT, project_id TEXT);
        CREATE TABLE task_links(task_id TEXT PRIMARY KEY, unavailable INTEGER);
        CREATE TABLE task_routes(task_id TEXT PRIMARY KEY, private INTEGER);
        INSERT INTO members VALUES ('a','student'),('b','student'),('t','teacher');
        INSERT INTO projects VALUES ('p'), ('q');
        INSERT INTO membership VALUES ('a','p'), ('b','p');
        INSERT INTO tasks VALUES ('a1','a','p'), ('b1','b','p'), ('private','a',NULL),
                                 ('other','a','q'), ('old','a','p'), ('removed','a','p');
        INSERT INTO task_links SELECT id, id='removed' FROM tasks WHERE id!='old';
        ALTER TABLE tasks ADD COLUMN status TEXT DEFAULT 'done';
    """)
    init_plans(db)
    user = {"id": "a", "role": "student"}

    async def actor():
        return user

    app = FastAPI()
    register_plans(app, actor, lambda: db)
    with TestClient(app) as client:
        yield client, db, user
    db.close()


def payload(**fields):
    return {"title": " 整理实验结果 ", "due": "", "project_id": "p", "request_id": str(uuid4()), **fields}


def test_private_lifecycle_and_replay(plans):
    client, db, user = plans
    body = payload(project_id=None)
    pid = client.post("/demo/plans", json=body).json()["id"]
    path = f"/demo/plans/{pid}"
    (plan,) = visible_plans(db, user)
    assert set(plan) == {"id", "title", "due", "done", "project_id", "source_id", "created_at"}
    assert plan["title"] == "整理实验结果" and plan["due"] == "" and plan["done"] is False
    assert plan["project_id"] is None and plan["source_id"] is None
    edit = {"title": "复查", "due": "2028-02-29"}
    assert client.post(path + "/edit", json=edit).status_code == 200
    assert client.post("/demo/plans", json=body).json() == {"id": pid}
    assert client.post("/demo/plans", json={**body, **edit}).status_code == 409
    for done in (True, True, False):
        assert client.post(path + "/done", json={"done": done}).status_code == 200
        (plan,) = visible_plans(db, user)
        assert plan["done"] is done and plan["title"] == "复查" and plan["due"] == "2028-02-29"
    assert client.post(path + "/edit", json={**edit, "due": ""}).status_code == 200
    for invalid in ({}, {"confirm": False}, {"confirm": 1}):
        assert client.post(path + "/archive", json=invalid).status_code == 422
    assert visible_plans(db, user)[0]["due"] == ""
    assert client.post(path + "/archive", json={"confirm": True}).status_code == 200
    assert client.post(path + "/done", json={"done": True}).status_code == 404
    assert client.post("/demo/plans", json=body).json() == {"id": pid}
    init_plans(db)
    assert visible_plans(db, user) == []
    assert db.execute("SELECT archived FROM plans").fetchone()[0] == 1


@pytest.mark.parametrize("fields", [
    {"title": " \t　"}, {"title": "a" * 201}, {"due": "2025-02-29"}, {"due": "20260101"},
    {"due": "2026-1-1"}, {"due": " "}, {"due": None}, {"request_id": "bad"}, {"owner_id": "b"},
])
def test_bad_input(plans, fields):
    client, db, user = plans
    assert client.post("/demo/plans", json=payload(**fields)).status_code == 422
    assert not visible_plans(db, user)


def assert_hidden(client, db, user, pid):
    assert pid not in [row["id"] for row in visible_plans(db, user)]
    for action, body in [
        ("edit", {"title": "更改", "due": ""}), ("done", {"done": True}), ("archive", {"confirm": True})
    ]:
        assert client.post(f"/demo/plans/{pid}/{action}", json=body).status_code == 404


def test_owner_only_even_for_teacher_and_shared_task(plans):
    client, db, user = plans
    body = payload(source_id="a1")
    first = client.post("/demo/plans", json=body).json()["id"]
    user.update(id="b")
    assert_hidden(client, db, user, first)
    assert client.post("/demo/plans", json=body).status_code == 404
    user.update(id="t", role="teacher")
    assert_hidden(client, db, user, first)
    second = client.post("/demo/plans", json=body).json()["id"]
    assert second != first and visible_plans(db, user)[0]["source_id"] == "a1"
    assert client.post("/demo/plans", json=payload(project_id=None, source_id="private")).status_code == 404
    assert client.post("/demo/plans", json=payload(project_id="missing")).status_code == 403
    user.update(id="a", role="student")
    assert_hidden(client, db, user, second)
    assert client.post("/demo/plans", json=payload(project_id=None, source_id="private")).status_code == 200


@pytest.mark.parametrize("source", ["other", "private", "b1", "missing", "old", "removed"])
def test_invalid_source(plans, source):
    client, db, user = plans
    assert client.post("/demo/plans", json=payload(source_id=source)).status_code == 404
    assert not visible_plans(db, user)


@pytest.mark.parametrize("change, status", [
    ("DELETE FROM membership WHERE member_id='a'", 403),
    ("UPDATE task_links SET unavailable=1 WHERE task_id='a1'", 404),
    ("DELETE FROM task_links WHERE task_id='a1'", 404),
    ("UPDATE tasks SET owner_id='b' WHERE id='a1'", 404),
    ("UPDATE tasks SET project_id='q' WHERE id='a1'", 404),
])
def test_revocation_applies_to_list_writes_and_replay(plans, change, status):
    client, db, user = plans
    personal = client.post("/demo/plans", json=payload(project_id=None)).json()["id"]
    body = payload(source_id="a1")
    pid = client.post("/demo/plans", json=body).json()["id"]
    with db:
        db.execute(change)
    assert_hidden(client, db, user, pid)
    assert client.post("/demo/plans", json=body).status_code == status
    assert client.post("/demo/plans", json=payload(source_id="a1")).status_code == status
    assert [row["id"] for row in visible_plans(db, user)] == [personal]


@pytest.mark.parametrize("done", [False, True])
def test_restore_from_another_client_preserves_plan(plans, done):
    client, db, user = plans
    body = payload(source_id="a1", due="2028-02-29")
    pid = client.post("/demo/plans", json=body).json()["id"]
    path = f"/demo/plans/{pid}"
    assert client.post(path + "/done", json={"done": done}).status_code == 200
    (original,) = visible_plans(db, user)
    assert visible_plans(db, user, archived=True) == []
    assert client.post(path + "/restore", json={}).status_code == 404
    assert client.post(path + "/archive", json={"confirm": True}).status_code == 200
    assert_hidden(client, db, user, pid)
    personal = client.post("/demo/plans", json=payload(project_id=None)).json()["id"]

    with TestClient(client.app) as second:
        assert visible_plans(db, dict(user), archived=True) == [original]
        assert [p["id"] for p in visible_plans(db, user)] == [personal]
        assert second.post(path + "/restore", json={}).json() == {"ok": True}
    assert visible_plans(db, user, archived=True) == []
    assert visible_plans(db, user)[1] == original
    assert client.post(path + "/restore", json={}).status_code == 404
    assert client.post("/demo/plans", json=body).json() == {"id": pid}


@pytest.mark.parametrize("change", [
    "DELETE FROM membership WHERE member_id='a'",
    "UPDATE task_links SET unavailable=1 WHERE task_id='a1'",
    "DELETE FROM task_links WHERE task_id='a1'",
    "UPDATE tasks SET owner_id='b' WHERE id='a1'",
    "UPDATE tasks SET project_id='q' WHERE id='a1'",
])
def test_archive_visibility_and_restore_recheck_access(plans, change):
    client, db, user = plans
    pid = client.post("/demo/plans", json=payload(source_id="a1")).json()["id"]
    path = f"/demo/plans/{pid}"
    assert client.post(path + "/archive", json={"confirm": True}).status_code == 200
    assert visible_plans(db, user, archived=True)[0]["id"] == pid
    with db:
        db.execute(change)
    assert visible_plans(db, user, archived=True) == []
    assert client.post(path + "/restore", json={}).status_code == 404
    assert db.execute("SELECT archived FROM plans WHERE id=?", (pid,)).fetchone()[0] == 1


def test_archive_is_private_even_when_source_is_shared_with_teacher(plans):
    client, db, user = plans
    students = {"id": "a", "role": "student"}, {"id": "b", "role": "student"}
    teacher = {"id": "t", "role": "teacher"}
    for owner, others in [(students[0], (students[1], teacher)), (teacher, students)]:
        user.update(owner)
        pid = client.post("/demo/plans", json=payload(source_id="a1")).json()["id"]
        path = f"/demo/plans/{pid}"
        assert client.post(path + "/archive", json={"confirm": True}).status_code == 200
        for other in others:
            user.update(other)
            assert visible_plans(db, user, archived=True) == []
            assert client.post(path + "/restore", json={}).status_code == 404
        user.update(owner)
        assert visible_plans(db, user, archived=True)[0]["id"] == pid
        assert client.post(path + "/restore", json={}).status_code == 200
