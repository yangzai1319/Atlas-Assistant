"""Read models and atomic mutations for the project workspace."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import aiosqlite

from app.db.repository import Repository, new_id, utc_now


# Only these projections can supply evidence. Keep file paths, recipients,
# access tokens, approval payloads and full lane histories out of the picker.
SOURCE_QUERIES = {
    "message": """
        SELECT m.message_id AS id, l.title || ' / ' || m.role AS label,
               m.content_md AS excerpt, m.created_at AS source_time
        FROM messages m JOIN lanes l ON l.lane_id=m.lane_id
        WHERE m.role IN ('assistant', 'user')""",
    "media": """
        SELECT asset_id AS id, filename AS label, l1_summary AS excerpt,
               updated_at AS source_time FROM media_assets""",
    "snapshot": """
        SELECT snapshot_id AS id, target_name || ' / ' || status AS label,
               summary AS excerpt, created_at AS source_time FROM ops_snapshots""",
    "draft": """
        SELECT draft_id AS id, subject || ' / v' || current_version AS label,
               body_text AS excerpt, updated_at AS source_time FROM draft_tasks""",
}


async def rows(db: aiosqlite.Connection, sql: str, *args: Any) -> list[dict]:
    return [dict(row) for row in await db.execute_fetchall(sql, args)]


async def sources(db: aiosqlite.Connection, kind: str, q: str = "", ref: str | None = None) -> list[dict]:
    query = SOURCE_QUERIES[kind]
    if ref is not None:
        condition, params = "id = ?", (ref,)
    else:
        condition = "instr(lower(id || ' ' || label || ' ' || excerpt), lower(?)) > 0"
        params = (q,)
    return await rows(db, f"""
        SELECT id, substr(label,1,180) AS label, substr(excerpt,1,400) AS excerpt, source_time
        FROM ({query}) WHERE {condition} ORDER BY source_time DESC, id LIMIT 50
    """, *params)


async def list_projects(repo: Repository) -> list[dict]:
    return await rows(repo.conn, """
        SELECT p.*,
          (SELECT count(*) FROM project_decisions WHERE project_id=p.project_id AND status='pending') AS pending_count,
          (SELECT count(*) FROM project_actions WHERE project_id=p.project_id AND status!='done') AS open_count,
          (SELECT count(*) FROM project_actions WHERE project_id=p.project_id AND status='blocked') AS blocked_count,
          (SELECT count(*) FROM project_evidence WHERE project_id=p.project_id) AS evidence_count
        FROM projects p
        ORDER BY p.status='done', p.updated_at DESC, p.project_id
    """)


SECTIONS = ("milestones", "evidence", "decisions", "actions")


async def detail(db: aiosqlite.Connection, project_id: str) -> dict:
    projects = await rows(db, "SELECT * FROM projects WHERE project_id=?", project_id)
    if not projects:
        raise LookupError("项目不存在")
    data: dict[str, Any] = {"project": projects[0]}
    for section in SECTIONS:
        data[section] = await rows(db, f"""
            SELECT * FROM project_{section} WHERE project_id=? ORDER BY updated_at DESC, id
        """, project_id)
    digests = await rows(db, "SELECT * FROM project_digests WHERE project_id=?", project_id)
    data["digest"] = digests[0] if digests else None
    data["changes"] = await rows(db, """
        SELECT seq, section, item_id, label, created_at FROM project_changes
        WHERE project_id=? ORDER BY seq DESC LIMIT 10
    """, project_id)
    return data


async def save(repo: Repository, project_id: str, section: str, fields: dict,
               actor: str, item_id: str | None = None, expected: str | None = None) -> tuple[dict, dict]:
    """The item, project timestamp, heartbeat input and event commit together.

    Isolate this transaction from commits on the gateway's shared connection.
    Table and column names come exclusively from route constants and model fields.
    """
    root = section == "project"
    table, key = ("projects", "project_id") if root else (f"project_{section}", "id")
    assert root or section in SECTIONS
    editing = item_id is not None
    item_id = item_id or (project_id if root else new_id(section))
    async with aiosqlite.connect(repo.db_path) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA foreign_keys=ON")
        await db.execute("BEGIN IMMEDIATE")
        now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        if not root and not await rows(db, "SELECT 1 FROM projects WHERE project_id=?", project_id):
            raise LookupError("项目不存在")
        if section == "evidence":
            kind, ref = fields["source_type"], fields["source_ref"]
            fields.update(source_label=ref, source_excerpt="", source_time=None)
            if kind != "manual":
                matches = await sources(db, kind, ref=ref)
                if not matches:
                    raise LookupError("来源不存在，请重新选择")
                source = matches[0]
                fields.update(source_label=source["label"], source_excerpt=source["excerpt"],
                              source_time=source["source_time"])
        if fields.get("evidence_id") and not await rows(
            db, "SELECT 1 FROM project_evidence WHERE project_id=? AND id=?", project_id, fields["evidence_id"]
        ):
            raise LookupError("该项目中没有这条证据")

        fields["updated_at"] = now
        if editing:
            existing = await rows(db, f"SELECT updated_at FROM {table} WHERE project_id=? AND {key}=?",
                                  project_id, item_id)
            if not existing:
                raise LookupError("记录不存在")
            if expected is not None and existing[0]["updated_at"] != expected:
                raise ValueError("另一台设备已修改这条记录，请刷新后再编辑")
            assignments = ", ".join(f"{name}=?" for name in fields)
            await db.execute(f"UPDATE {table} SET {assignments} WHERE project_id=? AND {key}=?",
                             (*fields.values(), project_id, item_id))
        else:
            fields.update(project_id=project_id, created_at=now)
            fields[key] = item_id
            await db.execute(f"INSERT INTO {table} ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                             tuple(fields.values()))
        title = fields.get("title") or fields.get("name") or fields["summary"]
        label = ("更新" if editing else "新增") + {
            "project": "项目", "milestones": "里程碑", "decisions": "决策",
            "actions": "行动", "evidence": "证据",
        }[section] + "「" + title[:60] + "」"
        if "status" in fields:
            label += " " + {
                "active": "进行中", "paused": "已暂停", "done": "已完成",
                "pending": "待决定" if section == "decisions" else "待完成",
                "decided": "已决定", "todo": "待办", "blocked": "受阻",
            }[fields["status"]]
        event = await record_change(db, project_id, section, item_id, label, actor, now, repo.insert_event)
        result = await rows(db, f"SELECT * FROM {table} WHERE {key}=?", item_id)
        await db.commit()
        return result[0], event


async def record_change(db, project_id, section, item_id, label, actor, now, insert_event=Repository.insert_event):
    if section != "project":
        await db.execute("UPDATE projects SET updated_at=? WHERE project_id=?", (now, project_id))
    await db.execute("""
        INSERT INTO project_changes(project_id, section, item_id, label, actor, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (project_id, section, item_id, label, actor, now))
    return await insert_event(db, "project.updated", {"project_id": project_id, "section": section})


async def summarize_projects(repo: Repository) -> int:
    """Roll up only new changes. A single statement advances every cursor atomically."""
    cursor = await repo.conn.execute("""
        INSERT INTO project_digests(project_id, last_seq, summary, created_at)
        SELECT recent.project_id, recent.last_seq,
               printf('%d 处变化，最近一项为%s。当前待决定 %d 项，受阻 %d 项。',
                      recent.total, latest.label,
                      (SELECT count(*) FROM project_decisions
                       WHERE project_id=recent.project_id AND status='pending'),
                      (SELECT count(*) FROM project_actions
                       WHERE project_id=recent.project_id AND status='blocked')), ?
        FROM (
            SELECT p.project_id, max(c.seq) AS last_seq, count(*) AS total
            FROM projects p LEFT JOIN project_digests d USING (project_id)
            JOIN project_changes c ON c.project_id=p.project_id AND c.seq > coalesce(d.last_seq, 0)
            GROUP BY p.project_id
        ) recent JOIN project_changes latest ON latest.seq=recent.last_seq
        WHERE true
        ON CONFLICT(project_id) DO UPDATE SET last_seq=excluded.last_seq,
            summary=excluded.summary, created_at=excluded.created_at
    """, (utc_now(),))
    await repo.conn.commit()
    return cursor.rowcount
