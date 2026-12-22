"""Private plans for the Atlas demo."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from hashlib import sha256
from typing import Any, Callable, Mapping
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator


class PlanEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=200)
    due: str = Field(pattern=r"^(?:[0-9]{4}-[0-9]{2}-[0-9]{2})?$")

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请填写计划名称。")
        return value.strip()

    @field_validator("due")
    @classmethod
    def validate_date(cls, value: str) -> str:
        if value:
            date.fromisoformat(value)
        return value


class PlanCreate(PlanEdit):
    project_id: str | None = Field(min_length=1, max_length=200)
    request_id: UUID
    source_id: str | None = Field(default=None, min_length=1, max_length=200)


class Completion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    done: StrictBool


class Archive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: StrictBool


def init_plans(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS plans(
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL REFERENCES members(id),
        project_id TEXT REFERENCES projects(id),
        source_id TEXT REFERENCES tasks(id),
        title TEXT NOT NULL,
        due TEXT NOT NULL,
        done INTEGER NOT NULL DEFAULT 0 CHECK(done IN (0,1)),
        archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
        created_at TEXT NOT NULL,
        request_id TEXT NOT NULL,
        request_hash TEXT NOT NULL,
        UNIQUE(owner_id, request_id)
    )""")


# Both the proposed scope and stored plans use these checks. NULL denotes personal work.
_PROJECT = """(p.project_id IS NULL OR EXISTS (
    SELECT 1 FROM projects pr WHERE pr.id=p.project_id AND (
        :role='teacher' OR EXISTS (
            SELECT 1 FROM membership m WHERE m.member_id=:uid AND m.project_id=pr.id
        )
    )
))"""
_SOURCE = """(p.source_id IS NULL OR EXISTS (
    SELECT 1 FROM tasks t JOIN task_links l ON l.task_id=t.id
    WHERE t.id=p.source_id AND t.project_id IS p.project_id AND l.unavailable=0
      AND (t.owner_id=:uid OR (:role='teacher' AND t.project_id IS NOT NULL
           AND t.status NOT IN ('draft','queued','running','cancelled')
           AND NOT EXISTS (SELECT 1 FROM task_routes r WHERE r.task_id=t.id AND r.private=1)))
))"""
_VISIBLE = f"""p.owner_id=:uid AND p.archived=:archived AND :role IN ('teacher','student')
               AND {_PROJECT} AND {_SOURCE}"""


def visible_plans(
    db: sqlite3.Connection, user: Mapping[str, Any], archived: bool = False
) -> list[dict[str, Any]]:
    """Return the actor's active plans, or only archived plans when requested."""
    rows = db.execute(
        f"""SELECT id, project_id, title, due, done, source_id, created_at
            FROM plans p WHERE {_VISIBLE} ORDER BY p.rowid DESC""",
        {"uid": user["id"], "role": user["role"], "archived": archived},
    )
    return [dict(row, done=bool(row["done"])) for row in rows]


def register_plans(
    app: FastAPI, actor: Callable[..., Any], db_factory: Callable[[], sqlite3.Connection]
) -> None:
    @app.post("/demo/plans")
    async def create_plan(data: PlanCreate, user=Depends(actor)):
        db = db_factory()
        params = dict(uid=user["id"], role=user["role"], project=data.project_id, source=data.source_id)
        with db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            project_ok, source_ok = db.execute(
                f"SELECT {_PROJECT}, {_SOURCE} FROM (SELECT :project AS project_id, :source AS source_id) p",
                params,
            ).fetchone()
            if user["role"] not in ("teacher", "student") or not project_ok:
                raise HTTPException(403, "没有该课题的访问权限。")
            if not source_ok:
                raise HTTPException(404, "来源任务不可用。")

            # Edits change title and date. Compare retries to the original submission.
            signature = sha256(data.model_dump_json().encode()).hexdigest()
            request_id = str(data.request_id)
            previous = db.execute(
                "SELECT id, request_hash FROM plans WHERE owner_id=? AND request_id=?",
                (user["id"], request_id),
            ).fetchone()
            if previous:
                if previous["request_hash"] != signature:
                    raise HTTPException(409, "该请求编号已用于其他计划。")
                return {"id": previous["id"]}

            pid = uuid4().hex
            db.execute(
                """INSERT INTO plans(id, owner_id, project_id, source_id, title, due,
                                     created_at, request_id, request_hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pid, user["id"], data.project_id, data.source_id, data.title, data.due,
                 datetime.now(timezone.utc).isoformat(), request_id, signature),
            )
        return {"id": pid}

    def update(pid, user, assignment, *, archived=False, **values):
        db = db_factory()
        with db:
            result = db.execute(
                f"UPDATE plans AS p SET {assignment} WHERE p.id=:pid AND {_VISIBLE}",
                dict(values, pid=pid, uid=user["id"], role=user["role"], archived=archived),
            )
            if result.rowcount != 1:
                raise HTTPException(404, "计划不存在。")
        return {"ok": True}

    @app.post("/demo/plans/{pid}/edit")
    async def edit_plan(pid: str, data: PlanEdit, user=Depends(actor)):
        return update(pid, user, "title=:title, due=:due", title=data.title, due=data.due)

    @app.post("/demo/plans/{pid}/done")
    async def complete_plan(pid: str, data: Completion, user=Depends(actor)):
        return update(pid, user, "done=:done", done=data.done)

    @app.post("/demo/plans/{pid}/archive")
    async def archive_plan(pid: str, data: Archive, user=Depends(actor)):
        if not data.confirm:
            raise HTTPException(422, "请确认归档计划。")
        return update(pid, user, "archived=1")

    @app.post("/demo/plans/{pid}/restore")
    async def restore_plan(pid: str, user=Depends(actor)):
        return update(pid, user, "archived=0", archived=True)
