"""Weekly report routes and storage for the isolated Atlas demo."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReportInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    project_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    progress: str = Field(min_length=1, max_length=10000)
    blockers: str = Field(max_length=10000)
    plan: str = Field(min_length=1, max_length=10000)
    request_id: UUID
    previous_id: str | None = Field(default=None, max_length=200)


class ReviewInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    decision: str = Field(pattern="^(revise|accepted)$")
    feedback: str = Field(max_length=10000)

    @model_validator(mode="after")
    def require_revision_feedback(self) -> ReviewInput:
        if self.decision == "revise" and not self.feedback:
            raise ValueError("退回周报时请填写反馈。")
        return self


_VISIBLE_REPORTS = """
    SELECT r.id, r.project_id, r.owner_id, m.name AS owner_name, r.title, r.progress,
           r.blockers, r.plan, r.previous_id, r.version, r.status, r.feedback, r.created_at
    FROM reports r JOIN members m ON m.id=r.owner_id
    WHERE (:role='teacher' OR (:role='student' AND r.owner_id=:id AND EXISTS (
        SELECT 1 FROM membership ms WHERE ms.member_id=r.owner_id AND ms.project_id=r.project_id
    )))
"""


def init_reports(db: sqlite3.Connection) -> None:
    """Create the report table and indexes in the existing demo database."""
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS reports(
            id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL,
            project_id TEXT NOT NULL REFERENCES projects(id),
            owner_id TEXT NOT NULL REFERENCES members(id),
            title TEXT NOT NULL,
            progress TEXT NOT NULL,
            blockers TEXT NOT NULL,
            plan TEXT NOT NULL,
            previous_id TEXT REFERENCES reports(id),
            version INTEGER NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('submitted','revise','accepted','superseded')),
            feedback TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(owner_id, request_id)
        );
        CREATE INDEX IF NOT EXISTS reports_owner_created
            ON reports(owner_id, created_at);
        CREATE INDEX IF NOT EXISTS reports_project_created
            ON reports(project_id, created_at);
        """
    )
    db.commit()


def visible_reports(db: sqlite3.Connection, user: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = db.execute(_VISIBLE_REPORTS + " ORDER BY r.rowid DESC", dict(user))
    return [dict(row) for row in rows]


def report_context(
    db: sqlite3.Connection, user: Mapping[str, Any], rid: str, project_id: str
) -> str:
    """Return up to 6000 characters of plain text from one visible report version."""
    row = db.execute(
        _VISIBLE_REPORTS + " AND r.id=:rid AND r.project_id=:project_id",
        dict(user, rid=rid, project_id=project_id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "周报不存在。")

    lines = [
        f"标题：{row['title']}",
        f"进展：{row['progress']}",
        f"阻塞：{row['blockers'] or '无'}",
        f"下周计划：{row['plan']}",
        f"已有反馈：{row['feedback'] or '无'}",
    ]
    # Keep short fields intact, then split the remaining space among long fields.
    remaining = 6000 - (len(lines) - 1)
    marker = "…[已截断]"
    for used, i in enumerate(sorted(range(len(lines)), key=lambda i: len(lines[i]))):
        limit = remaining // (len(lines) - used)
        if len(lines[i]) > limit:
            lines[i] = lines[i][:limit - len(marker)] + marker
        remaining -= len(lines[i])
    return "\n".join(lines)


def register_reports(
    app: FastAPI,
    actor: Callable[..., Any],
    teacher: Callable[..., Any],
    db_factory: Callable[[], sqlite3.Connection],
) -> None:
    """Register the demo report endpoints against the caller's auth and DB."""

    @app.post("/demo/reports")
    async def submit_report(data: ReportInput, user=Depends(actor)):
        if user["role"] != "student":
            raise HTTPException(403, "仅学生可以提交周报。")

        db = db_factory()
        with db:
            # Serialize authorization, replay checks and revision on SQLite connections.
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            membership = db.execute(
                """SELECT 1 FROM projects p JOIN membership ms ON ms.project_id=p.id
                   WHERE p.id=? AND ms.member_id=?""",
                (data.project_id, user["id"]),
            ).fetchone()
            if not membership:
                raise HTTPException(403, "没有该课题的提交权限。")

            request_id = str(data.request_id)
            existing = db.execute(
                "SELECT * FROM reports WHERE owner_id=? AND request_id=?",
                (user["id"], request_id),
            ).fetchone()
            if existing:
                fields = data.model_dump(exclude={"request_id"})
                if all(existing[key] == value for key, value in fields.items()):
                    return {"id": existing["id"]}
                raise HTTPException(409, "该请求编号已用于其他周报。")

            version = 1
            if data.previous_id is not None:
                previous = db.execute(
                    _VISIBLE_REPORTS + " AND r.id=:rid", dict(user, rid=data.previous_id)
                ).fetchone()
                if not previous:
                    raise HTTPException(404, "退回版本不存在。")
                if previous["project_id"] != data.project_id:
                    raise HTTPException(409, "修订必须保留原课题。")
                updated = db.execute(
                    """UPDATE reports SET status='superseded'
                       WHERE id=? AND owner_id=? AND project_id=? AND status='revise'""",
                    (data.previous_id, user["id"], data.project_id),
                )
                if updated.rowcount != 1:
                    raise HTTPException(409, "只有被退回的版本可以修订。")
                version = previous["version"] + 1

            report_id = uuid4().hex
            db.execute(
                """INSERT INTO reports(
                    id, request_id, project_id, owner_id, title, progress, blockers, plan,
                    previous_id, version, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'submitted', ?)""",
                (
                    report_id, request_id, data.project_id, user["id"], data.title,
                    data.progress, data.blockers, data.plan, data.previous_id, version,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return {"id": report_id}

    @app.post("/demo/reports/{rid}/review")
    async def review_report(rid: str, data: ReviewInput, user=Depends(teacher)):
        db = db_factory()
        with db:
            updated = db.execute(
                "UPDATE reports SET status=?, feedback=? WHERE id=? AND status='submitted'",
                (data.decision, data.feedback, rid),
            )
            if updated.rowcount != 1:
                if not db.execute("SELECT 1 FROM reports WHERE id=?", (rid,)).fetchone():
                    raise HTTPException(404, "周报不存在。")
                raise HTTPException(409, "该版本已经审阅。")
        return {"ok": True}
