"""Authenticated controls for private reminders and internal task templates."""

import json
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field

from app.auth import get_current_actor
from app.autonomy_rules import Policy, Schedule, pattern
from app.db.autonomy import history, put, scan, source_types, state, transaction
from app.db.projects import record_change, rows
from app.db.repository import new_id
from app.projects import Input, Text, Title

router = APIRouter(prefix="/api/v1/autonomy", tags=["autonomy"], dependencies=[Depends(get_current_actor)])
Actor = Annotated[dict, Depends(get_current_actor)]
OPEN = "closed_at IS NULL AND choice IS NULL AND released_at IS NOT NULL"


class Commitment(Input):
    project_id: Title
    person: Title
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
        raise HTTPException(404, "项目不存在")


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
        promises = await rows(db, "SELECT * FROM commitments ORDER BY result!='',due_date")
    return {"projects": projects, "actions": actions, "schedule": schedule, "quiet": schedule.quiet(now()),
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
        await put(db, "schedule", body.model_dump())
        label = (f"UTC 偏移 {body.offset} 分钟 · 晨报 {body.morning} · 免打扰 {body.quiet_start} 至 {body.quiet_end}"
                 f" · 每日 {body.minutes} 分钟 · 算力{'可用' if body.compute_available else '暂停'}")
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
            raise HTTPException(422, "行动须属于当前项目")
        await put(db, pid, body.model_dump())
        label = (f"优先级 {body.priority} · 来源 {'、'.join(body.sources) or '无'}"
                 f" · 关键词 {'、'.join(body.keywords) or '自动提取'} · {len(body.estimates)} 项估时")
        await history(db, now().isoformat(), pid, "policy", "configured", label, actor=actor["sub"])
    return body


@router.post("/commitments", status_code=201)
async def promise(request: Request, body: Commitment, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        await require_project(db, body.project_id)
        cid, stamp = new_id("commitment"), now().isoformat()
        await db.execute("""
            INSERT INTO commitments(id,project_id,person,title,due_date,updated_at) VALUES (?,?,?,?,?,?)
        """, (cid, body.project_id, body.person, body.title, body.due_date.isoformat(), stamp))
        await record_change(db, body.project_id, "commitments", cid, f"向{body.person}承诺「{body.title}」",
                            actor["sub"], stamp)
        await history(db, stamp, body.project_id, "commitment", "promised",
                      f"{body.person} · {body.title} · {body.due_date}", actor=actor["sub"])
    return {"id": cid}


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
        label = f"「{row['title']}」从 {row['due_date']} 改为 {due}"
        await record_change(db, row["project_id"], "commitments", cid, label, actor["sub"], stamp)
        await history(db, stamp, row["project_id"], "commitment", "rescheduled", label, actor=actor["sub"])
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
    return {"id": cid}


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
