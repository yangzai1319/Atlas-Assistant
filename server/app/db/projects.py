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
        SELECT m.message_id AS id, l.title || ' / ' || CASE m.role WHEN 'user' THEN '我' ELSE 'Atlas' END AS label,
               m.content_md AS excerpt, m.created_at AS source_time
        FROM messages m JOIN lanes l ON l.lane_id=m.lane_id
        WHERE m.role IN ('assistant', 'user')""",
    "media": """
        SELECT asset_id AS id, filename AS label, l1_summary AS excerpt,
               updated_at AS source_time FROM media_assets""",
    "snapshot": """
        SELECT snapshot_id AS id, target_name || ' / ' || CASE status WHEN 'healthy' THEN '正常'
               WHEN 'critical' THEN '异常' WHEN 'warning' THEN '需留意' ELSE '待核对' END AS label,
               summary AS excerpt, created_at AS source_time FROM ops_snapshots""",
    "draft": """
        SELECT draft_id AS id, subject || ' / 第 ' || current_version || ' 版' AS label,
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
          (SELECT label FROM project_changes WHERE project_id=p.project_id ORDER BY seq DESC LIMIT 1) AS latest_change,
          (SELECT count(*) FROM project_decisions WHERE project_id=p.project_id AND status='pending') AS pending_count,
          (SELECT count(*) FROM project_actions WHERE project_id=p.project_id AND status!='done') AS open_count,
          (SELECT count(*) FROM project_actions WHERE project_id=p.project_id AND status='blocked') AS blocked_count,
          (SELECT count(*) FROM project_evidence WHERE project_id=p.project_id) AS evidence_count
        FROM projects p
        ORDER BY p.status='done', p.updated_at DESC, p.project_id
    """)


async def desk_items(repo: Repository) -> list[dict]:
    """Only open items, with enough context to choose what to review. One consistent read."""
    return await rows(repo.conn, """
        SELECT i.*, p.name, p.owner FROM (
          SELECT d.project_id, d.id, 'decisions' AS section, d.title, d.updated_at,
                 coalesce(nullif(d.rationale,''), e.summary, '') AS detail, NULL AS due_date
          FROM project_decisions d LEFT JOIN project_evidence e
            ON e.project_id=d.project_id AND e.id=d.evidence_id
          WHERE d.status='pending'
          UNION ALL
          SELECT project_id, id, 'actions', title, updated_at, prerequisite, NULL
          FROM project_actions WHERE status='blocked'
          UNION ALL
          SELECT project_id, id, 'milestones', title, updated_at, '', due_date
          FROM project_milestones WHERE status='pending' AND due_date IS NOT NULL
        ) i JOIN projects p USING(project_id)
        WHERE p.status='active' ORDER BY i.updated_at, i.id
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
    links = {r["evidence_id"]: r for r in await rows(db, """
        SELECT e.evidence_id,e.report_id,e.id AS line_id,e.page,e.kind,e.record_id
        FROM report_entries e JOIN project_evidence p ON p.id=e.evidence_id WHERE p.project_id=?
    """, project_id)}
    for evidence in data["evidence"]:
        if evidence["id"] in links:
            evidence["report"] = links[evidence["id"]]
    digests = await rows(db, "SELECT * FROM project_digests WHERE project_id=?", project_id)
    data["digest"] = digests[0] if digests else None
    data["changes"] = await rows(db, """
        SELECT seq, section, item_id, label, created_at FROM project_changes
        WHERE project_id=? ORDER BY seq DESC LIMIT 10
    """, project_id)
    return data


async def save(repo: Repository, project_id: str, section: str, fields: dict,
               actor: str, item_id: str | None = None, expected: str | None = None,
               *, model_available: bool = False) -> tuple[dict, dict]:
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
            if editing and await rows(db, "SELECT 1 FROM report_entries WHERE evidence_id=?", item_id):
                raise ValueError("已归档周报保留审核时的原文，请另添更正记录")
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
        owner_changed = False
        if editing:
            columns = "updated_at,owner" if root else "updated_at"
            existing = await rows(db, f"SELECT {columns} FROM {table} WHERE project_id=? AND {key}=?",
                                  project_id, item_id)
            if not existing:
                raise LookupError("记录不存在")
            if expected is not None and existing[0]["updated_at"] != expected:
                raise ValueError("另一台设备已修改这条记录，请刷新后再编辑")
            owner_changed = root and existing[0]["owner"] != fields["owner"]
            assignments = ", ".join(f"{name}=?" for name in fields)
            await db.execute(f"UPDATE {table} SET {assignments} WHERE project_id=? AND {key}=?",
                             (*fields.values(), project_id, item_id))
        else:
            fields.update(project_id=project_id, created_at=now)
            fields[key] = item_id
            await db.execute(f"INSERT INTO {table} ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                             tuple(fields.values()))
        if model_available and section == "evidence" and not editing and fields["source_type"] == "media":
            await db.execute("""INSERT INTO comparison_jobs(evidence_id,created_at,updated_at)
                SELECT ?,?,? FROM autonomy_state WHERE key='schedule'
                AND json_extract(value,'$.auto_compare')=1""", (item_id, now, now))
        label = change_label(section, fields, editing)
        if owner_changed:
            section, label = "owner", "课题负责人改为「" + fields["owner"] + "」"
        event = await record_change(db, project_id, section, item_id, label, actor, now, repo.insert_event)
        result = await rows(db, f"SELECT * FROM {table} WHERE {key}=?", item_id)
        await db.commit()
        return result[0], event


def change_label(section: str, fields: dict, editing: bool) -> str:
    text = " ".join((fields.get("title") or fields.get("name") or fields["summary"]).split())
    title = text[:60] + ("…" if len(text) > 60 else "")
    status = fields.get("status")
    if section == "project":
        if not editing:
            return f"建立课题「{title}」"
        return {"paused": "课题已暂停", "done": "课题已完成"}.get(status, "课题信息已更新")
    if section == "evidence":
        return f"收录了「{title}」"
    if section == "decisions":
        if status == "pending":
            return f"待决定「{title}」"
        return f"「{title}」已决定，{fields['outcome'][:80]}"
    if status == "done":
        return f"已完成「{title}」"
    if section == "milestones":
        if fields.get("due_date"):
            day = datetime.fromisoformat(fields["due_date"])
            return f"「{title}」计划在 {day.year} 年 {day.month} 月 {day.day} 日完成"
        return f"记录了节点「{title}」"
    if status == "blocked":
        return f"「{title}」受阻，{fields['prerequisite'][:80]}"
    return f"待办「{title}」"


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
               printf('%s。%s%s本次共 %d 处变化。',
                      rtrim(latest.label, '。'),
                      coalesce((SELECT '受阻 ' || count(*) || ' 项。'
                                FROM project_actions WHERE project_id=recent.project_id
                                AND status='blocked' HAVING count(*)>0), ''),
                      coalesce((SELECT '待决定「' || title || '」。' FROM project_decisions
                                WHERE project_id=recent.project_id AND status='pending' AND id!=latest.item_id
                                ORDER BY updated_at, id LIMIT 1), ''), recent.total), ?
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
