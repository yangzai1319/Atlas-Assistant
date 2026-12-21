"""Review weekly reports without access to execution or outgoing channels."""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field

from app.auth import get_current_actor
from app.autonomy_rules import Schedule
from app.db.autonomy import dump, put, transaction
from app.db.projects import record_change, rows
from app.db.repository import Repository, new_id, utc_now
from app.harness.codex_client import HarnessBackend
from app.media.pdf import preview, quote_in_page
from app.projects import Input, Title
from app.report_reader import read_report
from app.weekly import WEEKLY, identify

router = APIRouter(prefix="/api/v1", dependencies=[Depends(get_current_actor)])
Actor = Annotated[dict, Depends(get_current_actor)]
KIND = {"progress": "进展", "commitment": "承诺", "blocker": "卡点"}


async def schedule_for(db):
    saved = await rows(db, "SELECT value FROM autonomy_state WHERE key='schedule'")
    return Schedule.model_validate_json(saved[0]["value"]) if saved else Schedule()


async def log(db, rid, action, actor, details, stamp):
    await db.execute("""INSERT INTO audit_log(action,actor,target_id,detail_json,created_at)
                       VALUES(?,?,?,?,?)""", (action, actor, rid, dump(details), stamp))
    return await Repository.insert_event(db, "report.updated", {"id": rid}, f"report:{rid}")


async def prepare_report(cfg, asset, message=None, *, manual=False, harness: HarnessBackend | None = None):
    """Called after parsing or after linking an incoming message, in either order."""
    if not asset or not asset["filename"].lower().endswith(".pdf") or asset["parse_status"] != "ready":
        return None
    async with transaction(cfg, write=False) as db:
        schedule = await schedule_for(db)
        if not manual and not schedule.auto_reports:
            return None
    spans = asset["metadata"].get("page_spans")
    if spans is None:
        return None
    content = await asyncio.to_thread(Path(asset["l2_markdown_path"]).read_text, encoding="utf-8")
    pages = []
    end = 0
    for a, b in spans:
        if type(a) is not int or type(b) is not int or not end <= a <= b <= len(content):
            raise ValueError("PDF 分页位置异常，请重新解析原件")
        pages.append(content[a:b])
        end = b
    async with transaction(cfg, write=False) as db:
        if not message:
            linked = await rows(db, """SELECT m.* FROM external_messages m, json_each(m.media_ids_json) a
                                     WHERE a.value=? ORDER BY m.rowid LIMIT 1""", asset["asset_id"])
            message = linked[0] if linked else {}
        if not manual and not WEEKLY.search(" ".join([
            asset["filename"], (pages or [""])[0][:1000], message.get("subject", ""), message.get("body_text", "")[:200]
        ])):
            return None
        existing = await rows(db, "SELECT * FROM weekly_reports WHERE sha256=?", asset["sha256"])
        old = existing[0] if existing else None
        if old and (not message or old["ext_msg_id"] or old["state"] != "pending" or old["version"] > 1):
            return old["id"]

    # Never hold a database transaction during model inference. The parser and inbox may race.
    if not old:
        rid = new_id("report")
        day = schedule.local(datetime.fromisoformat(message.get("received_at", asset["created_at"]))).date()
        entries, warning, anchor = await read_report(cfg, harness, rid, pages, day)
        valid_entries = []
        for entry in entries:
            page_number, quote, *_ = entry
            if (1 <= page_number <= len(pages) and quote in pages[page_number - 1]
                    and quote_in_page(pages[page_number - 1], quote)):
                valid_entries.append(entry)
            else:
                warning = "。".join(filter(None, [warning, f"第 {page_number} 页有一条引文未能与原文核对，已跳过"]))
        entries = valid_entries

    async with transaction(cfg) as db:
        if not manual and not (await schedule_for(db)).auto_reports:
            return None
        existing = await rows(db, "SELECT * FROM weekly_reports WHERE sha256=?", asset["sha256"])
        if existing:
            old = existing[0]
            if not message or old["ext_msg_id"] or old["state"] != "pending" or old["version"] > 1:
                return old["id"]
        elif old:
            raise ValueError("周报在关联期间已移除，请重新导入")
        contacts = await rows(db, "SELECT contact_id,display_name,addresses_json FROM contacts")
        for person in contacts:
            person["addresses"] = json.loads(person["addresses_json"])
        projects = await rows(db, "SELECT project_id,name,owner FROM projects WHERE status='active'")
        members = await rows(db, "SELECT project_id,contact_id FROM project_members")
        cid, name, pid, basis = identify(pages, asset["filename"], contacts, projects, message, members)
        stamp = utc_now()
        if old:
            await db.execute("""UPDATE weekly_reports SET ext_msg_id=?,contact_id=?,person=?,project_id=?,basis=?,
                               version=version+1, updated_at=? WHERE id=?""",
                             (message["ext_msg_id"], cid, name, pid, basis, stamp, old["id"]))
            await log(db, old["id"], "report.linked", "worker", {"contact": cid, "project": pid}, stamp)
            return old["id"]
        await db.execute("""INSERT INTO weekly_reports(id,sha256,asset_id,ext_msg_id,contact_id,project_id,
                         person,basis,warning,anchor,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (rid, asset["sha256"], asset["asset_id"], message.get("ext_msg_id"), cid, pid,
                          name, basis, warning, anchor, stamp, stamp))
        await db.executemany("""INSERT INTO report_entries(id,report_id,page,quote,kind,summary,due_date)
                               VALUES(?,?,?,?,?,?,?)""", [(new_id("line"), rid, *e) for e in entries])
        await log(db, rid, "report.prepared", "worker", {"count": len(entries), "contact": cid, "project": pid}, stamp)
        return rid


SUMMARY = """
    SELECT r.*, a.filename,p.name AS project_name, d.draft_id,coalesce(m.received_at,r.created_at) AS source_time,
           sum(e.decision='pending') AS pending, sum(e.decision='confirmed') AS confirmed,
           sum(e.decision='pending' AND e.kind='blocker') AS blockers,
           sum(e.decision='pending' AND e.kind='commitment') AS promises,
           min(CASE WHEN e.decision='pending' THEN e.due_date END) AS nearest
    FROM weekly_reports r JOIN media_assets a ON a.asset_id=r.asset_id
    LEFT JOIN projects p ON p.project_id=r.project_id
    LEFT JOIN draft_tasks d ON d.ext_msg_id=r.ext_msg_id
    LEFT JOIN external_messages m ON m.ext_msg_id=r.ext_msg_id
    LEFT JOIN report_entries e ON e.report_id=r.id
"""


async def report_detail(db, rid):
    found = await rows(db, SUMMARY + " WHERE r.id=? GROUP BY r.id", rid)
    if not found:
        raise HTTPException(404, "找不到这份周报")
    report = found[0]
    report["entries"] = await rows(db, """SELECT e.*,coalesce(t.contact_id,r.contact_id) AS contact_id,
        t.project_id AS assigned_project_id,coalesce(t.project_id,r.project_id) AS project_id,
        coalesce(c.display_name,r.person) AS target_person,
        p.name AS target_project_name
        FROM report_entries e JOIN weekly_reports r ON r.id=e.report_id
        LEFT JOIN report_entry_targets t ON t.entry_id=e.id
        LEFT JOIN contacts c ON c.contact_id=coalesce(t.contact_id,r.contact_id)
        LEFT JOIN projects p ON p.project_id=coalesce(t.project_id,r.project_id)
        WHERE e.report_id=? ORDER BY e.rowid""", rid)
    return report


async def muted(db):
    return bool(await rows(db, "SELECT 1 FROM autonomy_state WHERE key='hide_reports' AND value='true'"))


@router.get("/reports")
async def reports(request: Request):
    async with transaction(request.app.state.settings, write=False) as db:
        return {"reports": await rows(db, SUMMARY + " GROUP BY r.id ORDER BY r.state='pending' DESC,r.rowid DESC"),
                "muted": await muted(db), "desk_limit": (await schedule_for(db)).desk_limit}


@router.post("/reports/desk")
async def desk(request: Request):
    """Reserve up to three nonurgent slots per local day, even across restarts and dismissals."""
    async with transaction(request.app.state.settings) as db:
        now = datetime.now(timezone.utc)
        schedule = await schedule_for(db)
        local = schedule.local(now)
        day = local.date().isoformat()
        if schedule.quiet(now):
            return {"reports": [], "notices": []}
        used = {r["target"] for r in await rows(db, "SELECT target FROM desk_exposures WHERE day=?", day)}
        candidates = []
        downrank = False
        if not await muted(db):
            recent = await rows(db, """SELECT state FROM weekly_reports WHERE state!='pending'
                                      ORDER BY updated_at DESC,rowid DESC LIMIT 2""")
            downrank = sum(r["state"] == "ignored" for r in recent) == 2
            for r in await rows(db, SUMMARY + """
              WHERE r.state='pending' AND (r.snooze_until IS NULL OR r.snooze_until<=?)
              GROUP BY r.id ORDER BY (SELECT max(day) FROM desk_exposures WHERE target=r.id), r.rowid""", now.isoformat()):
                score = 4 if r["nearest"] and r["nearest"] <= day else 3 if r["blockers"] else 2
                candidates.append((score - 2 * downrank, r["id"], r))
        for n in await rows(db, """SELECT id,priority FROM autonomy_notices WHERE
                                 (kind IN ('source','research','student_quiet','student_followup','comparison')
                                  OR (kind='review' AND json_extract(payload,'$.report_id') IS NOT NULL))
                                 AND released_at IS NOT NULL AND choice IS NULL AND closed_at IS NULL
                                 ORDER BY created_at"""):
            if n["priority"] < 3:
                candidates.append((n["priority"], n["id"], None))
        show, notices = [], []
        for _, key, report in sorted(candidates, key=lambda item: (item[1] not in used, -item[0])):
            if len(show) + len(notices) >= schedule.desk_limit:
                break
            if key not in used:
                if report and downrank and any(t.startswith("report_") for t in used):
                    continue
                if len(used) >= schedule.desk_limit:
                    continue
                await db.execute("INSERT INTO desk_exposures(day,target) VALUES(?,?)", (day, key))
                used.add(key)
            if report:
                show.append(report)
            else:
                notices.append(key)
        return {"reports": show, "notices": notices}


class Preference(Input):
    muted: bool


@router.put("/reports/preference")
async def preference(request: Request, body: Preference, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        await put(db, "hide_reports", body.muted)
        event = await log(db, "weekly", "report.preference", actor["sub"], body.model_dump(), utc_now())
    await request.app.state.hub.broadcast(event)
    return body


@router.post("/reports/import/{asset_id}")
async def import_report(request: Request, asset_id: str):
    state = request.app.state
    asset = await state.repo.get_media_asset(asset_id)
    if not asset or not asset["filename"].lower().endswith(".pdf"):
        raise HTTPException(404, "请选择 PDF 周报")
    if asset["metadata"].get("page_spans") is None:
        asset = await state.media_parser.parse_asset(asset_id)
    rid = await prepare_report(state.settings, asset, manual=True, harness=state.harness)
    if not rid:
        raise HTTPException(422, "未读到 PDF，请检查密码保护和文件内容")
    return {"id": rid}


@router.get("/reports/{rid}")
async def show_report(request: Request, rid: str):
    async with transaction(request.app.state.settings, write=False) as db:
        return await report_detail(db, rid)


@router.get("/reports/{rid}/source/{line_id}")
async def original_page(request: Request, rid: str, line_id: str):
    found = await rows(request.app.state.repo.conn, """
        SELECT a.storage_path,e.page,e.quote FROM weekly_reports r JOIN report_entries e ON e.report_id=r.id
        JOIN media_assets a ON a.asset_id=r.asset_id AND r.sha256=a.sha256 WHERE r.id=? AND e.id=?
    """, rid, line_id)
    if not found:
        raise HTTPException(404, "找不到引文")
    source = found[0]
    try:
        png, match = await asyncio.to_thread(preview, Path(source["storage_path"]), source["page"], source["quote"])
    except (ValueError, OSError, RuntimeError) as exc:
        raise HTTPException(422, "原页暂时无法预览") from exc
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store", "X-Quote-Match": match})



class Choice(Input):
    id: Title
    action: Literal["confirm", "ignore"]
    kind: Literal["progress", "commitment", "blocker"] | None = None
    summary: str | None = Field(None, min_length=1, max_length=500)
    due_date: date | None = None
    contact_id: Title | None = None
    project_id: Title | None = None


class Review(Input):
    version: int = Field(ge=1)
    operation: Literal["review", "ignore", "later", "restore"] = "review"
    contact_id: Title | None = None
    project_id: Title | None = None
    choices: list[Choice] = Field(default_factory=list, max_length=80)


async def archive(db, report, line, choice, actor, stamp):
    kind = choice.kind or line["kind"]
    text = choice.summary or line["summary"]
    due = None
    if kind == "commitment":
        due = choice.due_date.isoformat() if choice.due_date else (
            line["due_date"] if "due_date" not in choice.model_fields_set else None)
    eid = new_id("evidence")
    pid, person = line["project_id"], line["target_person"]
    label = f"{person} · {report['filename']} · 第 {line['page']} 页"
    await db.execute("""INSERT INTO project_evidence(id,project_id,source_type,source_ref,source_label,source_excerpt,
                     source_time,summary,confidence,created_at,updated_at) VALUES(?,?,'media',?,?,?,?,?,'supported',?,?)""",
                     (eid, pid, report["asset_id"], label, line["quote"], report["source_time"], text, stamp, stamp))
    record = None
    if kind == "commitment":
        record = new_id("commitment")
        await db.execute("""INSERT INTO commitments(id,project_id,person,title,due_date,updated_at) VALUES(?,?,?,?,?,?)""",
                         (record, pid, person, text, due or "", stamp))
    elif kind == "blocker":
        record = new_id("actions")
        await db.execute("""INSERT INTO project_actions(id,project_id,title,status,prerequisite,approval,acceptance,
                         result,evidence_id,created_at,updated_at) VALUES(?,?,?,'blocked',?,'manual',?,'',?,?,?)""",
                         (record, pid, text[:160], text, f"与{person}核对问题是否已解决，记录处理结果。", eid, stamp, stamp))
    await db.execute("""UPDATE report_entries SET decision='confirmed',summary=?,kind=?,due_date=?,evidence_id=?,
                       record_id=?,reviewed_by=?,reviewed_at=? WHERE id=?""",
                     (text, kind, due, eid, record, actor, stamp, line["id"]))
    await db.execute("""INSERT INTO report_entry_targets(entry_id,contact_id,project_id,updated_at)
                       VALUES(?,?,?,?) ON CONFLICT(entry_id) DO UPDATE SET
                       contact_id=excluded.contact_id,project_id=excluded.project_id,updated_at=excluded.updated_at""",
                     (line["id"], line["contact_id"], pid, stamp))
    return await record_change(db, pid, "evidence", eid, f"{person} · {KIND[kind]}「{text[:80]}」", actor, stamp)


@router.post("/reports/{rid}/review")
async def review(request: Request, rid: str, body: Review, actor: Actor):
    stamp, who = datetime.now(timezone.utc).isoformat(), actor["sub"]
    events = []
    async with transaction(request.app.state.settings) as db:
        report = await report_detail(db, rid)
        if report["version"] != body.version:
            raise HTTPException(409, "这份周报已有新处理记录，请刷新后核对")
        pending = {e["id"]: e for e in report["entries"] if e["decision"] == "pending"}
        changes = {}
        if body.operation != "review" and body.choices:
            raise HTTPException(422, "请分别处理整份周报和单条内容")
        if body.operation == "restore":
            count = await db.execute("""UPDATE report_entries SET decision='pending',reviewed_at=NULL,reviewed_by=NULL
                                      WHERE report_id=? AND decision='ignored'""", (rid,))
            if not count.rowcount and report["state"] != "ignored" and not report["snooze_until"]:
                raise HTTPException(409, "没有可恢复的内容")
            status, snooze = "pending", None
        elif report["state"] != "pending":
            raise HTTPException(409, "该周报已经处理")
        elif body.operation == "later":
            schedule = await schedule_for(db)
            local = schedule.local(datetime.now(timezone.utc))
            snooze = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
            status = "pending"
        else:
            choices = body.choices
            if body.operation == "ignore":
                choices = [Choice(id=i, action="ignore") for i in pending]
            elif not choices:
                raise HTTPException(422, "请选择需要核对的内容")
            confirmations = [c for c in choices if c.action == "confirm"]
            if confirmations:
                authors = {c.contact_id for c in confirmations if c.contact_id}
                if body.contact_id:
                    authors.add(body.contact_id)
                if len(authors) > 1:
                    raise HTTPException(422, "一份周报只能选择一位汇报人，请核对各条归属")
                contact_id = next(iter(authors), report["contact_id"])
                if any(e["decision"] == "confirmed" and e["contact_id"] != contact_id for e in report["entries"]):
                    raise HTTPException(409, "已有确认内容，请先撤回原有确认再更换汇报人")
                person = await rows(db, "SELECT display_name FROM contacts WHERE contact_id=?", contact_id)
                if not person:
                    raise HTTPException(422, "请选择汇报人")
                report.update(contact_id=contact_id, person=person[0]["display_name"])
                if body.project_id:
                    if not await rows(db, """SELECT 1 FROM projects WHERE project_id=?
                                      AND (status='active' OR project_id=?)""", body.project_id, report["project_id"]):
                        raise HTTPException(422, "请选择有效的默认课题")
                    report["project_id"] = body.project_id
                default_project = report["project_id"]
            for choice in choices:
                line = pending.pop(choice.id, None)
                if not line:
                    raise HTTPException(409, "记录已处理或与这份周报不符")
                if choice.action == "confirm":
                    project_id = choice.project_id or default_project
                    historical = project_id == line["project_id"]
                    project = await rows(db, "SELECT name,status FROM projects WHERE project_id=?", project_id)
                    if not project or (project[0]["status"] != "active" and not historical):
                        raise HTTPException(422, "请为每条确认内容选择有效课题")
                    line.update(contact_id=contact_id, project_id=project_id, target_person=report["person"])
                    if report["project_id"] is None:
                        report["project_id"] = project_id
                changes[line["id"]] = {"action": choice.action, "original": line["summary"], "kind": line["kind"],
                                        "due_date": line["due_date"], "project": line.get("project_id"),
                                        "contact": line.get("contact_id")}
                if choice.action == "ignore":
                    await db.execute("""UPDATE report_entries SET decision='ignored',reviewed_by=?,reviewed_at=?
                                       WHERE id=?""", (who, stamp, line["id"]))
                else:
                    events.append(await archive(db, report, line, choice, who, stamp))
            snooze = None
            status = "pending" if pending else "reviewed" if events or report["confirmed"] else "ignored"
        await db.execute("""UPDATE weekly_reports SET version=version+1,updated_at=?,state=?,snooze_until=?,
                           contact_id=?,person=?,project_id=? WHERE id=?""",
                         (stamp, status, snooze, report["contact_id"], report["person"], report["project_id"], rid))
        events.append(await log(db, rid, "report." + body.operation, who, {
            "version": body.version, "changes": changes, "project": report["project_id"], "contact": report["contact_id"]
        }, stamp))
        updated = await report_detail(db, rid)
        from app.people import refresh_student
        await refresh_student(db, updated["contact_id"], datetime.fromisoformat(stamp))
    for event in events:
        await request.app.state.hub.broadcast(event)
    return updated


class Retract(Input):
    version: int = Field(ge=1)


@router.post("/reports/{rid}/entries/{line_id}/retract")
async def retract(request: Request, rid: str, line_id: str, body: Retract, actor: Actor):
    stamp, who = datetime.now(timezone.utc).isoformat(), actor["sub"]
    async with transaction(request.app.state.settings) as db:
        report = await report_detail(db, rid)
        if report["version"] != body.version:
            raise HTTPException(409, "这份周报已有新处理记录，请刷新后核对")
        line = next((entry for entry in report["entries"] if entry["id"] == line_id), None)
        if not line or line["decision"] != "confirmed":
            raise HTTPException(409, "这条内容当前没有可撤回的确认")
        pid = line["project_id"]
        found = await rows(db, "SELECT * FROM project_evidence WHERE id=?", line["evidence_id"])
        if not found:
            raise HTTPException(409, "关联证据已变化，请先核对课题记录")
        evidence = found[0]
        if (evidence["updated_at"] != line["reviewed_at"] or evidence["source_excerpt"] != line["quote"]
                or evidence["project_id"] != pid or evidence["summary"] != line["summary"]
                or evidence["source_ref"] != report["asset_id"] or evidence["confidence"] != "supported"):
            raise HTTPException(409, "关联记录已有后续修改，请先在课题记录中人工处理")
        own_action = line["record_id"] if line["kind"] == "blocker" else None
        if await rows(db, """SELECT 1 FROM project_decisions WHERE evidence_id=?
                             UNION ALL SELECT 1 FROM project_actions WHERE evidence_id=? AND id IS NOT ? LIMIT 1""",
                      evidence["id"], evidence["id"], own_action):
            raise HTTPException(409, "这条证据已被其他决策或行动引用，请先在课题中处理引用")
        record = None
        if line["record_id"]:
            table = "commitments" if line["kind"] == "commitment" else "project_actions"
            key = "id"
            found = await rows(db, f"SELECT * FROM {table} WHERE {key}=?", line["record_id"])
            if not found:
                raise HTTPException(409, "关联记录已变化，请先在课题记录中人工处理")
            record = found[0]
            expected_title = line["summary"] if line["kind"] == "commitment" else line["summary"][:160]
            stable = record["updated_at"] == line["reviewed_at"] and record["project_id"] == pid and record["title"] == expected_title
            if line["kind"] == "commitment":
                stable = (stable and record["person"] == line["target_person"] and not record["result"]
                          and record["due_date"] == (line["due_date"] or ""))
            else:
                stable = stable and record["status"] == "blocked" and record["evidence_id"] == line["evidence_id"]
            if not stable:
                raise HTTPException(409, "关联记录已有后续修改，请先在课题记录中人工处理")
        await record_change(db, pid, "evidence", line["evidence_id"],
                            f"撤回周报收录「{line['summary'][:80]}」", who, stamp)
        if record:
            await db.execute(f"DELETE FROM {table} WHERE id=?", (line["record_id"],))
        await db.execute("""UPDATE report_entries SET decision='pending',evidence_id=NULL,record_id=NULL,
                           reviewed_by=NULL,reviewed_at=NULL WHERE id=?""", (line_id,))
        await db.execute("DELETE FROM report_entry_targets WHERE entry_id=?", (line_id,))
        await db.execute("DELETE FROM project_evidence WHERE id=?", (line["evidence_id"],))
        remaining = await rows(db, "SELECT count(*) AS count FROM report_entries WHERE report_id=? AND decision='pending'", rid)
        await db.execute("UPDATE weekly_reports SET version=version+1,state='pending',snooze_until=NULL,updated_at=? WHERE id=?",
                         (stamp, rid))
        event = await log(db, rid, "report.retract", who, {"entry": line_id, "evidence": line["evidence_id"],
                "record": line["record_id"], "remaining_pending": remaining[0]["count"]}, stamp)
        updated = await report_detail(db, rid)
        from app.people import refresh_student
        await refresh_student(db, updated["contact_id"], datetime.fromisoformat(stamp))
    await request.app.state.hub.broadcast(event)
    return updated
