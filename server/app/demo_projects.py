"""Project records and local, permission-scoped research reminders for the demo."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from typing import Any, Callable, Literal, Mapping
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.demo_plans import visible_plans

_DAY_ZONE = timezone(timedelta(hours=8))
_TRACKED = {"goal", "milestone", "commitment"}
_LABELS = {"goal": "目标", "milestone": "里程碑", "commitment": "承诺",
           "decision": "决定", "experiment": "实验", "finding": "发现"}
_ROLES = {"teacher", "student"}
User = Mapping[str, Any]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Dated(_Input):
    due: str = Field(default="", pattern=r"^(?:[0-9]{4}-[0-9]{2}-[0-9]{2})?$")

    @field_validator("due")
    @classmethod
    def valid_day(cls, value: str) -> str:
        if value:
            date.fromisoformat(value)
        return value


class Record(_Dated):
    request_id: UUID
    project_id: str = Field(min_length=1, max_length=200)
    kind: Literal["goal", "milestone", "experiment", "finding", "decision", "commitment"]
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=10000)
    owner_id: str | None = Field(default=None, min_length=1, max_length=200)
    meeting_id: str | None = Field(default=None, min_length=1, max_length=200)
    public: StrictBool = False


class FollowUp(_Dated):
    version: int = Field(strict=True, ge=1)
    status: Literal["open", "blocked", "reported", "done"]
    note: str = Field(min_length=1, max_length=4000)


class ReminderAction(_Input):
    id: str = Field(pattern="^[0-9a-f]{32}$")
    acknowledged: StrictBool


def init_projects(db: sqlite3.Connection) -> None:
    db.executescript("""
        CREATE TABLE IF NOT EXISTS research_items(
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
            author_id TEXT NOT NULL REFERENCES members, owner_id TEXT NOT NULL REFERENCES members,
            kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, public INTEGER NOT NULL,
            meeting_id TEXT REFERENCES meetings(task_id), due TEXT NOT NULL, status TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            request_id TEXT NOT NULL, request_hash TEXT NOT NULL, UNIQUE(author_id,request_id),
            CHECK(public=0 OR (owner_id=author_id AND kind!='commitment'))
        );
        CREATE INDEX IF NOT EXISTS research_scope ON research_items(project_id,owner_id);
        CREATE INDEX IF NOT EXISTS research_reports ON reports(project_id,owner_id,created_at DESC)
            WHERE status!='superseded';
        CREATE TABLE IF NOT EXISTS research_history(
            item_id TEXT NOT NULL REFERENCES research_items, version INTEGER NOT NULL,
            teacher INTEGER NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL,
            due TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(item_id,version)
        );
        CREATE TABLE IF NOT EXISTS research_reminders(
            member_id TEXT NOT NULL REFERENCES members, id TEXT NOT NULL, first_seen TEXT NOT NULL,
            acknowledged_on TEXT NOT NULL DEFAULT '', PRIMARY KEY(member_id,id)
        );
        CREATE TABLE IF NOT EXISTS research_since(
            project_id TEXT PRIMARY KEY REFERENCES projects, observed_at TEXT NOT NULL
        );
    """)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _active(db: sqlite3.Connection, user: User) -> bool:
    return user["role"] in _ROLES and bool(db.execute(
        "SELECT 1 FROM members WHERE id=? AND role=?", (user["id"], user["role"])
    ).fetchone())


def _student(db, uid, pid):
    return db.execute("""SELECT 1 FROM membership ms JOIN members m ON m.id=ms.member_id
                         WHERE ms.project_id=? AND ms.member_id=? AND m.role='student'""",
                      (pid, uid)).fetchone()


_MEETINGS = """SELECT t.id,t.project_id,t.created_at
    FROM meetings mt JOIN tasks t ON mt.task_id=t.id JOIN task_links l ON l.task_id=t.id
    WHERE t.owner_id=? AND l.unavailable=0 AND t.status IN ('done','review','answered')
      AND t.project_id IS NOT NULL"""


def _create(db, user, data: Record):
    uid, pid = user["id"], data.project_id
    admin = user["role"] == "teacher"
    owner = data.owner_id or uid
    if not _active(db, user) or not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
        raise HTTPException(403, "请检查课题权限。")
    if not admin and (not _student(db, uid, pid) or data.kind not in ("experiment", "finding")
                      or owner != uid or data.public or data.meeting_id):
        raise HTTPException(403, "学生可在本人课题中记录自己的实验和发现。")
    if owner != uid and (data.kind not in _TRACKED or data.public or not _student(db, owner, pid)):
        raise HTTPException(403, "请为本课题的学生单独分配任务。")
    if data.kind == "commitment" and owner == uid:
        raise HTTPException(422, "请指定负责这项承诺的学生。")
    if data.kind in ("milestone", "commitment") and not data.due:
        raise HTTPException(422, "请填写截止日期。")
    if data.kind not in _TRACKED and data.due:
        raise HTTPException(422, "截止日期适用于目标、里程碑和承诺。")
    if data.meeting_id and (data.kind not in ("decision", "commitment") or not db.execute(
        _MEETINGS + " AND t.id=? AND t.project_id=?", (uid, data.meeting_id, pid)
    ).fetchone()):
        raise HTTPException(404, "请选择本课题可用的组会。")

    digest = sha256(data.model_dump_json().encode()).hexdigest()
    previous = db.execute("SELECT id,request_hash FROM research_items WHERE author_id=? AND request_id=?",
                          (uid, str(data.request_id))).fetchone()
    if previous:
        if previous["request_hash"] != digest:
            raise HTTPException(409, "该请求编号已用于其他记录。")
        return previous["id"]
    item_id, stamp = uuid4().hex, _now().isoformat()
    status = "open" if data.kind in _TRACKED else "done"
    db.execute("""INSERT INTO research_items(id,project_id,author_id,owner_id,kind,title,body,public,
                  meeting_id,due,status,created_at,updated_at,request_id,request_hash)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (item_id, pid, uid, owner, data.kind, data.title, data.body, data.public,
                data.meeting_id, data.due, status, stamp, stamp, str(data.request_id), digest))
    return item_id


def _update(db, user, item_id: str, data: FollowUp):
    row = db.execute("SELECT * FROM research_items WHERE id=?", (item_id,)).fetchone()
    admin = user["role"] == "teacher"
    if not row or not _active(db, user) or (not admin and (
        row["owner_id"] != user["id"] or not _student(db, user["id"], row["project_id"])
    )):
        raise HTTPException(404, "该记录已不可用。")
    if row["kind"] not in _TRACKED or row["version"] != data.version:
        raise HTTPException(409, "记录已更新或已归档，请查看最新内容。")
    due = data.due if "due" in data.model_fields_set else row["due"]
    if not admin and (data.status == "done" or row["status"] in ("reported", "done") or due != row["due"]):
        raise HTTPException(403, "请由教师确认完成、改期或重新开启。")
    if admin and row["status"] == "done" and data.status != "open":
        raise HTTPException(409, "已完成的记录需要先重新开启。")
    if admin and data.status == "reported" and (row["status"] != "reported" or due == row["due"]):
        raise HTTPException(409, "完成回报由负责人提交。")
    if admin and (
        data.status == "done" and row["owner_id"] != user["id"] and row["status"] != "reported"
    ):
        raise HTTPException(409, "请先由负责人提交完成回报。")
    if not due and row["kind"] in ("milestone", "commitment"):
        raise HTTPException(422, "请填写截止日期。")
    stamp = _now().isoformat()
    version = data.version + 1
    db.execute("UPDATE research_items SET status=?,version=?,updated_at=?,due=? WHERE id=?",
               (data.status, version, stamp, due, item_id))
    db.execute("INSERT INTO research_history VALUES (?,?,?,?,?,?,?)",
               (item_id, version, admin, data.status, data.note, due, stamp))
    return {"id": item_id, "version": version}


# Both the state and search projections use the same authorization predicate.
_SCOPE = """(:admin OR ((r.owner_id=:uid OR r.public=1) AND EXISTS (
    SELECT 1 FROM membership ms WHERE ms.member_id=:uid AND ms.project_id=r.project_id
))) AND (:pid='' OR r.project_id=:pid)"""


def _items(db, user, project_id="", *, brief=False):
    args = {"uid": user["id"], "admin": user["role"] == "teacher", "pid": project_id or ""}
    details = "" if brief else """,r.body,r.created_at,
        CASE WHEN :admin THEN r.meeting_id END AS meeting_id"""
    rows = db.execute(f"""SELECT r.id,r.project_id,r.title,r.kind,r.status,r.due,r.version,r.updated_at,
        r.public,CASE WHEN :admin OR r.owner_id=:uid THEN r.owner_id END AS owner_id,
        CASE WHEN :admin OR r.owner_id=:uid THEN m.name END AS owner_name {details}
        FROM research_items r JOIN members m ON m.id=r.owner_id WHERE {_SCOPE}
        ORDER BY r.updated_at DESC,r.rowid DESC""", args)
    items = [dict(row, public=bool(row["public"])) for row in rows]
    if not brief and items:
        by_id = {item["id"]: item for item in items}
        for item in items:
            item["history"] = []
        # An assignment shares its status and deadline, never the teacher's private notes.
        for event in db.execute(f"""SELECT h.* FROM research_history h JOIN research_items r
                                ON r.id=h.item_id WHERE {_SCOPE}
                                AND (:admin OR (r.owner_id=:uid AND h.teacher=0))
                                ORDER BY h.item_id,h.version DESC""", args):
            by_id[event["item_id"]]["history"].append(dict(event, teacher=bool(event["teacher"])))
    return items


def project_documents(db: sqlite3.Connection, user: User, project_id: str | None) -> list[dict]:
    if not _active(db, user):
        return []
    docs = []
    for item in _items(db, user, project_id):
        body = [_LABELS[item["kind"]], item["body"], item["due"]]
        body.extend(h["note"] for h in item["history"])
        docs.append({key: item[key] for key in ("id", "project_id", "title", "updated_at", "owner_id", "version")}
                    | {"body": "\n".join(filter(None, body))})
    return docs


def _reminder_id(*parts) -> str:
    return sha256("\0".join(str(p) for p in parts).encode()).hexdigest()[:32]


def _has_blocker(text: str) -> bool:
    return text.strip(" \r\n\t。.!！").lower() not in {
        "", "无", "暂无", "无困难", "没有", "无卡点", "暂无困难", "无阻塞", "暂无卡点", "-", "无问题", "none", "n/a"
    }


def _overview(db, user, items, now):
    """Compute only from the viewer's slice. Never generate tasks or copy private text to alerts."""
    admin = user["role"] == "teacher"
    uid = user["id"]
    today = now.astimezone(_DAY_ZONE).date()
    since = (now - timedelta(days=7)).isoformat()
    soon = (today + timedelta(days=3)).isoformat()
    week_end = (today + timedelta(days=7)).isoformat()
    alerts = []
    weeks = {}
    args = {"admin": admin, "uid": uid, "since": since}
    for pid, observed in db.execute("""SELECT p.id,s.observed_at FROM projects p
            LEFT JOIN research_since s ON s.project_id=p.id WHERE :admin OR EXISTS (
                SELECT 1 FROM membership WHERE member_id=:uid AND project_id=p.id)""", args):
        weeks[pid] = dict(project_id=pid, submitted=0, members=0, updated=0, completed=0,
                          due=0, last_activity=None, observed=observed)

    def add(kind, pid, key, title, page, priority, item_id=None):
        alerts.append(dict(id=_reminder_id(kind, pid, key), kind=kind, project_id=pid,
                           title=title, page=page, priority=priority, item_id=item_id))

    def deadline(pid, key, title, due, item_id=None):
        if not due or due > soon:
            return
        phase, label, priority = (("overdue", "已逾期", 0) if due < today.isoformat() else
                                  ("today", "今天到期", 0) if due == today.isoformat() else
                                  ("soon", "即将到期", 2))
        add(phase, pid, (key, due), f"{label} · {title} · {due}", "projects" if item_id else "plans",
            priority, item_id)

    def activity(week, stamp):
        week["last_activity"] = max(week["last_activity"] or "", stamp)

    for item in items:
        pid, updated = item["project_id"], item["updated_at"]
        week = weeks[pid]
        activity(week, updated)
        tracked = item["kind"] in _TRACKED
        if updated >= since:
            week["updated"] += 1
            if tracked and item["status"] == "done":
                week["completed"] += 1
        if not tracked or item["status"] == "done" or (not admin and item["owner_id"] != uid):
            continue
        rid = item["id"]
        key = (rid, item["version"])
        title = item["title"]
        if admin and item["owner_id"] != uid:
            title = f'{item["owner_name"]} · {title}'
        if item["status"] == "reported":
            if admin:
                add("review", pid, key, "确认完成回报 · " + title, "projects", 1, rid)
            continue
        if item["status"] == "blocked":
            add("blocked", pid, key, "跟进卡点 · " + title, "projects", 1, rid)
        if today.isoformat() <= item["due"] <= week_end:
            week["due"] += 1
        deadline(pid, key, title, item["due"], rid)

    for plan in visible_plans(db, user):
        if not plan["done"]:
            deadline(plan["project_id"], plan["id"], "个人计划 · " + plan["title"], plan["due"])

    # Only the last two independent reports per current membership count. Superseded
    # versions of one submission must never appear as two consecutive blockers.
    recent = {}
    for row in db.execute("""SELECT ms.project_id,m.id,m.name,r.id AS rid,r.created_at,r.status,r.blockers
        FROM membership ms JOIN members m ON m.id=ms.member_id AND m.role='student'
        LEFT JOIN reports r ON r.id IN (
            SELECT x.id FROM reports x WHERE x.owner_id=ms.member_id AND x.project_id=ms.project_id
              AND x.status!='superseded' ORDER BY x.created_at DESC,x.rowid DESC LIMIT 2)
        WHERE :admin OR ms.member_id=:uid ORDER BY r.created_at DESC,r.rowid DESC""", args):
        recent.setdefault((row["project_id"], row["id"]), []).append(row)

    prepared = set()
    if admin:
        prepared = {row[0] for row in db.execute("""SELECT selected.value FROM meetings mt
            JOIN tasks t ON mt.task_id=t.id JOIN task_links l ON l.task_id=t.id, json_each(mt.report_ids) selected
            WHERE t.owner_id=:uid AND t.created_at>=:since AND l.unavailable=0
                AND t.status NOT IN ('failed','cancelled')""", args)}
    unprepared = {}
    for (pid, member), reports in recent.items():
        latest = reports[0]
        who = latest["name"] + " · " if admin else ""
        week = weeks[pid]
        week["members"] += 1
        rid = latest["rid"]
        if rid:
            activity(week, latest["created_at"])
        if not rid or latest["created_at"] < since:
            add("missing", pid, member, who + "近 7 天未交周报", "reports", 1)
        else:
            week["submitted"] += 1
            if admin and rid not in prepared:
                unprepared.setdefault(pid, []).append(rid)
        if latest["status"] == "revise" and not admin:
            add("revise", pid, rid, "周报待修订", "reports", 1)
        if len(reports) == 2 and all(_has_blocker(r["blockers"]) for r in reports):
            add("persistent", pid, rid, who + "连续两份周报提到困难，需跟进", "reports", 1)
    for pid, ids in unprepared.items():
        add("meeting", pid, sorted(ids), f"备组会 · {len(ids)} 人有新周报", "reports", 2)

    if admin:
        for pid, stamp in db.execute("""SELECT project_id,max(created_at) FROM tasks
                WHERE project_id IS NOT NULL AND status IN ('done','answered','review') GROUP BY project_id"""):
            if stamp:
                activity(weeks[pid], stamp)
    for pid, week in weeks.items():
        observed = week.pop("observed")
        last = week["last_activity"] or observed
        if admin and last and last <= since:
            add("stale", pid, last, "课题已 7 天没有新进展", "projects", 2)

    alerts.sort(key=lambda a: (a["priority"], a["kind"], a["title"], a["id"]))
    return dict(today=today.isoformat(), reminders=alerts, weekly=list(weeks.values()))


def _stored(db, uid):
    return {row["id"]: row for row in db.execute(
        "SELECT id,first_seen,acknowledged_on FROM research_reminders WHERE member_id=?", (uid,)
    )}


def project_state(db: sqlite3.Connection, user: User) -> dict:
    """Login, SSE and polling always see current access and current conditions, without writes."""
    now = _now()
    if not _active(db, user):
        return dict(today=now.astimezone(_DAY_ZONE).date().isoformat(), items=[], meetings=[], reminders=[], weekly=[])
    items = _items(db, user)
    state = _overview(db, user, items, now)
    stored = _stored(db, user["id"])
    for alert in state["reminders"]:
        row = stored.get(alert["id"])
        alert["acknowledged"] = bool(row and row["acknowledged_on"] == state["today"])
        alert["first_seen"] = row["first_seen"] if row else None
    meetings = []
    if user["role"] == "teacher":
        meetings = [dict(row) for row in db.execute(
            _MEETINGS + " ORDER BY t.created_at DESC,t.rowid DESC", (user["id"],)
        )]
    return dict(state, items=items, meetings=meetings)


def _sync_member(db, user, now):
    # Persist only opaque keys and first detection dates. Rehydrate titles from live data.
    uid = user["id"]
    state = _overview(db, user, _items(db, user, brief=True), now)
    current = {a["id"] for a in state["reminders"]}
    existing = set(_stored(db, uid))
    if current == existing:
        return
    with db:
        db.executemany("DELETE FROM research_reminders WHERE member_id=? AND id=?",
                       [(uid, key) for key in existing - current])
        db.executemany("INSERT INTO research_reminders(member_id,id,first_seen) VALUES (?,?,?)",
                       [(uid, key, now.isoformat()) for key in current - existing])


async def _scan(db: sqlite3.Connection):
    now = _now()
    with db:
        db.execute("""INSERT INTO research_since SELECT id,? FROM projects p WHERE NOT EXISTS
                      (SELECT 1 FROM research_since s WHERE s.project_id=p.id)""", (now.isoformat(),))
        db.execute("""DELETE FROM research_reminders WHERE member_id IN
                      (SELECT id FROM members WHERE role NOT IN ('teacher','student'))""")
    users = db.execute("SELECT id,role FROM members WHERE role IN ('teacher','student')").fetchall()
    for user in users:
        if _active(db, user):
            _sync_member(db, user, now)
        # Never yield with a transaction open on the gateway's shared connection.
        await asyncio.sleep(0)


async def watch_projects(db: sqlite3.Connection) -> None:
    while True:
        try:
            await _scan(db)
        except sqlite3.Error:
            logging.getLogger(__name__).exception("项目巡检遇到数据库错误，下轮重试")
        await asyncio.sleep(900)


def register_projects(
    app: FastAPI, actor: Callable[..., Any], teacher: Callable[..., Any],
    db_factory: Callable[[], sqlite3.Connection],
) -> None:
    # Both roles use the same routes. Check the role, owner and current membership in the transaction.
    @app.post("/demo/research")
    async def create_record(data: Record, user=Depends(actor)):
        db = db_factory()
        with db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            return {"id": _create(db, user, data)}

    @app.post("/demo/research/{item_id}/update")
    async def update_record(item_id: str, data: FollowUp, user=Depends(actor)):
        db = db_factory()
        with db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            return _update(db, user, item_id, data)

    @app.post("/demo/research/reminders")
    async def acknowledge(data: ReminderAction, user=Depends(actor)):
        db = db_factory()
        with db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            if not _active(db, user):
                raise HTTPException(403, "请检查当前身份。")
            now = _now()
            state = _overview(db, user, _items(db, user, brief=True), now)
            if not any(a["id"] == data.id for a in state["reminders"]):
                raise HTTPException(404, "这条提醒已解除或不在当前范围。")
            db.execute("""INSERT INTO research_reminders VALUES (?,?,?,?)
                          ON CONFLICT(member_id,id) DO UPDATE SET acknowledged_on=excluded.acknowledged_on
                          WHERE acknowledged_on!=excluded.acknowledged_on""",
                       (user["id"], data.id, now.isoformat(), state["today"] if data.acknowledged else ""))
            return {"ok": True}
