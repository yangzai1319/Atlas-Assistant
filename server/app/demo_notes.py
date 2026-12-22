"""Private, manually saved notes for the Atlas demo."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any, Callable, Mapping
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator


class NoteText(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=8000)

    @field_validator("title", "body")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请填写标题和正文。")
        return value


class NoteCreate(NoteText):
    project_id: str | None = Field(min_length=1, max_length=200)
    source_id: str | None = Field(default=None, min_length=1, max_length=200)
    request_id: UUID


class NoteEdit(NoteText):
    version: int = Field(strict=True, ge=1, le=2**63 - 1)


class NoteArchive(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: StrictBool
    version: int = Field(strict=True, ge=1, le=2**63 - 1)


def init_notes(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS notes(
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL REFERENCES members(id),
        project_id TEXT REFERENCES projects(id),
        source_id TEXT REFERENCES tasks(id),
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1,
        archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
        request_id TEXT NOT NULL,
        request_hash TEXT NOT NULL,
        UNIQUE(owner_id, request_id)
    )""")
    db.execute("""CREATE INDEX IF NOT EXISTS notes_active
                  ON notes(owner_id, updated_at DESC) WHERE archived=0""")


# Check proposed and stored links identically. Teachers may use project tasks,
# but ownership of the resulting note never follows task access.
_PROJECT = """(n.project_id IS NULL OR EXISTS (
    SELECT 1 FROM projects p WHERE p.id=n.project_id AND (
        :role='teacher' OR EXISTS (
            SELECT 1 FROM membership m WHERE m.member_id=:uid AND m.project_id=p.id
        )
    )
))"""
_SOURCE = """(n.source_id IS NULL OR EXISTS (
    SELECT 1 FROM tasks t JOIN task_links l ON l.task_id=t.id
    WHERE t.id=n.source_id AND t.project_id IS n.project_id AND l.unavailable=0
      AND (t.owner_id=:uid OR (:role='teacher' AND t.project_id IS NOT NULL
           AND t.status NOT IN ('draft','queued','running','cancelled')
           AND NOT EXISTS (SELECT 1 FROM task_routes r WHERE r.task_id=t.id AND r.private=1)))
      AND NOT EXISTS (
          SELECT 1 FROM json_each(l.source_ids) ref
          WHERE NOT EXISTS (
              SELECT 1 FROM shares s WHERE s.id=ref.value AND s.project_id=t.project_id
          )
      )
))"""
_VISIBLE = f"""n.owner_id=:uid AND n.archived=0 AND :role IN ('teacher','student')
               AND {_PROJECT} AND {_SOURCE}"""


def visible_notes(db: sqlite3.Connection, user: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = db.execute(
        f"""SELECT id, title, body, project_id, source_id, updated_at, version
            FROM notes n WHERE {_VISIBLE} ORDER BY n.updated_at DESC, n.rowid DESC""",
        {"uid": user["id"], "role": user["role"]},
    )
    return [dict(row) for row in rows]


def register_notes(
    app: FastAPI, actor: Callable[..., Any], db_factory: Callable[[], sqlite3.Connection]
) -> None:
    @app.post("/demo/notes")
    async def create_note(data: NoteCreate, user=Depends(actor)):
        db = db_factory()
        uid = user["id"]
        params = dict(uid=uid, role=user["role"], project=data.project_id, source=data.source_id)
        with db:
            # Serialize the quota check and insert, including simultaneous device retries.
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            project_ok, source_ok = db.execute(
                f"SELECT {_PROJECT}, {_SOURCE} FROM (SELECT :project AS project_id, :source AS source_id) n",
                params,
            ).fetchone()
            if user["role"] not in ("teacher", "student") or not project_ok:
                raise HTTPException(403, "没有该课题的访问权限。")
            if not source_ok:
                raise HTTPException(404, "来源任务不可用。")

            # Compare with the original request even after the note has been edited.
            request_id = str(data.request_id)
            signature = sha256(data.model_dump_json().encode()).hexdigest()
            previous = db.execute(
                "SELECT id, request_hash FROM notes WHERE owner_id=? AND request_id=?",
                (uid, request_id),
            ).fetchone()
            if previous:
                if previous["request_hash"] != signature:
                    raise HTTPException(409, "该请求编号已用于其他笔记。")
                return {"id": previous["id"]}

            count = db.execute(
                "SELECT count(*) FROM notes WHERE owner_id=? AND archived=0", (uid,)
            ).fetchone()[0]
            if count >= 100:
                raise HTTPException(429, "未归档笔记已达 100 条，请先归档部分笔记再保存。")
            nid = uuid4().hex
            db.execute(
                """INSERT INTO notes(id, owner_id, project_id, source_id, title, body,
                                     updated_at, request_id, request_hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (nid, uid, data.project_id, data.source_id, data.title, data.body,
                 datetime.now(timezone.utc).isoformat(), request_id, signature),
            )
        return {"id": nid}

    def update(nid: str, user, data: NoteEdit | NoteArchive):
        db = db_factory()
        params = dict(uid=user["id"], role=user["role"], nid=nid, version=data.version,
                      updated_at=datetime.now(timezone.utc).isoformat())
        if isinstance(data, NoteEdit):
            assignment = "title=:title, body=:body"
            params.update(title=data.title, body=data.body)
        else:
            assignment = "archived=1"
        with db:
            result = db.execute(
                f"""UPDATE notes AS n SET {assignment}, updated_at=:updated_at, version=version+1
                    WHERE n.id=:nid AND n.version=:version AND {_VISIBLE}""",
                params,
            )
            if not result.rowcount:
                if db.execute(f"SELECT 1 FROM notes n WHERE n.id=:nid AND {_VISIBLE}", params).fetchone():
                    raise HTTPException(409, "笔记已更新，请刷新后再操作。")
                raise HTTPException(404, "笔记不存在。")
        return {"ok": True}

    @app.post("/demo/notes/{nid}/edit")
    async def edit_note(nid: str, data: NoteEdit, user=Depends(actor)):
        return update(nid, user, data)

    @app.post("/demo/notes/{nid}/archive")
    async def archive_note(nid: str, data: NoteArchive, user=Depends(actor)):
        if not data.confirm:
            raise HTTPException(422, "请确认归档笔记。")
        return update(nid, user, data)
