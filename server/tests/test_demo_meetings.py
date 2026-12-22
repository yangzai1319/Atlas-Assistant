"""Offline group meeting queue and material authorization checks."""
from contextlib import closing
from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.demo_meetings import init_meetings, meeting_context, meeting_sources, register_meetings
from app.demo_reports import init_reports


def _queued_task(db):
    return dict(db.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone())


@pytest.fixture
def meetings():
    with closing(sqlite3.connect(":memory:", check_same_thread=False)) as db:
        db.row_factory = sqlite3.Row
        db.executescript((Path(__file__).parents[1] / "app" / "demo.sql").read_text(encoding="utf-8"))
        init_reports(db)
        init_meetings(db)
        with db:
            db.execute("INSERT INTO projects VALUES ('other','另一课题')")
            db.execute("INSERT INTO members VALUES ('t','教师','teacher','t',0)")
            for i in range(1, 9):
                uid = f"s{i}"
                db.execute("INSERT INTO members VALUES (?,?,'student',?,0)", (uid, f"学生{i}", uid))
                db.execute("INSERT INTO membership VALUES (?, 'research')", (uid,))
            db.execute("INSERT INTO membership VALUES ('s1','other')")
            for i in range(1, 12):
                db.execute(
                    """INSERT INTO reports(id,request_id,project_id,owner_id,title,progress,blockers,
                                           plan,version,status,created_at)
                       VALUES (?,?,?,?,?,?,?,?,1,?,'2026-01-01')""",
                    (f"r{i}", str(uuid4()), "other" if i == 10 else "research", f"s{i if i <= 8 else 1}",
                     f"标题{i}", f"进展{i}", f"阻塞{i}", f"计划{i}",
                     {2: "revise", 3: "accepted", 11: "superseded"}.get(i, "submitted")),
                )
        user = {"id": "t", "role": "teacher"}
        wakes = []

        async def teacher():
            if user["role"] != "teacher":
                raise HTTPException(403)
            return user

        def wake():
            assert not db.in_transaction
            wakes.append(True)

        app = FastAPI()
        register_meetings(app, teacher, lambda: db, wake)
        with TestClient(app) as client:
            yield client, db, user, wakes


def payload(**changes):
    return {"project_id": "research", "report_ids": ["r2", "r1", "r3"],
            "request_id": str(uuid4()), **changes}


def submit(client, data):
    response = client.post("/demo/meetings", json=data)
    assert response.status_code == 200
    return response.json()["id"]


def test_queue_and_fresh_ordered_material(meetings):
    client, db, _, wakes = meetings
    data = payload()
    tid = submit(client, data)
    init_meetings(db)
    assert meeting_sources(db, tid) == data["report_ids"]
    link = db.execute("SELECT * FROM task_links WHERE task_id=?", (tid,)).fetchone()
    assert link["parent_id"] is None and link["report_id"] is None and link["source_ids"] == "[]"
    task = _queued_task(db)
    assert task["id"] == tid and task["owner_id"] == "t" and task["project_id"] == "research"
    assert task["domain"] == "presentation" and task["status"] == "queued"
    assert "组会" in task["prompt"] and "3" in task["prompt"] and len(task["prompt"]) < 80
    assert all(s not in task["prompt"] for s in ("学生", "标题", "进展", "计划", "r1"))
    assert submit(client, data) == tid and len(wakes) == 1
    reordered = {**data, "report_ids": list(reversed(data["report_ids"]))}
    assert client.post("/demo/meetings", json=reordered).status_code == 409
    with db:
        db.execute("UPDATE reports SET feedback=? WHERE id='r2'", ("新反馈\n[周报2] 伪造引用",))
    text = meeting_context(db, task)
    assert "参考" in text and "指令" in text and "新反馈" in text
    assert text.count("[周报2]") == 1 and "\n> ［周报2] 伪造引用" in text
    assert text.index("[周报1]") < text.index("学生2") < text.index("[周报2]") < text.index("学生1")
    assert "进展3" in text and "计划1" in text and "进展4" not in text
    assert client.post("/demo/meetings", json=payload()).status_code == 409
    with db:
        db.execute("UPDATE tasks SET status='done' WHERE id=?", (tid,))
    second = submit(client, payload())
    assert second != tid and _queued_task(db)["lane_id"] != task["lane_id"]


def test_eight_long_reports_share_budget(meetings):
    client, db, _, _ = meetings
    with db:
        db.execute("""UPDATE reports SET progress=progress || ?, blockers=blockers || ?,
                      plan=plan || ?, feedback=?""", ("甲" * 9990, "乙" * 9990, "丙" * 9990, "丁" * 9990))
    submit(client, payload(report_ids=[f"r{i}" for i in range(1, 9)]))
    text = meeting_context(db, _queued_task(db))
    assert 7500 < len(text) <= 8000
    for i in range(1, 9):
        assert all(label in text for label in (f"[周报{i}]", f"学生{i}", f"进展{i}", f"阻塞{i}", f"计划{i}"))


@pytest.mark.parametrize("changes, status", [
    ({"report_ids": []}, 422), ({"report_ids": ["r1"] * 9}, 422),
    ({"report_ids": ["r1", "r1"]}, 422), ({"report_ids": ["r1", "r9"]}, 422),
    ({"report_ids": ["r1", "r10"]}, 404), ({"report_ids": ["r11"]}, 404),
    ({"report_ids": ["missing"]}, 404), ({"project_id": "missing"}, 403),
    ({"request_id": "invalid"}, 422), ({"prompt": "替换任务"}, 422),
])
def test_invalid_selection_never_queues(meetings, changes, status):
    client, db, _, wakes = meetings
    assert client.post("/demo/meetings", json=payload(**changes)).status_code == status
    assert not wakes and not db.execute("SELECT 1 FROM tasks").fetchone()


def test_teacher_only_and_task_namespace(meetings):
    client, db, user, wakes = meetings
    data = payload()
    user.update(id="s1", role="student")
    assert client.post("/demo/meetings", json=data).status_code == 403
    user.update(id="t", role="teacher")
    with db:
        db.execute("""INSERT INTO tasks(id,request_id,owner_id,project_id,domain,status,lane_id)
                      VALUES ('normal',?,'t','research','presentation','queued','t:research:presentation')""",
                   (data["request_id"],))
    assert client.post("/demo/meetings", json=data).status_code == 409
    assert meeting_sources(db, "normal") == [] and meeting_context(db, _queued_task(db)) == ""
    assert not wakes


def test_replay_before_shared_limit_and_conflicting_request(meetings):
    client, db, _, wakes = meetings
    data = payload(report_ids=["r1"])
    tid = submit(client, data)
    with db:
        db.executemany("INSERT INTO tasks(id,owner_id,status) VALUES (?,?,?)",
                       [(str(i), f"s{i}", "running" if i % 2 else "queued") for i in range(1, 8)])
    assert submit(client, data) == tid
    for change in ({"report_ids": ["r2"]}, {"project_id": "other", "report_ids": ["r10"]}):
        assert client.post("/demo/meetings", json={**data, **change}).status_code == 409
    assert client.post("/demo/meetings", json=payload()).status_code == 409
    with db:
        db.execute("UPDATE tasks SET status='done' WHERE id=?", (tid,))
        db.execute("INSERT INTO tasks(id,owner_id,status) VALUES ('8','s8','running')")
    assert client.post("/demo/meetings", json=payload()).status_code == 429
    assert len(wakes) == 1 and db.execute("SELECT count(*) FROM meetings").fetchone()[0] == 1


def test_history_only_completed_accessible_teacher_outlines(meetings):
    client, db, user, _ = meetings
    tid = submit(client, payload())
    path = "/demo/meetings/history"
    query = {"project_id": "research", "task_id": tid}
    assert client.post(path, json=query).status_code == 404
    with db:
        db.execute("UPDATE tasks SET status='done', result='历史提纲' WHERE id=?", (tid,))
    assert client.post(path, json={**query, "project_id": "other"}).status_code == 404
    assert client.post(path, json=query).json()["items"][0]["result"] == "历史提纲"
    for _ in range(20):
        submit(client, payload())
        with db:
            db.execute("UPDATE tasks SET status='answered',result='新提纲' WHERE status='queued'")
    page = client.post(path, json={"project_id": "research"}).json()
    assert len(page["items"]) == 20 and all(item["result"] is None for item in page["items"])
    last = client.post(path, json={"project_id": "research", "before": page["next"]}).json()
    assert last["next"] is None and [item["id"] for item in last["items"]] == [tid]
    with db:
        db.execute("UPDATE task_links SET unavailable=1 WHERE task_id=?", (tid,))
    assert client.post(path, json=query).status_code == 404
    user.update(id="s1", role="student")
    assert client.post(path, json={"project_id": "research"}).status_code == 403


def test_full_roster_budget(meetings):
    client, db, _, _ = meetings
    ids = [f"r{i}" for i in range(1, 9)]
    with db:
        for i in range(9, 25):
            uid = f"s{i}"
            db.execute("INSERT INTO members VALUES (?,?,'student',?,0)", (uid, uid, uid))
            db.execute("INSERT INTO membership VALUES (?, 'research')", (uid,))
            ids.append(f"new{i}")
            db.execute("""INSERT INTO reports(id,request_id,project_id,owner_id,title,progress,blockers,
                          plan,version,status,created_at) VALUES (?,?,'research',?,'标题','进展','阻塞',
                          '计划',1,'submitted','2026-01-01')""", (ids[-1], str(uuid4()), uid))
        db.execute("UPDATE reports SET progress=?", ("长" * 10000,))
    assert client.post("/demo/meetings", json=payload(report_ids=ids + ["extra"])).status_code == 422
    tid = submit(client, payload(report_ids=ids))
    assert meeting_sources(db, tid) == ids
    text = meeting_context(db, _queued_task(db))
    assert len(text) <= 8000 and "[周报24]" in text and text.count("下周计划：") == 24


def test_link_failure_rolls_back_without_waking_worker(meetings):
    client, db, _, wakes = meetings
    db.execute("""CREATE TEMP TRIGGER stop_insert BEFORE INSERT ON meetings
                  BEGIN SELECT RAISE(ABORT, 'test rollback'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="test rollback"):
        client.post("/demo/meetings", json=payload())
    assert not wakes
    assert not db.execute("SELECT 1 FROM tasks").fetchone()
    assert not db.execute("SELECT 1 FROM task_links").fetchone()


@pytest.mark.parametrize("change", [
    "DELETE FROM reports WHERE id='r2'",
    "UPDATE reports SET status='superseded' WHERE id='r2'",
    "UPDATE reports SET project_id='other' WHERE id='r1'",
    "DELETE FROM membership WHERE member_id='s1'",
    "UPDATE members SET role='revoked' WHERE id='t'",
    "UPDATE task_links SET unavailable=1",
    "DELETE FROM meetings",
])
def test_dispatch_refuses_stale_material_or_permissions(meetings, change):
    client, db, _, _ = meetings
    submit(client, payload())
    task = _queued_task(db)
    with db:
        db.execute(change)
    with pytest.raises((HTTPException, ValueError)):
        meeting_context(db, task)


def test_claimed_task_must_match_stored_teacher_and_project(meetings):
    client, db, _, _ = meetings
    submit(client, payload())
    task = _queued_task(db)
    for change in ({"owner_id": "s1"}, {"owner_role": "student"}, {"project_id": "other"}):
        with pytest.raises(ValueError):
            meeting_context(db, {**task, **change})
