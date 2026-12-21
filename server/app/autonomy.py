"""Authenticated controls for private reminders and internal task templates."""

import asyncio
import json
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field

from app.auth import get_current_actor
from app.autonomy_rules import Policy, Schedule, pattern
from app.db.autonomy import history, put, scan, source_types, state, transaction
from app.db.projects import record_change, rows
from app.db.repository import new_id
from app.projects import Input, Text, Title
from app.people import refresh_student
from app.media.pdf import preview

router = APIRouter(prefix="/api/v1/autonomy", tags=["autonomy"], dependencies=[Depends(get_current_actor)])
Actor = Annotated[dict, Depends(get_current_actor)]
OPEN = "closed_at IS NULL AND choice IS NULL AND released_at IS NOT NULL"


class Commitment(Input):
    project_id: Title
    person: Title
    contact_id: Title | None = None
    direction: Literal["incoming", "outgoing"] = "outgoing"
    title: Title
    due_date: date


class Fulfill(Input):
    result: Text


class Reschedule(Input):
    due_date: date
    updated_at: Title


class Feedback(Input):
    choice: Literal["ack", "dismiss", "snooze", "enable", "save"]
    note: str = Field("", max_length=500)


class RuleSwitch(Input):
    enabled: bool


def now():
    return datetime.now(timezone.utc)


async def require_project(db, pid):
    if not await rows(db, "SELECT 1 FROM projects WHERE project_id=?", pid):
        raise HTTPException(404, "课题不存在")


@router.get("/count")
async def count(request: Request):
    async with transaction(request.app.state.settings, write=False) as db:
        settings = await rows(db, "SELECT value FROM autonomy_state WHERE key='schedule'")
        schedule = Schedule.model_validate_json(settings[0]["value"]) if settings else Schedule()
        if schedule.quiet(now()):
            return {"count": 0}
        return (await rows(db, f"SELECT count(*) AS count FROM autonomy_notices WHERE {OPEN}"))[0]


@router.get("")
async def dashboard(request: Request):
    cfg = request.app.state.settings
    async with transaction(cfg, write=False) as db:
        values = await state(db)
        schedule = Schedule(**values.get("schedule", {}))
        projects = await rows(db, "SELECT project_id, name, status FROM projects ORDER BY name")
        for p in projects:
            p["policy"] = Policy(**values.get(p["project_id"], {}))
        actions = await rows(db, "SELECT project_id,id,title FROM project_actions WHERE status='todo' ORDER BY title")
        notices = await rows(db, f"""
            SELECT id,project_id,kind,title,reason,suggestion,priority,payload,created_at FROM autonomy_notices
            WHERE {OPEN} ORDER BY priority DESC, created_at DESC, id LIMIT 200
        """)
        for n in notices:
            n["payload"] = json.loads(n["payload"])
        rules = await rows(db, """
            SELECT r.notice_id,r.project_id,r.next_due,r.enabled,n.title
            FROM autonomy_rules r JOIN autonomy_notices n ON n.id=r.notice_id ORDER BY r.next_due
        """)
        contacts = await rows(db, "SELECT contact_id,display_name,relationship,addresses_json FROM contacts ORDER BY display_name")
        for contact in contacts:
            contact["addresses"] = json.loads(contact.pop("addresses_json"))
        promises = await rows(db, """SELECT c.*,e.report_id,e.id AS line_id,
                                      coalesce(t.contact_id,r.contact_id,b.contact_id) AS contact_id,
                                      CASE WHEN e.id IS NOT NULL THEN 'incoming'
                                           ELSE coalesce(b.direction,'outgoing') END AS direction FROM commitments c
                                      LEFT JOIN commitment_parties b ON b.commitment_id=c.id
                                      LEFT JOIN report_entries e ON e.record_id=c.id
                                      LEFT JOIN report_entry_targets t ON t.entry_id=e.id
                                      LEFT JOIN weekly_reports r ON e.report_id=r.id
                                      ORDER BY c.result!='',c.due_date='',c.due_date""")
    return {"model_available": cfg.harness_mode == "codex", "contacts": contacts, "projects": projects, "actions": actions, "schedule": schedule, "quiet": schedule.quiet(now()),
            "last": values.get("last"), "sources": source_types(cfg), "plan": values.get("plan", []),
            "notices": notices, "rules": rules, "commitments": promises}


@router.get("/history")
async def timeline(request: Request, before: int | None = Query(None, gt=0)):
    async with transaction(request.app.state.settings, write=False) as db:
        events = await rows(db, """
            SELECT h.*, n.title,n.reason,n.suggestion FROM autonomy_history h
            LEFT JOIN autonomy_notices n ON n.id=h.notice_id
            WHERE (? IS NULL OR h.seq<?) ORDER BY h.seq DESC LIMIT 50
        """, before, before)
    return {"events": events}


@router.post("/scan")
async def check(request: Request):
    await scan(request.app.state.settings)
    return {"ok": True}


@router.put("/schedule")
async def set_schedule(request: Request, body: Schedule, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        # Older clients only send the original calendar fields.
        previous = (await state(db)).get("schedule", {})
        for name in ("silence_days", "desk_limit", "auto_reports", "auto_followup", "auto_compare"):
            if name not in body.model_fields_set and name in previous:
                setattr(body, name, previous[name])
        await put(db, "schedule", body.model_dump())
        if not body.auto_compare:
            await db.execute("UPDATE comparison_jobs SET status='cancelled' WHERE status IN ('pending','running')")
            stamp = now().isoformat()
            closed = await rows(db, """UPDATE autonomy_notices SET closed_at=? WHERE kind='comparison'
                AND closed_at IS NULL AND choice IS NULL AND released_at IS NULL RETURNING id,project_id""", stamp)
            for notice in closed:
                await history(db, stamp, notice["project_id"], "comparison", "closed",
                              "已关闭资料对照", notice["id"], actor=actor["sub"])
        if any(previous.get(k) != getattr(body, k) for k in ("auto_followup", "silence_days", "offset")):
            at = now()
            for contact in await rows(db, "SELECT contact_id FROM contacts WHERE relationship='student'"):
                await refresh_student(db, contact["contact_id"], at, body)
        offset = f"UTC{'+' if body.offset >= 0 else '-'}{abs(body.offset) // 60:02}:{abs(body.offset) % 60:02}"
        label = (f"{offset} · 晨报 {body.morning} · 免打扰 {body.quiet_start} 至 {body.quiet_end}"
                 f" · 每日 {body.minutes} 分钟 · 算力{'可用' if body.compute_available else '暂停'}")
        label += (f" · 静默提醒 {str(body.silence_days)+' 天' if body.silence_days else '关闭'}"
                  f" · 案头 {body.desk_limit} 条 · 周报提取{'开' if body.auto_reports else '关'}"
                  f" · 跟进稿{'开' if body.auto_followup else '关'} · 资料对照{'开' if body.auto_compare else '关'}")
        await history(db, now().isoformat(), None, "schedule", "configured", label, actor=actor["sub"])
    return body


@router.put("/projects/{pid}")
async def set_policy(request: Request, pid: str, body: Policy, actor: Actor):
    cfg = request.app.state.settings
    if set(body.sources) - cfg.autonomy_sources.keys():
        raise HTTPException(422, "请选择服务端已配置的来源")
    async with transaction(cfg) as db:
        await require_project(db, pid)
        allowed = await rows(db, "SELECT id FROM project_actions WHERE project_id=?", pid)
        if set(body.estimates) - {a["id"] for a in allowed}:
            raise HTTPException(422, "行动须属于当前课题")
        await put(db, pid, body.model_dump())
        level = {1:"低", 2:"中", 3:"高"}[body.priority]
        label = (f"优先级 {level} · 来源 {'、'.join(body.sources) or '无'}"
                 f" · 关键词 {'、'.join(body.keywords) or '自动提取'} · {len(body.estimates)} 项估时")
        await history(db, now().isoformat(), pid, "policy", "configured", label, actor=actor["sub"])
    return body


@router.post("/commitments", status_code=201)
async def promise(request: Request, body: Commitment, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        await require_project(db, body.project_id)
        if body.contact_id:
            matches = await rows(db, "SELECT display_name FROM contacts WHERE contact_id=?", body.contact_id)
            if not matches or matches[0]["display_name"] != body.person:
                raise HTTPException(409, "联系人已变化，请重新选择")
        elif body.direction == "incoming":
            raise HTTPException(422, "请选择作出承诺的成员")
        else:
            matches = await rows(db, "SELECT contact_id FROM contacts WHERE display_name=?", body.person)
            if len(matches) > 1:
                raise HTTPException(409, "有同名联系人，请选择具体成员")
            if matches:
                body.contact_id = matches[0]["contact_id"]
        cid, stamp = new_id("commitment"), now().isoformat()
        await db.execute("""
            INSERT INTO commitments(id,project_id,person,title,due_date,updated_at) VALUES (?,?,?,?,?,?)
        """, (cid, body.project_id, body.person, body.title, body.due_date.isoformat(), stamp))
        await db.execute("INSERT INTO commitment_parties VALUES(?,?,?)", (cid, body.contact_id, body.direction))
        label = f"{body.person}承诺" if body.direction == "incoming" else f"我向{body.person}承诺"
        await record_change(db, body.project_id, "commitments", cid, f"{label}「{body.title}」",
                            actor["sub"], stamp)
        await history(db, stamp, body.project_id, "commitment", "promised",
                      f"{body.person} · {body.title} · {body.due_date}", actor=actor["sub"])
        await refresh_student(db, body.contact_id, datetime.fromisoformat(stamp))
    return {"id": cid}


async def refresh_promise(db, cid, stamp):
    linked = await rows(db, """SELECT contact_id FROM commitment_parties WHERE commitment_id=?
        UNION SELECT r.contact_id FROM report_entries e JOIN weekly_reports r ON r.id=e.report_id
        WHERE e.record_id=?""", cid, cid)
    for person in linked:
        await refresh_student(db, person["contact_id"], datetime.fromisoformat(stamp))


@router.put("/commitments/{cid}")
async def reschedule(request: Request, cid: str, body: Reschedule, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        stamp, due = now().isoformat(), body.due_date.isoformat()
        matches = await rows(db, "SELECT * FROM commitments WHERE id=? AND updated_at=? AND result=''",
                             cid, body.updated_at)
        if not matches:
            raise HTTPException(409, "承诺已变化，请刷新后再改期")
        row = matches[0]
        if row["due_date"] == due:
            return {"id": cid}
        await db.execute("UPDATE commitments SET due_date=?,updated_at=? WHERE id=?", (due, stamp, cid))
        label = (f"「{row['title']}」从 {row['due_date']} 改为 {due}" if row["due_date"]
                 else f"「{row['title']}」约定在 {due} 交付")
        await record_change(db, row["project_id"], "commitments", cid, label, actor["sub"], stamp)
        await history(db, stamp, row["project_id"], "commitment", "rescheduled", label, actor=actor["sub"])
        await refresh_promise(db, cid, stamp)
    return {"id": cid}


@router.post("/commitments/{cid}/fulfill")
async def fulfill(request: Request, cid: str, body: Fulfill, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        stamp = now().isoformat()
        updated = await rows(db, """
            UPDATE commitments SET result=?, updated_at=? WHERE id=? AND result='' RETURNING *
        """, body.result, stamp, cid)
        if not updated:
            raise HTTPException(409, "该承诺已兑现或已失效")
        row = updated[0]
        await record_change(db, row["project_id"], "commitments", cid, f"已兑现「{row['title']}」", actor["sub"], stamp)
        await history(db, stamp, row["project_id"], "commitment", "fulfilled",
                      f"{row['title']} · {body.result}", actor=actor["sub"])
        await refresh_promise(db, cid, stamp)
    return {"id": cid}


@router.get("/notices/{nid}/source/{index}")
async def comparison_source(request: Request, nid: str, index: int):
    # The client can only address an existing citation, never submit a filename or arbitrary quote.
    cfg = request.app.state.settings
    async with transaction(cfg, write=False) as db:
        records = await rows(db, """SELECT n.payload,m.storage_path FROM autonomy_notices n
            JOIN project_evidence e ON e.id=json_extract(n.payload,'$.evidence_id') AND e.project_id=n.project_id
            JOIN media_assets m ON m.asset_id=e.source_ref AND m.asset_id=json_extract(n.payload,'$.asset_id')
            WHERE n.id=? AND n.kind='comparison' AND n.closed_at IS NULL AND e.source_type='media'
            AND m.parse_status='ready' AND e.updated_at<=n.created_at AND m.updated_at<=n.created_at""", nid)
    items = json.loads(records[0]["payload"])["items"] if records else []
    if not 0 <= index < len(items):
        raise HTTPException(404, "对照材料已变化")
    item = items[index]
    path = Path(records[0]["storage_path"]).resolve()
    if path.parent != (cfg.media_dir / "blobs").resolve():
        raise HTTPException(404, "原件不可用")
    try:
        if item["page"]:
            png, match = await asyncio.to_thread(preview, path, item["page"], item["quote"])
            return Response(png, media_type="image/png",
                            headers={"Cache-Control":"private, no-store","X-Quote-Match":match})
        with path.open(encoding="utf-8-sig") as stream:
            lines = stream.read(50000).split("\n")
        line = item["line"]
        if not 1 <= line <= len(lines) or item["quote"] not in lines[line-1]:
            raise HTTPException(409, "原件已变化")
        snippet = "\n".join(f"{n:>3}  {lines[n-1]}" for n in range(max(1,line-2),min(len(lines),line+2)+1))
        return Response(snippet, media_type="text/plain", headers={"Cache-Control":"private, no-store"})
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(422, "原件暂时无法预览") from exc


@router.post("/notices/{nid}")
async def choose(request: Request, nid: str, body: Feedback, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        found = await rows(db, f"SELECT * FROM autonomy_notices WHERE id=? AND {OPEN}", nid)
        if not found:
            raise HTTPException(409, "这条提醒已处理或过期，请刷新")
        n = found[0]
        pid, kind, payload = n["project_id"], n["kind"], json.loads(n["payload"])
        at = now()
        stamp = at.isoformat()
        if body.choice == "enable":
            if kind != "candidate":
                raise HTTPException(422, "仅可确认候选规则")
            completed = await rows(db, """
                SELECT a.* FROM project_actions a JOIN projects p USING(project_id)
                WHERE a.project_id=? AND a.status='done' AND p.status='active'
            """, pid)
            if sum(pattern(a) == pattern(payload) for a in completed) < 3:
                raise HTTPException(409, "重复条件已变化，请重新检查")
            schedule = Schedule(**(await state(db)).get("schedule", {}))
            due = schedule.local(at).date() + timedelta(days=7)
            await db.execute("INSERT INTO autonomy_rules VALUES (?,?,?,?,1)", (nid, pid, n["identity"], due.isoformat()))
        elif body.choice == "save":
            if kind not in ("research", "opportunity"):
                raise HTTPException(422, "请选择观察或发现")
            eid = new_id("evidence")
            ref = f"{payload['source']} · {payload['ref']}"
            await db.execute("""
                INSERT INTO project_evidence(id,project_id,source_type,source_ref,source_label,source_excerpt,
                                             source_time,summary,confidence,created_at,updated_at)
                VALUES (?,?,'manual',?,?,?,?,?,'unverified',?,?)
            """, (eid, pid, ref, ref, n["reason"][:400], n["created_at"],
                  (n["title"] + "\n" + n["reason"])[:2000], stamp, stamp))
            await record_change(db, pid, "evidence", eid, f"保存待核对证据「{n['title'][:60]}」", actor["sub"], stamp)
        if body.choice == "snooze":
            until = (at + timedelta(hours=1)).isoformat()
            await db.execute("UPDATE autonomy_notices SET released_at=NULL,snooze_until=? WHERE id=?", (until, nid))
        else:
            await db.execute("UPDATE autonomy_notices SET choice=? WHERE id=?", (body.choice, nid))
        await history(db, stamp, pid, kind, body.choice, body.note, nid, actor["sub"])
    return {"id": nid}


@router.put("/rules/{nid}")
async def toggle(request: Request, nid: str, body: RuleSwitch, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        at = now()
        schedule = Schedule(**(await state(db)).get("schedule", {}))
        due = (schedule.local(at).date() + timedelta(days=7)).isoformat()
        changed = await rows(db, """
            UPDATE autonomy_rules SET enabled=?,next_due=?
            WHERE notice_id=? AND enabled!=? RETURNING project_id
        """, body.enabled, due, nid, body.enabled)
        if not changed:
            raise HTTPException(409, "规则状态已变化，请刷新")
        await history(db, at.isoformat(), changed[0]["project_id"], "candidate",
                      "resumed" if body.enabled else "paused", "", nid, actor["sub"])
    return {"id": nid}
