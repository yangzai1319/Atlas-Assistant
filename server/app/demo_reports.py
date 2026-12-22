"""Weekly report routes and storage for the isolated Atlas demo."""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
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
    attachments: list["AttachmentInput"] = Field(default_factory=list, max_length=3)


class AttachmentInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    filename: str = Field(min_length=1, max_length=160)
    mime_type: str = Field(pattern="^(application/pdf|image/png|image/jpeg)$")
    data: str = Field(min_length=1, max_length=8_000_000)


class AttachmentDownloadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attachment_id: str = Field(min_length=1, max_length=64)


class ReviewInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    decision: str = Field(pattern="^(revise|accepted)$")
    feedback: str = Field(max_length=10000)
    share_progress: bool = Field(default=False, strict=True)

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

_MAX_ATTACHMENT_BYTES = 4 * 1024 * 1024
_MAX_REPORT_ATTACHMENT_BYTES = 5 * 1024 * 1024
_ATTACHMENT_TYPES = {
    "application/pdf": b"%PDF-",
    "image/png": b"\x89PNG\r\n\x1a\n",
    "image/jpeg": b"\xff\xd8\xff",
}


def _decode_attachment(item: AttachmentInput) -> tuple[bytes, str]:
    filename = item.filename.replace("\\", "/")
    if "/" in filename or "\x00" in filename or any(ord(char) < 32 for char in filename):
        raise HTTPException(422, "附件文件名不安全。")
    extension = filename.rpartition(".")[2].lower()
    types = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}
    if (types.get(extension) != item.mime_type or "." not in filename
            or re.search(r'[<>:"|?*\x7f\u202a-\u202e\u2066-\u2069]', filename)):
        raise HTTPException(422, "附件仅支持 PDF、PNG 和 JPEG。")
    try:
        raw = base64.b64decode(item.data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "附件内容无法读取。") from None
    if not raw or len(raw) > _MAX_ATTACHMENT_BYTES:
        raise HTTPException(413, "单个附件不能超过 4 MiB。")
    if not raw.startswith(_ATTACHMENT_TYPES[item.mime_type]):
        raise HTTPException(422, "附件类型与文件内容不匹配。")
    return raw, filename


def _attachment_metadata(db: sqlite3.Connection, report_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in db.execute(
            """SELECT id, filename, mime_type, size, created_at
               FROM report_attachments WHERE report_id=? ORDER BY rowid""",
            (report_id,),
        )
    ]


def _table_exists(db: sqlite3.Connection, name: str) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
    )


def _structured_preview(
    db: sqlite3.Connection, row: Mapping[str, Any]
) -> dict[str, str]:
    previous = db.execute(
        """SELECT progress, blockers, plan FROM reports
           WHERE owner_id=? AND project_id=? AND id<>? AND created_at<?
           ORDER BY created_at DESC, rowid DESC LIMIT 1""",
        (row["owner_id"], row["project_id"], row["id"], row["created_at"]),
    ).fetchone()
    previous_plan = previous["plan"] if previous else "暂无上周计划。"
    current_blocker = (row["blockers"] or "").strip()
    prior_blocker = (previous["blockers"] if previous else "") or ""
    normalized_current = re.sub(r"[\s，。；、,.;:：]+", "", current_blocker)
    normalized_prior = re.sub(r"[\s，。；、,.;:：]+", "", prior_blocker)
    recurring = current_blocker if normalized_current and normalized_prior and (
        normalized_current == normalized_prior
        or normalized_current in normalized_prior
        or normalized_prior in normalized_current
    ) else "暂无连续卡点。"
    quick_view = "\n".join(
        (
            f"进展：{str(row['progress'])[:420]}",
            f"阻塞：{current_blocker[:240] or '无'}",
            f"下一步：{str(row['plan'])[:300]}",
        )
    )
    return {
        "quick_view": quick_view,
        "previous_plan": previous_plan[:2000],
        "recurring_blockers": recurring[:2000],
    }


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
        CREATE TABLE IF NOT EXISTS report_attachments(
            id TEXT PRIMARY KEY,
            report_id TEXT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
            filename TEXT NOT NULL,
            mime_type TEXT NOT NULL CHECK(mime_type IN ('application/pdf','image/png','image/jpeg')),
            size INTEGER NOT NULL CHECK(size > 0 AND size <= 4194304),
            sha256 TEXT NOT NULL,
            content BLOB NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS report_attachments_report
            ON report_attachments(report_id);
        CREATE TABLE IF NOT EXISTS report_share_sources(
            share_id TEXT PRIMARY KEY REFERENCES shares(id) ON DELETE CASCADE,
            report_id TEXT REFERENCES reports(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS report_share_by_report ON report_share_sources(report_id);
        """
    )
    db.commit()


def visible_reports(db: sqlite3.Connection, user: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = db.execute(_VISIBLE_REPORTS + " ORDER BY r.rowid DESC", dict(user))
    result = []
    rules: dict[str, list[str]] = {}
    has_rules = _table_exists(db, "rules")
    shares = {}
    if user["role"] == "teacher" and _table_exists(db, "shares"):
        shares = dict(db.execute("""SELECT src.report_id, src.share_id FROM report_share_sources src
            JOIN shares s ON s.id=src.share_id JOIN reports r ON r.id=src.report_id
            WHERE s.project_id=r.project_id AND s.source_id IS NULL"""))
    for row in rows:
        item = dict(row)
        project = item["project_id"]
        if project not in rules:
            rules[project] = [r[0] for r in db.execute(
                "SELECT text FROM rules WHERE status='active' AND project_id=? ORDER BY version DESC",
                (project,),
            ) if r[0]] if has_rules else []
        item["active_rules"] = rules[project]
        item["active_rule"] = "\n\n".join(rules[project])
        if item["id"] in shares:
            item["share_id"] = shares[item["id"]]
        item.update(_structured_preview(db, item))
        item["attachments"] = _attachment_metadata(db, item["id"])
        result.append(item)
    return result


def current_report_fields(db: sqlite3.Connection, rid: str, row: Mapping[str, Any]) -> dict[str, Any]:
    """Use corrections for new model inputs while preserving the submitted source for review."""
    current = dict(row)
    if _table_exists(db, "learning"):
        for kind, status, text in db.execute(
            """SELECT kind,status,body FROM learning WHERE source_type='report'
               AND source_id=? AND revision>1 AND kind IN ('fact','feedback')""", (rid,)
        ):
            if kind == "fact":
                current["progress"] = "教师修订 · " + text if status == "current" else "教师已撤回此项进展"
                current["blockers"] = ""
            else:
                current["feedback"] = text if status == "current" else ""
    return current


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

    row = current_report_fields(db, rid, row)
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
                fields = data.model_dump(exclude={"request_id", "attachments"})
                if all(existing[key] == value for key, value in fields.items()):
                    stored = db.execute("""SELECT filename,mime_type,sha256 FROM report_attachments
                                           WHERE report_id=? ORDER BY rowid""", (existing["id"],)).fetchall()
                    if len(stored) != len(data.attachments):
                        raise HTTPException(409, "该请求编号已用于其他周报。")
                    for old, item in zip(stored, data.attachments):
                        raw, filename = _decode_attachment(item)
                        if tuple(old) != (filename, item.mime_type, hashlib.sha256(raw).hexdigest()):
                            raise HTTPException(409, "该请求编号已用于其他附件。")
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
            total = 0
            for item in data.attachments:
                raw, filename = _decode_attachment(item)
                total += len(raw)
                if total > _MAX_REPORT_ATTACHMENT_BYTES:
                    raise HTTPException(413, "单份周报附件合计不能超过 5 MiB。")
                db.execute(
                    """INSERT INTO report_attachments
                       (id, report_id, filename, mime_type, size, sha256, content, created_at)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        uuid4().hex,
                        report_id,
                        filename,
                        item.mime_type,
                        len(raw),
                        hashlib.sha256(raw).hexdigest(),
                        sqlite3.Binary(raw),
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
        return {"id": report_id}

    @app.post("/demo/reports/{rid}/review")
    async def review_report(rid: str, data: ReviewInput, user=Depends(teacher)):
        db = db_factory()
        with db:
            report = db.execute(
                "SELECT * FROM reports WHERE id=?", (rid,)
            ).fetchone()
            if report is None:
                raise HTTPException(404, "周报不存在。")
            updated = db.execute(
                "UPDATE reports SET status=?, feedback=? WHERE id=? AND status='submitted'",
                (data.decision, data.feedback, rid),
            )
            if updated.rowcount != 1:
                raise HTTPException(409, "该版本已经审阅。")
            share_id = None
            if data.share_progress:
                share_id = uuid4().hex
                text = report["progress"][:4000]
                db.execute(
                    "INSERT INTO shares(id, project_id, source_id, text) VALUES (?,?,NULL,?)",
                    (share_id, report["project_id"], text),
                )
                db.execute(
                    "INSERT INTO report_share_sources(share_id, report_id) VALUES (?,?)",
                    (share_id, rid),
                )
        return {"ok": True, "share_id": share_id}

    @app.post("/demo/reports/{rid}/attachment")
    async def download_attachment(
        rid: str, data: AttachmentDownloadInput, user=Depends(actor)
    ):
        report = db_factory().execute(
            _VISIBLE_REPORTS + " AND r.id=:rid", dict(user, rid=rid)
        ).fetchone()
        if report is None:
            raise HTTPException(404, "附件不存在或无权访问。")
        row = db_factory().execute(
            """SELECT id, filename, mime_type, size, content
               FROM report_attachments WHERE id=? AND report_id=?""",
            (data.attachment_id, rid),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "附件不存在。")
        return {
            "id": row["id"],
            "filename": row["filename"],
            "mime_type": row["mime_type"],
            "size": row["size"],
            "data": base64.b64encode(row["content"]).decode("ascii"),
        }
