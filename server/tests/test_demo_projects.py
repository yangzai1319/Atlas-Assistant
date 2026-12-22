"""Offline tests for the shared demo gateway. No runner, notifications or network."""
import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import demo_projects as projects
from app.demo_meetings import init_meetings
from app.demo_plans import init_plans
from app.demo_reports import init_reports


@pytest.fixture
def workspace(monkeypatch):
    clock = [datetime(2026, 5, 10, 15, 59, tzinfo=timezone.utc)]
    monkeypatch.setattr(projects, "_now", lambda: clock[0])
    with closing(sqlite3.connect(":memory:", check_same_thread=False)) as db:
        db.row_factory = sqlite3.Row
        db.executescript((Path(__file__).parents[1] / "app" / "demo.sql").read_text(encoding="utf-8"))
        init_reports(db)
        init_plans(db)
        init_meetings(db)
        projects.init_projects(db)
        with db:
            db.execute("INSERT INTO projects VALUES ('other','另一课题')")
            for uid, role in [("t", "teacher"), ("a", "student"), ("b", "student"),
                              ("c", "student"), ("pending", "pending")]:
                db.execute("INSERT INTO members VALUES (?,?,?,?,0)", (uid, "名字" + uid, role, uid))
            db.executemany("INSERT INTO membership VALUES (?,?)",
                           [("a", "research"), ("b", "research"), ("c", "other")])
        user = {"id": "t", "role": "teacher"}

        async def actor():
            return user

        async def teacher():
            if user["role"] != "teacher":
                raise HTTPException(403)
            return user

        app = FastAPI()
        projects.register_projects(app, actor, teacher, lambda: db)
        with TestClient(app) as client:
            yield db, client, user, clock


def payload(**fields):
    return {"request_id": str(uuid4()), "project_id": "research", "title": "目标一", "kind": "goal", **fields}


def create(client, **fields):
    result = client.post("/demo/research", json=payload(**fields))
    assert result.status_code == 200, result.text
    return result.json()["id"]


def update(client, rid, version, status, note="补充记录", **fields):
    return client.post(f"/demo/research/{rid}/update",
                       json=dict(version=version, status=status, note=note, **fields))


def kinds(db, user):
    return {a["kind"] for a in projects.project_state(db, user)["reminders"]}


def meeting(db, stamp, reports=None):
    with db:
        db.execute("""INSERT INTO tasks(id,owner_id,project_id,status,created_at)
                      VALUES ('group-secret','t','research','done',?)""", (stamp.isoformat(),))
        db.execute("INSERT INTO task_links(task_id) VALUES ('group-secret')")
        db.execute("INSERT INTO meetings VALUES ('group-secret',?)", (json.dumps(reports or []),))


def report(db, rid, owner, stamp, blockers="", status="submitted"):
    with db:
        db.execute("""INSERT INTO reports(id,request_id,project_id,owner_id,title,progress,blockers,
                      plan,version,status,created_at) VALUES (?,?,'research',?,'标题','进展',?,'计划',1,?,?)""",
                   (rid, rid, owner, blockers, status, stamp.isoformat()))


def test_private_records_public_redaction_and_live_membership(workspace):
    db, client, user, clock = workspace
    meeting(db, clock[0])
    public = create(client, kind="decision", title="公开决定", public=True, meeting_id="group-secret")
    public_milestone = create(client, kind="milestone", title="公开里程碑", due="2026-05-20", public=True)
    assert update(client, public_milestone, 1, "blocked", "教师内部跟进").status_code == 200
    create(client, kind="decision", title="内部决定")
    create(client, project_id="other", title="另一课题目标", public=True)
    create(client, kind="commitment", owner_id="b", title="乙的私有承诺", due="2026-05-01")
    user.update(id="a", role="student")
    own = create(client, kind="experiment", title="甲的实验", body="原始观察")
    create(client, kind="finding", title="甲的发现")
    state = projects.project_state(db, user)
    assert len(state["items"]) == 4 and len(state["weekly"]) == 1
    shared = next(item for item in state["items"] if item["id"] == public)
    assert shared["owner_id"] is shared["owner_name"] is shared["meeting_id"] is None
    shared_milestone = next(item for item in state["items"] if item["id"] == public_milestone)
    assert shared_milestone["history"] == []
    assert "overdue" not in kinds(db, user)
    docs = projects.project_documents(db, user, "")
    assert len(docs) == 4
    assert set(docs[0]) == {"id", "title", "body", "updated_at", "owner_id", "project_id", "version"}
    assert next(doc for doc in docs if doc["id"] == public_milestone)["version"] == 2
    assert next(doc for doc in docs if doc["id"] == own)["owner_id"] == "a"
    assert projects.project_documents(db, user, "other") == []
    for secret in ["名字b", "名字t", "内部决定", "教师内部跟进", "group-secret", "另一课题目标", "乙的私有承诺"]:
        assert secret not in json.dumps([state, docs], ensure_ascii=False)
    user.update(id="b")
    assert all(doc["id"] != own for doc in projects.project_documents(db, user, None))
    with db:
        db.execute("DELETE FROM membership WHERE member_id='b'")
    assert projects.project_documents(db, user, "") == []


def test_meeting_picker_and_write_share_scope(workspace):
    db, client, user, clock = workspace
    meeting(db, clock[0])
    assert projects.project_state(db, user)["meetings"] == [
        dict(id="group-secret", project_id="research", created_at=clock[0].isoformat())
    ]
    data = payload(kind="decision", meeting_id="group-secret", public=True)
    create(client, **data)
    assert projects.project_state(db, user)["items"][0]["meeting_id"] == "group-secret"
    user.update(id="a", role="student")
    assert projects.project_state(db, user)["meetings"] == []
    assert client.post("/demo/research", json=data).status_code == 403
    user.update(id="t", role="teacher")
    for status, unavailable, owner in [("queued", 0, "t"), ("failed", 0, "t"),
                                        ("done", 1, "t"), ("done", 0, "a")]:
        with db:
            db.execute("UPDATE tasks SET status=?,owner_id=?", (status, owner))
            db.execute("UPDATE task_links SET unavailable=?", (unavailable,))
        assert projects.project_state(db, user)["meetings"] == []
        assert client.post("/demo/research", json=payload(
            kind="decision", meeting_id="group-secret")).status_code == 404


def test_report_window_rolling_blockers_and_meeting(workspace):
    db, _, user, clock = workspace
    report(db, "r1", "a", clock[0] - timedelta(days=8), "旧版", "superseded")
    report(db, "r2", "a", clock[0] - timedelta(days=7), "缺材料", "accepted")
    report(db, "r3", "b", clock[0] - timedelta(days=7, seconds=1), "无")
    assert "persistent" not in kinds(db, user)
    state = projects.project_state(db, user)
    assert next(w for w in state["weekly"] if w["project_id"] == "research")["submitted"] == 1
    assert {"meeting", "missing"} <= kinds(db, user)
    report(db, "r4", "a", clock[0], "仍缺材料", "revise")
    assert "persistent" in kinds(db, user)
    meeting(db, clock[0], ["r4"])
    assert "meeting" not in kinds(db, user)
    user.update(id="a", role="student")
    assert kinds(db, user) == {"persistent", "revise"}
    user.update(id="b")
    assert kinds(db, user) == {"missing"}
    report(db, "r5", "a", clock[0], "暂无。")
    user.update(id="t", role="teacher")
    assert "persistent" not in kinds(db, user)
    assert "meeting" in kinds(db, user)
    with db:
        db.execute("DELETE FROM membership WHERE member_id='a'")
    assert "meeting" not in kinds(db, user)
    assert "名字a" not in str(projects.project_state(db, user))


async def test_local_day_personal_plans_acknowledge_and_clear(workspace):
    db, client, user, clock = workspace
    with db:
        db.execute("""INSERT INTO plans(id,owner_id,title,due,created_at,request_id,request_hash)
                      VALUES ('p','a','个人安排','2026-05-10',?,'p','p')""", (clock[0].isoformat(),))
    assert "个人安排" not in str(projects.project_state(db, user))
    user.update(id="a", role="student")
    state = projects.project_state(db, user)
    reminder = next(r for r in state["reminders"] if r["kind"] == "today")
    assert reminder["page"] == "plans" and reminder["project_id"] is None
    body = {"id": reminder["id"], "acknowledged": True}
    path = "/demo/research/reminders"
    user.update(id="b")
    assert client.post(path, json=body).status_code == 404
    user.update(id="a")
    assert client.post(path, json=body).status_code == 200
    changes = db.total_changes
    assert client.post(path, json=body).status_code == 200
    assert db.total_changes == changes
    await projects._scan(db)
    assert any(r["acknowledged"] for r in projects.project_state(db, user)["reminders"])
    assert client.post(path, json={**body, "acknowledged": False}).status_code == 200
    assert not any(r["acknowledged"] for r in projects.project_state(db, user)["reminders"])
    assert client.post(path, json=body).status_code == 200
    clock[0] += timedelta(minutes=1)
    assert "overdue" in kinds(db, user)
    assert not any(r["acknowledged"] for r in projects.project_state(db, user)["reminders"])
    assert client.post(path, json=body).status_code == 404
    with db:
        db.execute("UPDATE plans SET done=1")
    assert kinds(db, user) == {"missing"}
    with db:
        db.execute("UPDATE plans SET done=0,archived=1")
    assert kinds(db, user) == {"missing"}


async def test_watch_is_local_read_refresh_is_pure_and_no_event_storm(workspace):
    db, client, user, clock = workspace
    watcher = asyncio.create_task(projects.watch_projects(db))
    try:
        for _ in range(8):
            await asyncio.sleep(0)
        assert not watcher.done()
        assert db.execute("SELECT count(*) FROM research_reminders").fetchone()[0] > 0
    finally:
        watcher.cancel()
        with pytest.raises(asyncio.CancelledError):
            await watcher
    assert not db.in_transaction
    changes = db.total_changes
    assert "stale" not in kinds(db, user)
    await projects._scan(db)
    projects.project_state(db, user)
    projects.project_documents(db, user, "")
    assert db.total_changes == changes
    clock[0] += timedelta(days=7)
    assert "stale" in kinds(db, user)
    await projects._scan(db)
    rid = create(client, kind="milestone", due="2026-05-17", public=True)
    state = projects.project_state(db, user)
    assert {r["project_id"] for r in state["reminders"] if r["kind"] == "stale"} == {"other"}
    assert "today" in kinds(db, user)
    assert update(client, rid, 1, "done", "已复核").status_code == 200
    assert "today" not in kinds(db, user)
    user.update(id="a", role="student")
    assert update(client, rid, 2, "open").status_code == 404
    assert kinds(db, user) == {"missing"}
    with db:
        db.execute("UPDATE members SET role='revoked' WHERE id='a'")
    await projects._scan(db)
    assert db.execute("SELECT count(*) FROM research_reminders WHERE member_id='a'").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM shares").fetchone()[0] == 0
    assert projects.project_state(db, user)["items"] == []
    user.update(id="t", role="teacher")
    assert len(projects.project_documents(db, user, "research")) == 1
    assert len(projects.project_documents(db, user, None)) == 1
    with db:
        db.execute("UPDATE members SET role='revoked' WHERE id='t'")
    assert projects.project_documents(db, user, None) == []
    assert projects.project_state(db, user)["weekly"] == []


def test_invalid_scope_kind_meeting_and_idempotency(workspace):
    db, client, user, clock = workspace
    meeting(db, clock[0])
    data = payload(kind="commitment", owner_id="a", due="2026-05-10", meeting_id="group-secret")
    first = create(client, **data)
    changes = db.total_changes
    assert create(client, **data) == first and db.total_changes == changes
    assert client.post("/demo/research", json={**data, "title": "冲突"}).status_code == 409
    for fields in [dict(kind="milestone"), dict(kind="commitment", due="2026-05-01"),
                   dict(kind="goal", owner_id="c"), dict(kind="milestone", due="2026-02-30"),
                   dict(kind="commitment", owner_id="a", due="2026-05-01", public=True),
                   dict(kind="decision", project_id="other", meeting_id="group-secret"),
                   dict(kind="decision", meeting_id="fake"), dict(title="   "), dict(status="done")]:
        assert client.post("/demo/research", json=payload(**fields)).status_code in (403, 404, 422)
    user.update(id="a", role="student")
    for fields in [dict(kind="decision"), dict(kind="goal"), dict(kind="commitment", owner_id="b"),
                   dict(kind="experiment", owner_id="b"), dict(kind="finding", public=True),
                   dict(kind="experiment", project_id="other"), dict(kind="finding", meeting_id="group-secret")]:
        assert client.post("/demo/research", json=payload(**fields)).status_code == 403
    user.update(id="pending", role="pending")
    assert client.post("/demo/research", json=payload(kind="experiment")).status_code == 403
    assert db.execute("SELECT count(*) FROM research_items").fetchone()[0] == 1


def test_commitment_delivery_review_reopen_history_and_stale_edits(workspace):
    db, client, user, _ = workspace
    rid = create(client, kind="commitment", owner_id="a", due="2026-05-09")
    assert update(client, rid, 1, "done").status_code == 409
    user.update(id="b", role="student")
    assert update(client, rid, 1, "reported").status_code == 404
    user.update(id="a")
    assert "overdue" in kinds(db, user)
    assert update(client, rid, 1, "done").status_code == 403
    assert update(client, rid, 1, "open", due="2026-09-01").status_code == 403
    assert update(client, rid, 1, "blocked", "样品待到货").status_code == 200
    assert update(client, rid, 1, "reported").status_code == 409
    assert "blocked" in kinds(db, user)
    assert update(client, rid, 2, "reported", "  ").status_code == 422
    assert update(client, rid, 2, "reported", "交付第一版").status_code == 200
    assert "overdue" not in kinds(db, user)
    assert update(client, rid, 3, "open").status_code == 403
    user.update(id="t", role="teacher")
    assert "review" in kinds(db, user)
    assert update(client, rid, 3, "open", "补做对照", due="2026-05-11").status_code == 200
    user.update(id="a", role="student")
    assert "soon" in kinds(db, user)
    assert update(client, rid, 4, "reported", "补齐对照").status_code == 200
    user.update(id="t", role="teacher")
    assert update(client, rid, 5, "done", "已验收").status_code == 200
    assert "review" not in kinds(db, user)
    projects.init_projects(db)
    user.update(id="a", role="student")
    item = projects.project_state(db, user)["items"][0]
    assert item["status"] == "done" and item["version"] == 6
    assert [h["version"] for h in item["history"]] == [5, 3, 2]
    doc = projects.project_documents(db, user, "research")[0]
    assert doc["version"] == 6 and "补齐对照" in doc["body"]
    for private_note in ("补做对照", "已验收"):
        assert private_note not in str((item, doc))
    assert update(client, rid, 6, "open").status_code == 403
    user.update(id="t", role="teacher")
    assert "已验收" in projects.project_documents(db, user, "research")[0]["body"]
    assert update(client, rid, 6, "blocked").status_code == 409
    assert update(client, rid, 6, "open", "重开", due="2026-05-15").status_code == 200
    user.update(id="a", role="student")
    assert update(client, rid, 7, "reported", "第二次交付").status_code == 200
    user.update(id="t", role="teacher")
    assert update(client, rid, 8, "reported", "调整日期", due="2026-05-18").status_code == 200
    assert "review" in kinds(db, user)
    assert update(client, rid, 9, "done", "核对通过").status_code == 200
    user.update(id="a", role="student")
    assert projects.project_state(db, user)["items"][0]["due"] == "2026-05-18"
    with db:
        db.execute("DELETE FROM membership WHERE member_id='a'")
    assert update(client, rid, 6, "reported").status_code == 404
    assert projects.project_documents(db, user, "") == []
