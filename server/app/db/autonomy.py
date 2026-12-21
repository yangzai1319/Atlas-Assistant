"""Durable heartbeat, reminders and human-confirmed weekly task templates."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import aiosqlite

from app.autonomy_rules import Notice, Policy, Schedule, allocate, evaluate
from app.autonomy_sources import collect
from app.config import Settings
from app.db.projects import detail, record_change, rows
from app.db.repository import Repository, new_id


@asynccontextmanager
async def transaction(cfg: Settings, *, write=True):
    async with aiosqlite.connect(cfg.db_path, timeout=10) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA foreign_keys=ON")
        await db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        await db.commit()


def dump(value):
    return json.dumps(value, ensure_ascii=False)


async def put(db, key, value):
    await db.execute("INSERT OR REPLACE INTO autonomy_state(key,value) VALUES (?,?)", (key, dump(value)))


async def state(db):
    return {r["key"]: json.loads(r["value"]) for r in await rows(db, "SELECT * FROM autonomy_state")}


async def history(db, now, pid, kind, action, detail_text, notice_id=None, actor="worker"):
    lane = f"autonomy:{kind}:{pid or 'all'}"
    await db.execute("""
        INSERT INTO autonomy_history(notice_id,project_id,lane_id,actor,action,detail,created_at)
        VALUES (?,?,?,?,?,?,?)
    """, (notice_id, pid, lane, actor, action, detail_text, now))


def source_types(cfg):
    return {k: "log" if v.startswith("log:") else "feed" if v.startswith("feed:") else "invalid"
            for k, v in cfg.autonomy_sources.items()}


async def run_rules(db, today, stamp):
    rules = await rows(db, """
        SELECT r.*, n.payload FROM autonomy_rules r JOIN autonomy_notices n ON n.id=r.notice_id
        JOIN projects p ON p.project_id=r.project_id
        WHERE r.enabled=1 AND r.next_due<=? AND p.status='active'
    """, today.isoformat())
    for rule in rules:
        pid, nid = rule["project_id"], rule["notice_id"]
        task = json.loads(rule["payload"])
        outstanding = await rows(db, """
            SELECT 1 FROM project_actions WHERE project_id=? AND title=? AND status!='done'
        """, pid, task["title"])
        if outstanding:
            await history(db, stamp, pid, "candidate", "skipped", "仍有同名未完成行动", nid)
        else:
            aid = new_id("actions")
            await db.execute("""
                INSERT INTO project_actions(id,project_id,title,status,prerequisite,approval,acceptance,
                                            result,created_at,updated_at)
                VALUES (?,?,?,'todo',?,?,?,'',?,?)
            """, (aid, pid, task["title"], task["prerequisite"], task["approval"],
                  task["acceptance"], stamp, stamp))
            await record_change(db, pid, "actions", aid, f"按周创建待办「{task['title']}」", "worker", stamp)
            await history(db, stamp, pid, "candidate", "created", aid, nid)
        await db.execute("UPDATE autonomy_rules SET next_due=? WHERE notice_id=?",
                         ((today + timedelta(days=7)).isoformat(), nid))


async def report(db, kind, local, items, plan, projects):
    today = local.date()
    weekly = kind == "weekly"
    period = today - timedelta(days=today.weekday()) if weekly else today
    # Count changes since the last actual issue, across restarts and delayed heartbeats.
    prev = await rows(db, """
        SELECT created_at,payload FROM autonomy_notices WHERE kind=? ORDER BY created_at DESC LIMIT 1
    """, kind)
    since = prev[0]["created_at"] if prev else (
        local - timedelta(days=7 if weekly else 1)).astimezone(timezone.utc).isoformat()
    cursor = json.loads(prev[0]["payload"])["last_seq"] if prev else None
    latest = (await rows(db, "SELECT coalesce(max(seq),0) AS seq FROM project_changes"))[0]["seq"]
    changes = await rows(db, """
        SELECT p.name, count(*) AS total, max(c.seq), c.label FROM project_changes c
        JOIN projects p USING(project_id) WHERE c.seq>? AND (? IS NOT NULL OR c.created_at>?)
        GROUP BY p.project_id ORDER BY max(c.seq) DESC
    """, cursor or 0, cursor, since)
    lines = [f"{r['name']} · {r['label']}" for r in changes]
    if not lines:
        lines.append("本期没有课题记录变化。")
    for p in projects:
        if p["pending"]:
            lines.append(f"{p['name']} · 待决定 {p['pending']} 项，先看「{p['pending_title']}」")
    names = {p["project_id"]: p["name"] for p in projects}
    important = sorted((n for n in items if n.project_id and n.priority >= 2), key=lambda n: -n.priority)
    if important:
        lines.append(f"需关注 {len(important)} 项")
        lines.extend(f"{names[n.project_id]} · {n.title}" for n in important[:5])
    focus = [f"{names[t['project_id']]} · {t['title']}（{t['minutes']} 分钟）"
             for t in plan if not t["deferred"]][:3]
    if important and important[0].priority == 3:
        focus.insert(0, important[0].title)
    title = "每周回顾" if weekly else "今日晨报"
    return Notice(None, kind, period.isoformat(), 2, f"{title} · {today}", "\n".join(lines),
                  "优先处理 " + " → ".join(focus) if focus else "今天暂无可排入的行动，请核对课题和资源。",
                  {"since": since, "last_seq": latest})


async def reconcile(db, stamp, items, quiet, unavailable, *, student_id=None):
    live = {n["identity"]: n for n in await rows(db, """
        SELECT id,identity,kind,project_id,payload,snooze_until FROM autonomy_notices
        WHERE closed_at IS NULL AND kind NOT IN ('daily','weekly','opportunity','comparison')
          AND (? IS NULL OR (kind IN ('student_quiet','student_followup')
            AND json_extract(payload,'$.contact_id')=?))
    """, student_id, student_id)}
    wanted = {n.identity: n for n in items}
    deferred_reviews = {}
    for key, old in live.items():
        if key in wanted:
            continue
        if old["kind"] == "review" and old["snooze_until"]:
            deferred_reviews[json.loads(old["payload"])["decision_id"]] = old["snooze_until"]
        if old["kind"] == "research" and (old["project_id"], json.loads(old["payload"])["source"]) in unavailable:
            continue  # A failed read gives no evidence of recovery.
        await db.execute("UPDATE autonomy_notices SET closed_at=? WHERE id=?", (stamp, old["id"]))
        await history(db, stamp, old["project_id"], old["kind"], "closed", "触发条件已变化", old["id"])
    for key, notice in wanted.items():
        if key in live:
            if notice.kind in ("student_quiet", "student_followup") and live[key]["payload"] != dump(notice.payload):
                await db.execute("""UPDATE autonomy_notices SET title=?,reason=?,suggestion=?,payload=?
                    WHERE id=? AND choice IS NULL""", (notice.title, notice.reason, notice.suggestion,
                                                       dump(notice.payload), live[key]["id"]))
            continue
        nid = new_id("notice")
        until = deferred_reviews.get(notice.payload.get("decision_id"))
        inserted = await db.execute("""
            INSERT INTO autonomy_notices(id,project_id,kind,identity,priority,title,reason,suggestion,payload,
                                         created_at,snooze_until)
            VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(identity) WHERE closed_at IS NULL DO NOTHING
        """, (nid, notice.project_id, notice.kind, key, notice.priority, notice.title,
              notice.reason, notice.suggestion, dump(notice.payload), stamp, until))
        if inserted.rowcount:
            await history(db, stamp, notice.project_id, notice.kind, "suggested", notice.title, nid)

    if not quiet:
        pending = await rows(db, """
            UPDATE autonomy_notices SET released_at=?, snooze_until=NULL
            WHERE closed_at IS NULL AND choice IS NULL AND released_at IS NULL
              AND (snooze_until IS NULL OR snooze_until<=?)
              AND (? IS NULL OR (kind IN ('student_quiet','student_followup')
                AND json_extract(payload,'$.contact_id')=?))
            RETURNING id,kind,project_id
        """, stamp, stamp, student_id, student_id)
        for n in pending:
            lane = f"autonomy:{n['kind']}:{n['project_id'] or 'all'}"
            await Repository.insert_event(db, "autonomy.ready", n, lane)


async def scan(cfg: Settings, now: datetime | None = None):
    """Collect outside the writer lock. Discard out-of-order results from concurrent scans."""
    started = now or datetime.now(timezone.utc)
    async with transaction(cfg, write=False) as db:
        before = await state(db)
        active = await rows(db, "SELECT project_id FROM projects WHERE status='active'")
    aliases = {a for p in active for a in before.get(p["project_id"], {}).get("sources", [])}
    signals = await collect({k: v for k, v in cfg.autonomy_sources.items() if k in aliases})
    async with transaction(cfg) as db:
        stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="microseconds")
        current = await state(db)
        if current.get("last") and datetime.fromisoformat(current["last"]["started"]) > started:
            return
        schedule = Schedule(**current.get("schedule", {}))
        local = schedule.local(started)
        today = local.date()
        await run_rules(db, today, stamp)
        projects = await rows(db, """
            SELECT p.project_id,p.name,p.status,count(d.id) AS pending,min(d.title) AS pending_title
            FROM projects p LEFT JOIN project_decisions d ON d.project_id=p.project_id
             AND d.status='pending' AND p.status='active' GROUP BY p.project_id ORDER BY p.name
        """)
        items, tasks, unavailable = [], [], set()
        rules = {r["identity"] for r in await rows(db, "SELECT identity FROM autonomy_rules")}
        for project in projects:
            pid = project["project_id"]
            policy = Policy(**current.get(pid, {}))
            if project["status"] == "active":
                for alias in policy.sources:
                    if not isinstance(signals.get(alias), list):
                        unavailable.add((pid, alias))
            data = await detail(db, pid)
            promises = await rows(db, """SELECT c.*,e.report_id,b.direction FROM commitments c
                                       LEFT JOIN commitment_parties b ON b.commitment_id=c.id
                                       LEFT JOIN report_entries e ON e.record_id=c.id
                                       WHERE c.project_id=? AND c.result=''""", pid)
            notices, work = evaluate(data, promises, policy, local, signals, source_types(cfg))
            items.extend(n for n in notices if n.kind != "candidate" or n.identity not in rules)
            tasks.extend(work)
        from app.people import student_notices
        items.extend(await student_notices(db, local, schedule))
        plan = allocate(tasks, schedule)
        if plan != current.get("plan", []):
            await put(db, "plan", plan)
            names = {p["project_id"]: p["name"] for p in projects}
            snapshot = "\n".join(f"{names[t['project_id']]} · {t['title']}（{t['minutes']} 分钟）"
                                 f" · {t['deferred'] or t['reason']}" for t in plan)
            await history(db, stamp, None, "plan", "planned", snapshot or "暂无待办")
        if projects and local.strftime("%H:%M") >= schedule.morning:
            monday = (today - timedelta(days=today.weekday())).isoformat()
            for kind, period in (("daily", today.isoformat()), ("weekly", monday)):
                if kind == "weekly" and today.weekday() != 0 and "weekly" not in current:
                    if current.get("daily", monday) >= monday:
                        continue
                if current.get(kind) != period:
                    items.append(await report(db, kind, local, items, plan, projects))
                    await put(db, kind, period)
        await reconcile(db, stamp, items, schedule.quiet(datetime.fromisoformat(stamp)), unavailable)
        await put(db, "last", {"started": started.isoformat(), "finished": stamp,
                               "sources": {k: len(v) if isinstance(v, list) else v for k, v in signals.items()}})
