"""Meeting briefs and unsent suggestions, using the same evidence and local calendar."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request

from app.auth import get_current_actor
from app.autonomy_rules import Notice, Schedule, relevant_terms
from app.db.autonomy import reconcile, transaction
from app.db.projects import record_change, rows

router = APIRouter(prefix="/api/v1", dependencies=[Depends(get_current_actor)])


async def schedule_for(db):
    row = await rows(db, "SELECT value FROM autonomy_state WHERE key='schedule'")
    return Schedule.model_validate_json(row[0]["value"]) if row else Schedule()


def excerpt(text, size=62):
    clean = " ".join(text.split()).rstrip("。！!，,")
    return clean[:size] + ("…" if len(clean) > size else "")


def related_update(promise, updates):
    """A possible hand-in requires manual verification. Never change the promise here."""
    terms = relevant_terms(promise['title']) - {'下周', '本周', '提交', '发给', '完成', '计划', '之前', 'the', 'and', 'submit', 'will'}
    since = datetime.fromisoformat(promise['reported_at'] or promise['updated_at'])
    for item in updates:
        if datetime.fromisoformat(item['at']) < since or (
            promise['ext_msg_id'] and item.get('message_id') == promise['ext_msg_id']
        ):
            continue
        if item.get('project_id') and (item['project_id'] != promise['project_id'] or item['report_id'] == promise['report_id']):
            continue
        text = item['label'] + ' ' + item['excerpt']
        shared = terms & relevant_terms(re.sub(r'(?i)\.(pdf|png|csv|xlsx|zip|jpg|docx)\b', '', text))
        if not shared or (len(shared) == 1 and len(terms) > 1 and len(next(iter(shared))) < 4):
            continue
        negative = re.search(r'没|尚未|未能|还未|未交|未发|未完成|失败|延期|推迟|稍后|明天|还差|\b(not|pending|tomorrow|delayed)\b', text, re.I)
        sent = item['kind'] == '文件' or re.search(r'见附件|已(?:经)?(?:发|提|上|交|补交|附|完成)|附上|补交|\b(attached|uploaded|submitted)\b', text, re.I)
        return dict(href=item['href'], label=item['label'], at=item['at'], possible_delivery=bool(sent and not negative))
    return None


async def brief(db, contact, local, schedule):
    cid, name = contact["contact_id"], contact["display_name"]
    # Only unambiguous names may connect old, free-text ownership records.
    projects = await rows(db, """
        SELECT p.project_id,p.name,p.status,p.goal,p.updated_at,p.created_at,
          m.joined_at,
          (SELECT created_at FROM project_changes h WHERE h.project_id=p.project_id AND h.section='owner'
            ORDER BY seq DESC LIMIT 1) AS assigned_at,
          (p.owner=? AND (SELECT count(*) FROM contacts WHERE display_name=p.owner)=1) AS owned,
          (SELECT label FROM project_changes h WHERE h.project_id=p.project_id ORDER BY seq DESC LIMIT 1) AS latest
        FROM projects p LEFT JOIN project_members m ON m.project_id=p.project_id AND m.contact_id=?
        WHERE owned OR m.joined_at IS NOT NULL OR p.project_id IN (
            SELECT t.project_id FROM report_entry_targets t JOIN report_entries e ON e.id=t.entry_id
              WHERE t.contact_id=? AND e.decision='confirmed'
            UNION SELECT project_id FROM weekly_reports WHERE contact_id=? AND state!='ignored'
            UNION SELECT project_id FROM commitments c JOIN commitment_parties b ON b.commitment_id=c.id
              WHERE b.contact_id=?)
        ORDER BY p.status='active' DESC, p.updated_at DESC""", name, cid, cid, cid, cid)
    active = {p["project_id"] for p in projects if p["status"] == "active"}
    reports = await rows(db, """SELECT r.id,r.asset_id,a.filename,r.state,coalesce(m.received_at,r.created_at) AS created_at,r.updated_at,r.project_id
        FROM weekly_reports r JOIN media_assets a ON a.asset_id=r.asset_id
        LEFT JOIN external_messages m ON m.ext_msg_id=r.ext_msg_id
        WHERE r.contact_id=? AND r.state!='ignored' ORDER BY created_at DESC""", cid)
    entries = await rows(db, """SELECT e.id,e.report_id,e.page,e.quote,e.kind,e.summary,e.due_date,e.decision,
        e.record_id,coalesce(m.received_at,r.created_at) AS report_date,p.project_id,p.name AS project_name,a.status AS action_status
        FROM report_entries e JOIN weekly_reports r ON r.id=e.report_id
        LEFT JOIN external_messages m ON m.ext_msg_id=r.ext_msg_id
        LEFT JOIN report_entry_targets t ON t.entry_id=e.id
        LEFT JOIN projects p ON p.project_id=coalesce(t.project_id,r.project_id)
        LEFT JOIN project_actions a ON a.id=e.record_id
        WHERE coalesce(t.contact_id,r.contact_id)=? AND e.decision!='ignored'
        ORDER BY report_date DESC,e.rowid""", cid)
    commitments = await rows(db, """SELECT c.*,p.name AS project_name,e.report_id,e.id AS line_id,e.quote,e.page,
            coalesce(m.received_at,r.created_at) AS reported_at,r.ext_msg_id,
            CASE WHEN e.id IS NOT NULL THEN 'incoming' ELSE b.direction END AS direction
        FROM commitments c JOIN projects p ON p.project_id=c.project_id
        LEFT JOIN report_entries e ON e.record_id=c.id
        LEFT JOIN report_entry_targets t ON t.entry_id=e.id
        LEFT JOIN weekly_reports r ON r.id=e.report_id
        LEFT JOIN external_messages m ON m.ext_msg_id=r.ext_msg_id
        LEFT JOIN commitment_parties b ON b.commitment_id=c.id
        WHERE coalesce(t.contact_id,r.contact_id,b.contact_id)=?
        ORDER BY c.result!='',c.due_date='',c.due_date,c.updated_at DESC""", cid)
    activity = await rows(db, """
        SELECT '来信' AS kind,coalesce(nullif(m.subject,''),'无主题邮件') AS label,
               substr(m.body_text,1,160) AS excerpt,m.received_at AS at,
               coalesce('#inbox/'||d.draft_id,'#inbox') AS href,m.ext_msg_id AS message_id
        FROM external_messages m LEFT JOIN draft_tasks d USING(ext_msg_id)
        WHERE m.contact_id=? AND m.sender_address!=''
        UNION ALL
        SELECT '文件',a.filename,substr(m.body_text,1,160),m.received_at,'#media/'||a.asset_id,m.ext_msg_id
        FROM external_messages m JOIN json_each(m.media_ids_json) x JOIN media_assets a ON a.asset_id=x.value
        WHERE m.contact_id=? AND m.sender_address!='' AND NOT EXISTS (
          SELECT 1 FROM weekly_reports r WHERE r.asset_id=a.asset_id AND r.contact_id=m.contact_id)
        ORDER BY at DESC,kind DESC LIMIT 40""", cid, cid)
    updates = activity + [dict(kind='周报', label=e['summary'], excerpt=e['quote'], at=e['report_date'],
                              href=f"#reports/{e['report_id']}/{e['id']}", project_id=e['project_id'], report_id=e['report_id'])
                          for e in entries if e['decision'] == 'confirmed' and e['kind'] == 'progress']
    updates.sort(key=lambda item: datetime.fromisoformat(item['at']), reverse=True)
    activity.extend(dict(kind="周报", label=r["filename"], excerpt="", at=r["created_at"],
                         href="#reports/"+r["id"]) for r in reports)
    # Shared project changes give context, but do not establish that a particular student checked in.
    personal = sorted(activity, key=lambda item: datetime.fromisoformat(item["at"]), reverse=True)
    blockers = []
    if projects:
        params = [p["project_id"] for p in projects]
        ids = ",".join("?" for _ in params)
        activity.extend(await rows(db, f"""
            SELECT '课题记录' AS kind,label,'' AS excerpt,created_at AS at,'#projects/'||project_id AS href
            FROM project_changes WHERE project_id IN ({ids}) AND actor!='worker'
              AND section!='commitments' AND NOT EXISTS (
                SELECT 1 FROM report_entries e WHERE e.evidence_id=project_changes.item_id)
            UNION ALL
            SELECT '讨论',l.title,substr(m.content_md,1,160),m.created_at,'#chat/'||l.lane_id
              FROM lanes l JOIN messages m ON m.lane_id=l.lane_id
              WHERE l.lane_type='chat' AND l.status='active' AND m.role='user'
                AND json_extract(l.metadata_json,'$.project_id') IN ({ids})
            ORDER BY at DESC LIMIT 40""", *params, *params))
        blockers = await rows(db, f"""
            SELECT a.id,a.title,a.prerequisite,a.project_id,p.name AS project_name,
                   e.report_id,e.id AS line_id,e.quote,e.page,a.updated_at
            FROM project_actions a JOIN projects p USING(project_id)
            LEFT JOIN report_entries e ON e.record_id=a.id
            LEFT JOIN weekly_reports r ON r.id=e.report_id
            LEFT JOIN report_entry_targets t ON t.entry_id=e.id
            WHERE a.status='blocked' AND p.status='active' AND a.project_id IN ({ids})
                AND (coalesce(t.contact_id,r.contact_id)=? OR
                     (e.id IS NULL AND p.owner=? AND (SELECT count(*) FROM contacts WHERE display_name=?)=1))
            ORDER BY a.updated_at DESC""", *params, cid, name, name)
    activity.sort(key=lambda item: datetime.fromisoformat(item["at"]), reverse=True)
    start = local - timedelta(days=14)
    recent = [item for item in activity if datetime.fromisoformat(item["at"]) >= start]
    last = personal[0]["at"] if personal else None
    starts = {}
    for row in reports + [c for c in commitments if c["direction"] == "incoming"]:
        pid = row["project_id"]
        when = row.get("reported_at") or row.get("created_at") or row["updated_at"]
        starts[pid] = min(starts.get(pid, when), when)
    for e in entries:
        if e["decision"] == "confirmed":
            pid = e["project_id"]
            starts[pid] = min(starts.get(pid, e["report_date"]), e["report_date"])
    # A recent assignment takes precedence over imported history from a previous role.
    for p in projects:
        if p["owned"] or p["joined_at"]:
            starts[p["project_id"]] = p["joined_at"] or p["assigned_at"] or p["created_at"]
    tracked = [p for p in projects if p["project_id"] in active and p["project_id"] in starts]
    tracked.sort(key=lambda p: starts[p["project_id"]])
    since = starts[tracked[0]["project_id"]] if tracked else None
    anchor = max(filter(None, (since, last)), default=None, key=datetime.fromisoformat)
    days = max(0, (local - datetime.fromisoformat(anchor)).days) if anchor else None
    quiet = bool(contact["relationship"] == "student" and schedule.silence_days and tracked
                 and days is not None and days >= schedule.silence_days)
    today = local.date().isoformat()
    due = []
    for promise in commitments:
        deadline = promise["due_date"]
        promise["overdue"] = bool(not promise["result"] and deadline and deadline < today)
        if (not promise["result"] and promise["direction"] == "incoming" and promise["project_id"] in active
                and deadline and deadline <= (local.date() + timedelta(days=3)).isoformat()):
            update = related_update(promise, updates)
            if update:
                promise['update'] = update
            if not update or not update['possible_delivery']:
                due.append(promise)

    def question(item, text, section):
        rid, line = item["report_id"], item["line_id"]
        href = f"#reports/{rid}/{line}" if rid else (
            "#autonomy/commitments/"+item["id"] if section == "commitments"
            else f"#projects/{item['project_id']}/actions/{item['id']}")
        return dict(text=text, quote=item["quote"] or item.get("prerequisite") or item["title"], href=href,
                    project_id=item["project_id"], page=item["page"], id=item["id"])

    questions = []
    overdue = [c for c in due if c["overdue"]]
    for c in overdue[:1]:
        questions.append(question(c, f"「{excerpt(c['title'])}」约在 {c['due_date']}，现在进展如何？", "commitments"))
    if blockers:
        b = blockers[0]
        questions.append(question(b, f"上次提到「{excerpt(b['prerequisite'] or b['title'])}」，现在还需要什么支持？", "actions"))
    for c in due:
        if not c["overdue"] and len(questions) < 2:
            questions.append(question(c, f"「{excerpt(c['title'])}」约在 {c['due_date']}，还缺哪些条件？", "commitments"))
    last_progress = next((e for e in entries if e["decision"] == "confirmed" and e["kind"] == "progress"
                          and e["project_id"] in active), None)
    if not questions and quiet:
        p = tracked[0]
        questions.append(dict(text=f"「{excerpt(p['name'])}」最近进展怎样，有没有需要一起看的地方？",
                              href="#projects/"+p["project_id"], quote=p["name"], project_id=p["project_id"],
                              page=None, id=p["project_id"]))
    if not questions and last_progress:
        e = last_progress
        questions.append(question({**e, "line_id": e["id"]},
                                  f"「{excerpt(e['summary'])}」之后，下一步准备验证什么？", "progress"))
    proposal = None
    report_blocker = next((b for b in blockers if b["report_id"]), None)
    if contact["relationship"] == "student" and (quiet or (schedule.auto_followup and (overdue or report_blocker))):
        if overdue and schedule.auto_followup:
            item = overdue[0]
            reason = f"约定日期为 {item['due_date']}，还没有登记交付结果。"
            title = "有一项承诺待核实"
            if item.get('update'):
                reason += '有相关的新记录，请先核对。'
                message = f"关于「{excerpt(item['title'])}」，目前还有哪些地方需要一起看？"
            else:
                message = f"「{excerpt(item['title'])}」现在进展如何？如果已经交了，发我一下文件位置就好。"
            kind, key = "student_followup", item["id"] + "/" + item["due_date"]
        elif quiet:
            item = blockers[0] if blockers else tracked[0]
            title = f"已有 {days} 天没有新记录"
            if blockers:
                reason = "上次的卡点是「" + excerpt(item["prerequisite"]) + "」。"
                message = "上次提到的「" + excerpt(item["prerequisite"]) + "」有进展吗？"
            elif personal and last == anchor:
                reason = "最近的记录是「" + excerpt(personal[0]["label"]) + "」。"
                message = "最近「" + excerpt(item["name"]) + "」进展如何？"
            else:
                reason = "关联课题后，尚未收到这位同学的新周报或来信。"
                message = "最近「" + excerpt(item["name"]) + "」进展如何？"
            message += "要不要找 15 分钟一起看看？"
            kind, key = "student_quiet", anchor or item["updated_at"]
        else:
            item = report_blocker
            title, reason = "周报里有个卡点", excerpt(item["prerequisite"])
            message = f"周报里提到「{excerpt(item['prerequisite'])}」，方便把相关记录发我看看吗？我们一起排查。"
            kind, key = "student_followup", item["id"]
        source = (question(item, message, "commitments" if kind == "student_followup" and overdue else "actions") if "id" in item
                  else ({**personal[0], "quote": personal[0]["label"]} if personal and last == anchor else
                        {"quote": "课题「" + item["name"] + "」", "href": "#projects/" + item["project_id"],
                         "project_id": item["project_id"], "page": None, "id": item["project_id"]}))
        proposal = dict(kind=kind, key=cid+"/"+key, title=f"{name} · {title}", reason=reason,
                        project_id=item["project_id"], contact_id=cid, source=source,
                        subject="近期进展 · " + item["project_name"] if "project_name" in item else "近期进展 · "+item["name"],
                        draft=f"{name}，你好。\n\n{message}" if schedule.auto_followup else "")
    return dict(projects=projects, reports=reports, entries=entries, commitments=commitments, blockers=blockers,
                activities=recent[:30], last_activity_at=last, quiet_days=days, quiet=quiet, questions=questions,
                today=today, proposal=proposal)


async def student_notices(db, local, schedule, contact_id=None):
    people = await rows(db, """SELECT contact_id,display_name,relationship FROM contacts
        WHERE relationship='student' AND (? IS NULL OR contact_id=?)""", contact_id, contact_id)
    result = []
    for person in people:
        proposal = (await brief(db, person, local, schedule))["proposal"]
        if proposal:
            result.append(Notice(proposal["project_id"], proposal["kind"], proposal["key"], 2,
                                 proposal["title"], proposal["reason"], "已备好跟进稿，请核对后再用。" if proposal["draft"] else "查看近期记录。", proposal))
    return result


async def refresh_student(db, cid, now, schedule=None):
    if cid:
        schedule = schedule or await schedule_for(db)
        items = await student_notices(db, schedule.local(now), schedule, cid)
        await reconcile(db, now.isoformat(), items, schedule.quiet(now), set(), student_id=cid)


@router.get("/people/{contact_id}/brief")
async def person_brief(request: Request, contact_id: str):
    async with transaction(request.app.state.settings, write=False) as db:
        found = await rows(db, "SELECT contact_id,display_name,relationship,addresses_json FROM contacts WHERE contact_id=?", contact_id)
        if not found:
            raise HTTPException(404, "找不到联系人")
        contact = found[0]
        contact["addresses"] = json.loads(contact.pop("addresses_json"))
        schedule = await schedule_for(db)
        data = await brief(db, contact, schedule.local(datetime.now(timezone.utc)), schedule)
        notice = await rows(db, """SELECT id,payload,choice,snooze_until FROM autonomy_notices
            WHERE kind IN ('student_followup','student_quiet') AND closed_at IS NULL
              AND json_extract(payload,'$.contact_id')=?""", contact_id)
        if data["proposal"] and notice and json.loads(notice[0]["payload"])["key"] == data["proposal"]["key"]:
            if notice[0]["choice"] or notice[0]["snooze_until"]:
                data["proposal"] = None
            else:
                data["proposal"]["notice_id"] = notice[0]["id"]
        return {"contact": contact, **data}


@router.put("/people/{contact_id}/projects/{project_id}")
@router.delete("/people/{contact_id}/projects/{project_id}")
async def membership(request: Request, contact_id: str, project_id: str, actor: dict = Depends(get_current_actor)):
    at = datetime.now(timezone.utc)
    adding = request.method == "PUT"
    async with transaction(request.app.state.settings) as db:
        contact = await rows(db, "SELECT display_name FROM contacts WHERE contact_id=?", contact_id)
        projects = await rows(db, "SELECT status FROM projects WHERE project_id=?", project_id)
        if not contact or not projects:
            raise HTTPException(404, "找不到成员或课题")
        if adding and projects[0]["status"] != "active":
            raise HTTPException(409, "请选择进行中的课题")
        if adding:
            result = await db.execute("INSERT OR IGNORE INTO project_members VALUES(?,?,?)",
                                      (project_id, contact_id, at.isoformat()))
        else:
            result = await db.execute("DELETE FROM project_members WHERE project_id=? AND contact_id=?",
                                      (project_id, contact_id))
        if result.rowcount:
            label = ("添加参与者" if adding else "移除参与者") + "「" + contact[0]["display_name"] + "」"
            await record_change(db, project_id, "members", contact_id, label, actor["sub"], at.isoformat())
            await refresh_student(db, contact_id, at)
    return {"linked": adding}


@router.get("/people/overview")
async def overview(request: Request):
    """One calendar and read snapshot for the roster and group meeting."""
    async with transaction(request.app.state.settings, write=False) as db:
        schedule = await schedule_for(db)
        local = schedule.local(datetime.now(timezone.utc))
        since = local.date() - timedelta(days=6)
        until = (local.date() + timedelta(days=7)).isoformat()
        contacts = await rows(db, "SELECT contact_id,display_name,relationship FROM contacts")
        decisions = {}
        for row in await rows(db, """SELECT project_id,id,substr(outcome,1,200) AS outcome,updated_at
                FROM project_decisions WHERE status='decided' ORDER BY updated_at DESC"""):
            decisions.setdefault(row["project_id"], row)
        members = []
        for contact in contacts:
            data = await brief(db, contact, local, schedule)
            active = [dict(project_id=p["project_id"], name=p["name"], decision=decisions.get(p["project_id"]))
                      for p in data["projects"] if p["status"] == "active"]
            ids = {p["project_id"] for p in active}
            due = [c for c in data["commitments"] if not c["result"] and c["direction"] == "incoming"
                   and c["project_id"] in ids and c["due_date"] and c["due_date"] <= until]
            recent = [r for r in data["reports"] if r["state"] == "pending"
                      or schedule.local(datetime.fromisoformat(r["created_at"])).date() >= since]
            progress = next((e for e in data["entries"] if e["kind"] == "progress" and e["decision"] == "confirmed"
                             and any(r["id"] == e["report_id"] for r in recent)), None)
            pending = sum(r["state"] == "pending" for r in recent)
            overdue = sum(c["overdue"] and not c.get("update", {}).get("possible_delivery") for c in due)
            members.append(dict(contact_id=contact["contact_id"], projects=active, quiet=data["quiet"],
                                quiet_days=data["quiet_days"], blockers=data["blockers"], reports=recent,
                                pending=pending, progress=progress, due=due, overdue=overdue,
                                questions=data["questions"][:1]))
        return {"members": members, "today": local.date(), "since": since, "next_week": until}
