from __future__ import annotations

import base64
import sqlite3
import uuid

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.demo_reports import init_reports, register_reports, report_context, visible_reports


def make_context(tmp_path):
    db = sqlite3.connect(tmp_path / "reports.sqlite3", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript(
        """
        PRAGMA foreign_keys=ON;
        CREATE TABLE members(id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL);
        CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE shares(id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id),
                            source_id TEXT, text TEXT);
        CREATE TABLE rules(project_id TEXT, text TEXT, status TEXT, version INTEGER);
        CREATE TABLE membership(member_id TEXT, project_id TEXT,
                                PRIMARY KEY(member_id, project_id));
        INSERT INTO members VALUES ('teacher', 'Teacher', 'teacher');
        INSERT INTO members VALUES ('alice', 'Alice', 'student');
        INSERT INTO members VALUES ('bob', 'Bob', 'student');
        INSERT INTO projects VALUES ('p1', 'Project 1');
        INSERT INTO projects VALUES ('p2', 'Project 2');
        INSERT INTO membership VALUES ('alice', 'p1');
        INSERT INTO membership VALUES ('bob', 'p2');
        """
    )
    init_reports(db)
    current = {"user": {"id": "alice", "name": "Alice", "role": "student"}}

    async def actor():
        return current["user"]

    async def teacher():
        if current["user"]["role"] != "teacher":
            raise HTTPException(403, "teacher required")
        return current["user"]

    app = FastAPI()
    register_reports(app, actor, teacher, lambda: db)
    return db, current, TestClient(app)


def report_payload(request_id=None, **changes):
    payload = {
        "project_id": "p1",
        "title": "本周进展",
        "progress": "完成实验设计",
        "blockers": "",
        "plan": "下周完成复核",
        "request_id": str(uuid.uuid4() if request_id is None else request_id),
    }
    payload.update(changes)
    return payload


def test_submit_is_idempotent_and_rejects_cross_project(tmp_path):
    db, current, client = make_context(tmp_path)
    with client:
        request_id = uuid.uuid4()
        first = client.post("/demo/reports", json=report_payload(request_id))
        assert first.status_code == 200
        same = client.post("/demo/reports", json=report_payload(request_id))
        assert same.status_code == 200
        assert same.json() == first.json()

        changed = client.post(
            "/demo/reports", json=report_payload(request_id, progress="改过的内容")
        )
        assert changed.status_code == 409

        outside = client.post(
            "/demo/reports", json=report_payload(project_id="p2")
        )
        assert outside.status_code == 403

        current["user"] = {"id": "teacher", "name": "Teacher", "role": "teacher"}
        assert client.post("/demo/reports", json=report_payload()).status_code == 403
    db.close()


def test_review_once_revision_preserves_history_and_scopes_visibility(tmp_path):
    db, current, client = make_context(tmp_path)
    with client:
        first = client.post("/demo/reports", json=report_payload()).json()["id"]
        current["user"] = {"id": "teacher", "name": "Teacher", "role": "teacher"}
        reviewed = client.post(
            f"/demo/reports/{first}/review",
            json={"decision": "revise", "feedback": "请补充阻塞项"},
        )
        assert reviewed.status_code == 200
        assert client.post(
            f"/demo/reports/{first}/review",
            json={"decision": "accepted", "feedback": "重复审阅"},
        ).status_code == 409

        current["user"] = {"id": "alice", "name": "Alice", "role": "student"}
        revision = report_payload(previous_id=first, title="修订版")
        second = client.post("/demo/reports", json=revision)
        assert second.status_code == 200
        second_id = second.json()["id"]
        assert client.post("/demo/reports", json=revision).json() == second.json()
        assert client.post(
            "/demo/reports", json=report_payload(previous_id=first, title="再次提交")
        ).status_code == 409

        current["user"] = {"id": "teacher", "name": "Teacher", "role": "teacher"}
        all_reports = visible_reports(db, current["user"])
        assert [row["id"] for row in all_reports] == [second_id, first]
        assert all_reports[1]["status"] == "superseded"
        assert all_reports[1]["feedback"] == "请补充阻塞项"
        assert all_reports[0]["feedback"] == ""
        assert "请补充阻塞项" in report_context(db, current["user"], first, "p1")
        assert all_reports[0]["status"] == "submitted"
        assert all_reports[0]["version"] == 2
        assert all_reports[0]["previous_id"] == first
        assert all_reports[0]["owner_name"] == "Alice"

        current["user"] = {"id": "bob", "name": "Bob", "role": "student"}
        assert visible_reports(db, current["user"]) == []
    db.close()


def test_accepted_report_cannot_be_revised(tmp_path):
    db, current, client = make_context(tmp_path)
    with client:
        first = client.post("/demo/reports", json=report_payload()).json()["id"]
        current["user"] = {"id": "teacher", "name": "Teacher", "role": "teacher"}
        assert client.post(
            f"/demo/reports/{first}/review",
            json={"decision": "accepted", "feedback": "已确认"},
        ).status_code == 200
        current["user"] = {"id": "alice", "name": "Alice", "role": "student"}
        assert client.post(
            "/demo/reports", json=report_payload(previous_id=first)
        ).status_code == 409
    db.close()


@pytest.mark.parametrize("bad_request_id", ["", "not-a-uuid"])
def test_request_id_is_uuid(tmp_path, bad_request_id):
    db, _, client = make_context(tmp_path)
    with client:
        response = client.post(
            "/demo/reports", json=report_payload(request_id=bad_request_id)
        )
        assert response.status_code == 422
    db.close()


@pytest.mark.parametrize("field", ["progress", "plan"])
def test_required_report_text(tmp_path, field):
    db, _, client = make_context(tmp_path)
    with client:
        payload = report_payload(**{field: " \n\t　"})
        assert client.post("/demo/reports", json=payload).status_code == 422
    db.close()


def test_only_return_requires_feedback(tmp_path):
    db, current, client = make_context(tmp_path)
    with client:
        rid = client.post("/demo/reports", json=report_payload()).json()["id"]
        url = f"/demo/reports/{rid}/review"
        current["user"] = {"id": "teacher", "role": "teacher"}
        review = {"decision": "revise", "feedback": " \n　"}
        assert client.post(url, json=review).status_code == 422
        review["decision"] = "accepted"
        assert client.post(url, json=review).status_code == 200
        assert client.post("/demo/reports/missing/review", json=review).status_code == 404
    db.close()


def test_membership_scopes_list_context_and_replays(tmp_path):
    db, current, client = make_context(tmp_path)
    with client:
        with db:
            db.execute("INSERT INTO membership VALUES ('bob', 'p1')")
            db.execute("INSERT INTO membership VALUES ('alice', 'p2')")
        payload = report_payload(blockers="等待数据")
        rid = client.post("/demo/reports", json=payload).json()["id"]
        alice = db.execute("SELECT * FROM members WHERE id='alice'").fetchone()
        bob = {"id": "bob", "role": "student"}
        teacher = {"id": "teacher", "role": "teacher"}
        expected = "标题：本周进展\n进展：完成实验设计\n阻塞：等待数据\n下周计划：下周完成复核\n已有反馈：无"
        assert report_context(db, alice, rid, "p1") == expected
        assert "request_id" not in visible_reports(db, alice)[0]
        assert visible_reports(db, bob) == []
        for user, target, project in [
            (bob, rid, "p1"), (alice, rid, "p2"), (teacher, rid, "p2"), (alice, "missing", "p1")
        ]:
            with pytest.raises(HTTPException) as error:
                report_context(db, user, target, project)
            assert error.value.status_code == 404

        with db:
            db.execute("DELETE FROM membership WHERE member_id='alice' AND project_id='p1'")
        assert visible_reports(db, current["user"]) == []
        with pytest.raises(HTTPException) as error:
            report_context(db, alice, rid, "p1")
        assert error.value.status_code == 404
        assert report_context(db, teacher, rid, "p1") == expected
        assert client.post("/demo/reports", json=payload).status_code == 403
        payload["title"] = "更改内容后重试"
        assert client.post("/demo/reports", json=payload).status_code == 403
        revision = report_payload(project_id="p2", previous_id=rid)
        assert client.post("/demo/reports", json=revision).status_code == 404
    db.close()


def test_long_context_retains_every_field_and_counts_markers(tmp_path):
    db, current, client = make_context(tmp_path)
    with client:
        payload = report_payload(progress="进" * 10000, blockers="阻" * 10000, plan="计" * 10000)
        rid = client.post("/demo/reports", json=payload).json()["id"]
        student = current["user"]
        current["user"] = {"id": "teacher", "role": "teacher"}
        assert client.post(
            f"/demo/reports/{rid}/review", json={"decision": "revise", "feedback": "评" * 10000}
        ).status_code == 200
        context = report_context(db, student, rid, "p1")
        assert len(context) == 6000
        assert context.count("已截断") == 4
        for part in ("标题：本周进展", "进展：进", "阻塞：阻", "下周计划：计", "已有反馈：评"):
            assert part in context
    db.close()


def test_revision_insert_failure_rolls_back_old_version(tmp_path):
    db, current, client = make_context(tmp_path)
    with client:
        rid = client.post("/demo/reports", json=report_payload()).json()["id"]
        student = current["user"]
        current["user"] = {"id": "teacher", "role": "teacher"}
        assert client.post(
            f"/demo/reports/{rid}/review", json={"decision": "revise", "feedback": "补充结果"}
        ).status_code == 200
        current["user"] = student
        db.execute("""CREATE TEMP TRIGGER reject_insert BEFORE INSERT ON reports
                      BEGIN SELECT RAISE(ABORT, 'insert aborted'); END""")
        revision = report_payload(previous_id=rid)
        with pytest.raises(sqlite3.IntegrityError, match="insert aborted"):
            client.post("/demo/reports", json=revision)
        original, = visible_reports(db, student)
        assert (original["status"], original["feedback"]) == ("revise", "补充结果")
        db.execute("DROP TRIGGER reject_insert")
        assert client.post("/demo/reports", json=revision).status_code == 200
    db.close()


def test_attachments_are_scoped_and_downloaded_on_demand(tmp_path):
    db, current, client = make_context(tmp_path)
    pdf = base64.b64encode(b"%PDF-1.7\nprivate\n").decode()
    payload = report_payload(
        attachments=[{
            "filename": "evidence.pdf",
            "mime_type": "application/pdf",
            "data": pdf,
        }]
    )
    with client:
        created = client.post("/demo/reports", json=payload)
        assert created.status_code == 200
        rid = created.json()["id"]
        assert client.post("/demo/reports", json=payload).json() == created.json()
        assert client.post("/demo/reports", json={**payload, "attachments": []}).status_code == 409
        changed = {**payload["attachments"][0], "filename": "other.pdf"}
        assert client.post("/demo/reports", json={**payload, "attachments": [changed]}).status_code == 409
        metadata = visible_reports(db, current["user"])[0]["attachments"]
        assert metadata[0]["filename"] == "evidence.pdf"
        downloaded = client.post(
            f"/demo/reports/{rid}/attachment",
            json={"attachment_id": metadata[0]["id"]},
        )
        assert downloaded.status_code == 200
        assert base64.b64decode(downloaded.json()["data"]) == b"%PDF-1.7\nprivate\n"

        current["user"] = {"id": "bob", "name": "Bob", "role": "student"}
        assert client.post(
            f"/demo/reports/{rid}/attachment",
            json={"attachment_id": metadata[0]["id"]},
        ).status_code == 404
        current["user"] = {"id": "alice", "name": "Alice", "role": "student"}
        assert client.post(
            "/demo/reports",
            json=report_payload(
                attachments=[{
                    "filename": "wrong.png",
                    "mime_type": "image/png",
                    "data": pdf,
                }]
            ),
        ).status_code == 422
    db.close()


def test_review_share_records_report_source_without_task_source(tmp_path):
    db, current, client = make_context(tmp_path)
    with client:
        rid = client.post("/demo/reports", json=report_payload()).json()["id"]
        current["user"] = {"id": "teacher", "name": "Teacher", "role": "teacher"}
        response = client.post(
            f"/demo/reports/{rid}/review",
            json={"decision": "accepted", "feedback": "已确认", "share_progress": True},
        )
        assert response.status_code == 200
        share_id = response.json()["share_id"]
        share = db.execute("SELECT source_id, project_id FROM shares WHERE id=?", (share_id,)).fetchone()
        source = db.execute(
            "SELECT report_id FROM report_share_sources WHERE share_id=?", (share_id,)
        ).fetchone()
        assert share["source_id"] is None and share["project_id"] == "p1"
        assert source["report_id"] == rid
        assert visible_reports(db, current["user"])[0]["share_id"] == share_id
        assert "share_id" not in visible_reports(db, {"id": "alice", "role": "student"})[0]
        with db:
            db.execute("DELETE FROM shares WHERE id=?", (share_id,))
        assert not db.execute("SELECT 1 FROM report_share_sources").fetchone()
        report, = visible_reports(db, current["user"])
        assert report["status"] == "accepted" and "share_id" not in report
    db.close()


def test_all_active_rules_visible_to_author_and_teacher_only(tmp_path):
    db, current, client = make_context(tmp_path)
    with client, db:
        db.executemany("INSERT INTO rules VALUES (?,?,?,?)", [
            ("p1", "旧规则", "retired", 1), ("p1", "甲" * 4000, "active", 2),
            ("p1", "新增规则", "active", 3), ("p1", "待审", "pending", 4),
            ("p2", "其他课题", "active", 1)])
        assert client.post("/demo/reports", json=report_payload()).status_code == 200
        for user in (current["user"], {"id": "teacher", "role": "teacher"}):
            report, = visible_reports(db, user)
            assert report["active_rules"] == ["新增规则", "甲" * 4000]
        assert visible_reports(db, {"id": "bob", "role": "student"}) == []
    db.close()
