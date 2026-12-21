"""Offline tests for private notes using the demo's actual SQLite schema."""
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.demo_notes import init_notes, register_notes, visible_notes


@pytest.fixture
def notes():
    with closing(sqlite3.connect(":memory:", check_same_thread=False)) as db:
        db.row_factory = sqlite3.Row
        schema = Path(__file__).parents[1] / "app" / "demo.sql"
        db.executescript(schema.read_text(encoding="utf-8"))
        db.executescript("""
            INSERT INTO members VALUES ('a','A','student','a',0), ('b','B','student','b',0),
                                       ('t','T','teacher','t',0);
            INSERT INTO projects VALUES ('p','P'), ('q','Q');
            INSERT INTO membership VALUES ('a','p'), ('b','p');
            INSERT INTO tasks(id,owner_id,project_id,status) VALUES
                ('a1','a','p','done'), ('b1','b','p','done'), ('private','a',NULL,'answered'),
                ('followup','a','p','done'), ('legacy','a','p','done');
            INSERT INTO shares VALUES ('s','p','b1','共享摘要');
            INSERT INTO task_links(task_id,source_ids) VALUES ('a1','["s"]'), ('b1','[]'), ('private','[]');
            INSERT INTO task_links(task_id,parent_id) VALUES ('followup','a1');
        """)
        init_notes(db)
        user = {"id": "a", "role": "student"}

        async def actor():
            return user

        app = FastAPI()
        register_notes(app, actor, lambda: db)
        with TestClient(app) as client:
            yield client, db, user


def payload(**changes):
    return {"title": "实验笔记", "body": "第一行\n    第二行", "project_id": None,
            "source_id": None, "request_id": str(uuid4()), **changes}


def save(client, data):
    response = client.post("/demo/notes", json=data)
    assert response.status_code == 200
    assert set(response.json()) == {"id"}
    return response.json()["id"]


def assert_hidden(client, db, user, nid, version=1):
    assert all(note["id"] != nid for note in visible_notes(db, user))
    for action, data in [
        ("edit", {"title": "修改", "body": "内容", "version": version}),
        ("archive", {"confirm": True, "version": version}),
    ]:
        assert client.post(f"/demo/notes/{nid}/{action}", json=data).status_code == 404


def test_edit_archive_and_create_retries_across_devices(notes):
    client, db, user = notes
    original = payload()
    nid = save(client, original)
    path = f"/demo/notes/{nid}"
    (note,) = visible_notes(db, user)
    assert datetime.fromisoformat(note["updated_at"]).utcoffset() == timedelta(0)
    assert note == {"id": nid, "title": original["title"], "body": original["body"],
                    "project_id": None, "source_id": None, "updated_at": note["updated_at"], "version": 1}
    other = save(client, payload(source_id="private"))
    edit = {"title": "更新", "body": "设备一的内容", "version": 1}
    assert client.post(path + "/edit", json=edit).json() == {"ok": True}
    stale = {**edit, "body": "设备二的内容"}
    assert client.post(path + "/edit", json=stale).status_code == 409
    assert client.post(path + "/archive", json={"confirm": True, "version": 1}).status_code == 409
    assert save(client, original) == nid
    for change in ({"body": edit["body"]}, {"project_id": "p"}, {"source_id": "private"}):
        assert client.post("/demo/notes", json={**original, **change}).status_code == 409
    latest, second = visible_notes(db, user)
    assert latest["id"] == nid and second["id"] == other
    assert latest["body"] == edit["body"] and latest["title"] == edit["title"]
    assert latest["version"] == 2 and latest["updated_at"] >= note["updated_at"]
    assert client.post(path + "/archive", json={"confirm": True, "version": 2}).json() == {"ok": True}
    assert save(client, original) == nid
    init_notes(db)
    assert_hidden(client, db, user, nid, version=3)
    row = db.execute("SELECT archived, version, body FROM notes WHERE id=?", (nid,)).fetchone()
    assert tuple(row) == (1, 3, edit["body"])


def test_task_access_never_grants_access_to_another_members_notes(notes):
    client, db, user = notes
    original = payload(project_id="p", source_id="a1")
    nid = save(client, original)
    personal = payload()
    private_id = save(client, personal)
    user.update(id="b")
    assert_hidden(client, db, user, nid)
    assert_hidden(client, db, user, private_id)
    assert client.post("/demo/notes", json=original).status_code == 404
    assert save(client, personal) != private_id
    user.update(id="t", role="teacher")
    assert visible_notes(db, user) == []
    assert_hidden(client, db, user, nid)
    assert_hidden(client, db, user, private_id)
    assert client.post("/demo/notes", json=payload(source_id="private")).status_code == 404
    teacher_note = save(client, original)
    assert teacher_note != nid
    assert [n["id"] for n in visible_notes(db, user)] == [teacher_note]
    user.update(id="a", role="student")
    assert_hidden(client, db, user, teacher_note)
    assert {n["id"] for n in visible_notes(db, user)} == {nid, private_id}
    with db:
        db.execute("DELETE FROM shares WHERE id='s'")
    assert_hidden(client, db, user, nid)
    user.update(id="t", role="teacher")
    assert_hidden(client, db, user, teacher_note)
    assert client.post("/demo/notes", json=original).status_code == 404


@pytest.mark.parametrize("role", ["pending", "revoked"])
def test_inactive_role_cannot_reuse_personal_note(notes, role):
    client, db, user = notes
    data = payload()
    nid = save(client, data)
    user.update(role=role)
    assert_hidden(client, db, user, nid)
    assert client.post("/demo/notes", json=data).status_code == 403


@pytest.mark.parametrize("source, project, status", [
    ("a1", None, 404), ("private", "p", 404), ("b1", "p", 404), ("missing", "p", 404),
    ("legacy", "p", 404), (None, "q", 403), (None, "unknown", 403),
])
def test_invalid_scope(notes, source, project, status):
    client, db, user = notes
    data = payload(project_id=project, source_id=source)
    assert client.post("/demo/notes", json=data).status_code == status
    assert visible_notes(db, user) == []


@pytest.mark.parametrize("source, change, status", [
    (None, "DELETE FROM membership WHERE member_id='a'", 403),
    ("a1", "DELETE FROM membership WHERE member_id='a'", 403),
    ("a1", "DELETE FROM shares WHERE id='s'", 404),
    ("a1", "UPDATE shares SET project_id='q' WHERE id='s'", 404),
    ("a1", "UPDATE task_links SET unavailable=1 WHERE task_id='a1'", 404),
    ("followup", "UPDATE task_links SET unavailable=1 WHERE task_id='followup'", 404),
    ("a1", "DELETE FROM task_links WHERE task_id='a1'", 404),
    ("a1", "UPDATE tasks SET owner_id='b' WHERE id='a1'", 404),
    ("a1", "UPDATE tasks SET project_id='q' WHERE id='a1'", 404),
])
def test_loss_of_access_hides_content_and_blocks_replay(notes, source, change, status):
    client, db, user = notes
    personal = save(client, payload())
    data = payload(project_id="p", source_id=source)
    nid = save(client, data)
    assert client.post(f"/demo/notes/{nid}/edit",
                       json={"title": "修改", "body": "新内容", "version": 1}).is_success
    with db:
        db.execute(change)
    assert_hidden(client, db, user, nid, version=2)
    assert client.post("/demo/notes", json=data).status_code == status
    assert client.post("/demo/notes", json=payload(project_id="p", source_id=source)).status_code == status
    assert [n["id"] for n in visible_notes(db, user)] == [personal]


def test_quota_counts_all_unarchived_notes_per_owner(notes):
    client, db, user = notes
    data = payload()
    nid = save(client, data)
    with db:
        db.executemany("""INSERT INTO notes(id, owner_id, title, body, request_id, request_hash, updated_at)
                          VALUES (?, 'a', '标题', '内容', ?, 'hash', '2026-01-01T00:00:00+00:00')""",
                       [(str(i), str(uuid4())) for i in range(98)])
    save(client, payload(project_id="p", source_id="a1"))
    assert len(visible_notes(db, user)) == 100
    with db:
        db.execute("DELETE FROM shares")
    assert len(visible_notes(db, user)) == 99
    assert save(client, data) == nid
    blocked = client.post("/demo/notes", json=payload())
    assert blocked.status_code == 429
    assert "100" in blocked.json()["detail"] and "归档" in blocked.json()["detail"]
    user.update(id="b")
    save(client, payload())
    user.update(id="a")
    assert client.post(f"/demo/notes/{nid}/archive", json={"confirm": True, "version": 1}).is_success
    save(client, payload())


def test_validate_content_scope_and_confirmation(notes):
    client, db, user = notes
    for fields in ({"title": " \t"}, {"body": "　"}, {"title": "标" * 121}, {"body": "文" * 8001},
                   {"request_id": "invalid"}, {"owner_id": "b"}, {"source_id": ""}):
        assert client.post("/demo/notes", json=payload(**fields)).status_code == 422
    nid = save(client, payload(title="标" * 120, body="文" * 8000))
    path = f"/demo/notes/{nid}"
    for fields in ({"version": True}, {"version": 0}, {"version": "1"}, {"body": " "},
                   {"title": ""}, {"source_id": "private"}, {"project_id": "p"}):
        edit = {"title": "标题", "body": "正文", "version": 1, **fields}
        assert client.post(path + "/edit", json=edit).status_code == 422
    for fields in ({"confirm": False}, {"confirm": 1}, {"confirm": "true"}, {"version": True}):
        data = {"confirm": True, "version": 1, **fields}
        assert client.post(path + "/archive", json=data).status_code == 422
    assert visible_notes(db, user)[0]["version"] == 1
