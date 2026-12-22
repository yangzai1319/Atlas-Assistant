"""Source-backed facts and teacher-approved guidance for the online workspace."""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field


def now():
    return datetime.now(timezone.utc).isoformat()


def init_memory(db):
    # The inbox lives in the same transaction as the original review. A rollback
    # of the review rolls its event back too. Old installations are seeded once.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS learning_migrations(version INTEGER PRIMARY KEY);
        CREATE TRIGGER IF NOT EXISTS review_learn AFTER UPDATE OF feedback,status ON reports BEGIN
            INSERT OR IGNORE INTO learning_inbox VALUES('report',new.id);
        END;
        CREATE TRIGGER IF NOT EXISTS accepted_insert AFTER INSERT ON reports
        WHEN new.status='accepted' OR new.feedback!='' BEGIN
            INSERT OR IGNORE INTO learning_inbox VALUES('report',new.id);
        END;
        CREATE TRIGGER IF NOT EXISTS practice_review AFTER UPDATE OF status ON research_items BEGIN
            INSERT OR IGNORE INTO learning_inbox VALUES('practice',new.id);
        END;
    """)
    with db:
        if db.execute("INSERT OR IGNORE INTO learning_migrations VALUES (1)").rowcount:
            db.execute("""INSERT OR IGNORE INTO learning_inbox SELECT 'report',id FROM reports
                          WHERE status='accepted' OR feedback!=''""")
            db.execute("""INSERT OR IGNORE INTO learning_inbox SELECT 'reply',id FROM tasks
                          WHERE project_id IS NOT NULL AND reply!=''""")
        if db.execute("INSERT OR IGNORE INTO learning_migrations VALUES (3)").rowcount:
            db.execute("""INSERT OR IGNORE INTO learning_inbox SELECT 'practice',id FROM research_items
                          WHERE status='done' AND kind IN ('goal','milestone','commitment')""")
        if db.execute("INSERT OR IGNORE INTO learning_migrations VALUES (4)").rowcount:
            # Repair references issued before report corrections retired their dependent copies.
            for rid, in db.execute("""SELECT DISTINCT source_id FROM learning
                    WHERE source_type='report' AND kind='fact' AND revision>1""").fetchall():
                _retire_report(db, rid)
            db.execute("""INSERT OR IGNORE INTO learning_inbox
                SELECT 'practice',a.source_id FROM learning a JOIN research_items r ON r.id=a.source_id
                WHERE a.source_type='practice' AND a.status='withdrawn' AND r.status='done'""")
    drain_learning(db)


def invalidate(db, ref):
    """Retire dependent automatic answers, including follow-ups, on withdrawal."""
    kind, _, sid = ref.partition(":")
    extra, args = "", ()
    if kind == "share":
        # Older tasks only stored the list of share IDs.
        extra = "UNION SELECT task_id FROM task_links,json_each(source_ids) WHERE value=?"
        args = (sid,)
    elif kind == "report":
        extra = """UNION SELECT task_id FROM task_links WHERE report_id=?
                   UNION SELECT task_id FROM meetings,json_each(report_ids) WHERE value=?"""
        args = (sid, sid)
    db.execute(f"""WITH RECURSIVE affected(id) AS (
        SELECT task_id FROM task_evidence WHERE ref=?
        UNION SELECT task_id FROM task_inputs WHERE ref=?
        {extra}
        UNION SELECT l.task_id FROM task_links l JOIN affected a ON a.id=l.parent_id)
        UPDATE task_links SET unavailable=1 WHERE task_id IN (SELECT id FROM affected)""", (ref,ref,*args))
    db.execute("""UPDATE tasks SET status='cancelled',result='引用的材料已撤回。'
        WHERE status IN ('queued','running','review','draft')
        AND id IN (SELECT task_id FROM task_links WHERE unavailable=1)""")


def revoke_share(db, sid):
    if not db.execute("DELETE FROM shares WHERE id=?", (sid,)).rowcount:
        return False
    invalidate(db, "share:" + sid)
    return True


def _retire_report(db, rid):
    # Corrected text is private to the teacher and author. Do not republish it.
    for sid, in db.execute("SELECT share_id FROM report_share_sources WHERE report_id=?", (rid,)).fetchall():
        revoke_share(db, sid)
    invalidate(db, "report:" + rid)


def _remember(db, key, pid, owner, kind, title, text, state):
    origin, source = key
    saved = db.execute("""SELECT id,body,status FROM learning
                        WHERE source_type=? AND source_id=? AND kind=?""", (*key,kind)).fetchone()
    if saved:
        # Only a system withdrawal caused by reopening may be restored automatically.
        reconfirmed = origin == "practice" and saved["status"] == "withdrawn" and db.execute(
            """SELECT 1 FROM learning_history h JOIN learning a
               ON h.memory_id=a.id AND h.revision=a.revision
               WHERE a.id=? AND h.actor_id IS NULL""", (saved["id"],)).fetchone()
        if not reconfirmed and (saved["body"] == text or saved["status"] in ("dismissed","approved","withdrawn")):
            return
        # A corrected reply must not continue to influence future tasks via the old version.
        invalidate(db, "memory:" + saved["id"])
        db.execute("""UPDATE learning SET body=?,title=?,status=?,revision=revision+1,updated_at=?
                      WHERE id=?""",(text,title,state,now(),saved["id"]))
        memory_id = saved["id"]
    else:
        memory_id = uuid4().hex
        db.execute("""INSERT INTO learning
            (id,project_id,owner_id,source_type,source_id,kind,title,body,status,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (memory_id,pid,owner,origin,source,kind,title[:220],text,state,now()))
    _record(db,memory_id,None)


def _record(db,mid,actor):
    db.execute("""INSERT INTO learning_history
        SELECT id,revision,body,status,updated_at,? FROM learning WHERE id=?""",(actor,mid))


def _distill(text: str):
    # Extractive only. A specific instruction to one student is never silently
    # promoted to a group-wide rule. Preserve the original in its source.
    parts = [x.strip() for x in re.split(r"[。！？；\n]+", text) if len(x.strip()) >= 4]
    if not parts:
        return None
    signals = r"以后|每次|务必|应当|需要|必须|注明|不要|禁止|先.{1,25}再|标明|请|统一|建议|记得|总是|一律|补充|核对|应"
    sentence = max(parts,key=lambda x:(bool(re.search(signals,x)),min(len(x),90)))
    preference = re.search(r"先给结论|先讲结论|简明|简短|语气|措辞|表述|口吻|分步讲|格式|简洁|回答时|偏好|称呼",sentence)
    return ("preference" if preference else "suggestion",sentence[:350])


def _learn(db,source_type,sid):
    if source_type == "practice":
        row = db.execute("""SELECT r.*,h.note FROM research_items r LEFT JOIN research_history h
          ON h.item_id=r.id AND h.teacher=0 AND h.status='reported'
          WHERE r.id=? ORDER BY h.version DESC LIMIT 1""",(sid,)).fetchone()
        if not row or row["kind"] not in ("goal","commitment","milestone"):
            return
        if row["status"]!="done":
            for item in db.execute("""SELECT id FROM learning WHERE source_type='practice'
                      AND source_id=? AND status='current'""",(sid,)).fetchall():
                _change(db,item[0],"withdrawn",None,None)
            return
        if row["owner_id"]==row["author_id"]:
            return
        # The teacher's internal follow-up is never read into student memory.
        _remember(db,("practice",sid),row["project_id"],row["owner_id"],"fact",row["title"],
                  ("教师已确认完成 · "+row["title"]+"\n学生回报 · "+(row["note"] or "已完成"))[:1000],"current")
        return
    if source_type == "reply":
        row = db.execute("""SELECT t.owner_id,t.project_id,t.prompt AS title,t.reply AS feedback
            FROM tasks t JOIN task_links l ON t.id=l.task_id LEFT JOIN task_routes r ON r.task_id=t.id
            WHERE t.id=? AND l.unavailable=0 AND (COALESCE(r.private,0)=0 OR EXISTS(
            SELECT 1 FROM members m WHERE m.id=t.owner_id AND m.role='teacher'))""",
            (sid,)).fetchone()
    else:
        row = db.execute("SELECT * FROM reports WHERE id=?",(sid,)).fetchone()
        if row and row["status"] == "superseded":
            _retire_report(db, sid)
            for rec in db.execute("""SELECT id FROM learning WHERE source_type='report'
                                   AND source_id=? AND status IN ('current','pending')""",(sid,)).fetchall():
                _change(db,rec[0],"withdrawn",None,None)
            return
    if not row or not row["project_id"]:
        return
    args = ((source_type,sid),row["project_id"],row["owner_id"])
    title = " ".join(row["title"].split())[:120]
    if source_type == "report" and row["status"] == "accepted":
        # A recorded observation and a plan are not interchangeable evidence.
        clauses = [s.strip() for s in re.split(r"(?<=[。！？\n])",row["progress"]) if s.strip()]
        ranked = sorted(range(len(clauses)),key=lambda i:(not bool(re.search(r"\d|完成|记录|发现|观察",clauses[i])),i))
        fact = "".join(clauses[i] for i in sorted(ranked[:3]))[:700]
        if row["blockers"].strip():
            fact += "\n待解决：" + row["blockers"].strip()[:220]
        _remember(db,*args,"fact",title,fact,"current")
    feedback = row["feedback"].strip()
    result = _distill(feedback)
    for item in db.execute("""SELECT id FROM learning WHERE source_type=? AND source_id=?
            AND status='pending' AND kind!=?""",(source_type,sid,result[0] if result else '')).fetchall():
        _change(db,item[0],"dismissed",None,None)
    if not feedback:
        return
    _remember(db,*args,"feedback",title,feedback[:1400],"current")
    if result:
        kind, candidate = result
        _remember(db,*args,kind,title,candidate,"pending")


def drain_learning(db):
    if not db.execute("SELECT 1 FROM learning_inbox LIMIT 1").fetchone():
        return
    with db:
        for row in db.execute("SELECT kind,source_id FROM learning_inbox ORDER BY rowid").fetchall():
            _learn(db,*row)
            db.execute("DELETE FROM learning_inbox WHERE kind=? AND source_id=?",tuple(row))


def _change(db,mid,state,text,uid,rule=None):
    db.execute("""UPDATE learning SET body=COALESCE(?,body),status=?,revision=revision+1,
        updated_at=?,rule_id=COALESCE(?,rule_id) WHERE id=?""",(text,state,now(),rule,mid))
    if state in ("withdrawn","current"):
        invalidate(db, "memory:"+mid)
        original = db.execute("SELECT source_type,source_id,kind FROM learning WHERE id=?", (mid,)).fetchone()
        if original[0]=="report" and original[2]=="fact":
            db.execute("INSERT OR IGNORE INTO kb_changes VALUES('report',?)",(original[1],))
            _retire_report(db, original[1])
        elif original[0]=="report" and original[2]=="feedback":
            invalidate(db, "report:" + original[1])
        if original[0]=="reply" and original[2]=="feedback":
            db.execute("""WITH RECURSIVE replies(id) AS (
                SELECT task_id FROM task_links WHERE parent_id=?
                UNION SELECT l.task_id FROM task_links l JOIN replies r ON r.id=l.parent_id)
                UPDATE task_links SET unavailable=1 WHERE task_id IN (SELECT id FROM replies)""",(original[1],))
    _record(db,mid,uid)


def memory_state(db,user):
    drain_learning(db)
    staff = user["role"] == "teacher"
    records = db.execute("""SELECT a.*,m.name AS owner_name FROM learning a
        JOIN members m ON a.owner_id=m.id
        WHERE (:admin OR (a.owner_id=:uid AND a.kind IN ('feedback','fact') AND a.status='current'))
          AND (m.role='teacher' OR EXISTS(SELECT 1 FROM membership p WHERE p.member_id=a.owner_id
             AND p.project_id=a.project_id))
          AND (a.source_type!='reply' OR EXISTS(
             SELECT 1 FROM task_links l WHERE l.task_id=a.source_id AND l.unavailable=0))
        ORDER BY a.status='pending' DESC,a.updated_at DESC LIMIT 240""",
        {"admin":staff,"uid":user["id"]}).fetchall()
    previous = db.execute("""SELECT version,style,review,created_at FROM preference_history
        WHERE member_id=? ORDER BY version DESC LIMIT 12""",(user["id"],)).fetchall()
    return {"items":[dict(x) for x in records],
            "preferences":[dict(x,review=bool(x["review"])) for x in previous]}


def make_rule(db,project,text,source=None,previous=None):
    family = rid = uuid4().hex
    if previous:
        row = db.execute("""SELECT f.family FROM rules r JOIN rule_families f ON f.rule_id=r.id
                          WHERE r.id=? AND r.project_id=?""",(previous,project)).fetchone()
        if not row:
            raise HTTPException(404,"未找到本课题的旧规则。")
        family = row[0]
    version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM rules WHERE project_id=?",
                         (project,)).fetchone()[0]
    db.execute("INSERT INTO rules VALUES (?,?,?,?,'pending',?)",(rid,project,source,text,version))
    db.execute("INSERT INTO rule_families VALUES (?,?)",(rid,family))
    return rid


def change_rule(db,rid,uid,enable=True):
    rule = db.execute("""SELECT r.*,f.family FROM rules r JOIN rule_families f
                       ON f.rule_id=r.id WHERE r.id=?""",(rid,)).fetchone()
    if not rule:
        raise HTTPException(404,"未找到该规则。")
    if not enable:
        if rule["status"] != "retired":
            db.execute("UPDATE rules SET status='retired' WHERE id=?",(rid,))
        return
    if rule["status"] == "active":
        return
    size,count = db.execute("""SELECT COALESCE(SUM(length(text)),0),COUNT(*) FROM rules r
        JOIN rule_families f ON f.rule_id=r.id WHERE r.project_id=? AND r.status='active' AND f.family!=?""",
        (rule["project_id"],rule["family"])).fetchone()
    if size+len(rule["text"]) > 6000 or count >= 24:
        raise HTTPException(409,"课题规则合计最多 6000 字、24 条，请先精简或停用旧规则。")
    db.execute("""UPDATE rules SET status='retired' WHERE status='active' AND project_id=?
                AND id IN (SELECT rule_id FROM rule_families WHERE family=?)""",
                (rule["project_id"],rule["family"]))
    db.execute("UPDATE rules SET status='active' WHERE id=?",(rid,))
    db.execute("INSERT INTO activations VALUES (?,?,?)",(rid,uid,time.time()))


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid",str_strip_whitespace=True)
    action: Literal["approve","dismiss","withdraw","correct","restore"]
    revision: int = Field(ge=1)
    text: str | None = Field(default=None,min_length=1,max_length=1600)


class NewRule(BaseModel):
    model_config = ConfigDict(extra="forbid",str_strip_whitespace=True)
    project_id: str = Field(min_length=1,max_length=180)
    text: str = Field(min_length=1,max_length=1600)
    previous: str | None = None


def register_memory(app,actor,teacher,db_factory):
    def lookup(db,mid,user):
        drain_learning(db)
        item = db.execute("""SELECT a.* FROM learning a JOIN members m ON a.owner_id=m.id
            WHERE a.id=? AND (?='teacher' OR (a.owner_id=? AND a.status='current'
            AND a.kind IN ('feedback','fact')))
            AND (m.role='teacher' OR EXISTS(SELECT 1 FROM membership p
              WHERE p.member_id=a.owner_id AND p.project_id=a.project_id))
            AND (a.source_type!='reply' OR EXISTS(SELECT 1 FROM task_links l
              WHERE l.task_id=a.source_id AND l.unavailable=0))""",
            (mid,user["role"],user["id"])).fetchone()
        if not item:
            raise HTTPException(404,"来源已不可用。")
        return item

    @app.post("/demo/memory/{mid}/source")
    async def source(mid:str,user=Depends(actor)):
        db=db_factory()
        item=lookup(db,mid,user)
        if item["source_type"]=="report":
            record = db.execute("""SELECT title,progress,blockers,plan,feedback FROM reports
                     WHERE id=? AND owner_id=? AND project_id=?""",
                     (item["source_id"],item["owner_id"],item["project_id"])).fetchone()
            if record:
                return {"title":record[0],"body":"\n".join(k+v for k,v in zip(
                       ("进展 · ","困难 · ","计划 · ","教师反馈 · "),tuple(record)[1:]) if v)}
        elif item["source_type"]=="practice":
            row = db.execute("""SELECT title,body FROM research_items WHERE id=? AND owner_id=?
                             AND project_id=?""",(item["source_id"],item["owner_id"],item["project_id"])).fetchone()
            if row:
                return {"title":row[0],"body":row[1]+"\n"+item["body"]}
        else:
            row=db.execute("""SELECT prompt,reply FROM tasks WHERE id=? AND owner_id=? AND project_id=?""",
                 (item["source_id"],item["owner_id"],item["project_id"])).fetchone()
            if row:
                return {"title":"教师复核","body":row[0]+"\n教师回复 · "+row[1]}
        raise HTTPException(404,"来源已不可用。")

    @app.post("/demo/rules")
    async def new_rule(data: NewRule,user=Depends(teacher)):
        db=db_factory()
        if not db.execute("SELECT 1 FROM projects WHERE id=?",(data.project_id,)).fetchone():
            raise HTTPException(404,"课题已不存在。")
        with db:
            return {"id":make_rule(db,data.project_id,data.text,previous=data.previous)}

    @app.post("/demo/rules/{rid}/retire")
    async def retire(rid:str,user=Depends(teacher)):
        with db_factory() as db:
            change_rule(db,rid,user["id"],False)
        return {"ok":True}

    @app.post("/demo/memory/{mid}/history")
    async def history(mid:str,user=Depends(teacher)):
        db=db_factory()
        lookup(db,mid,user)
        return [dict(r) for r in db.execute("""SELECT revision,status,body,changed_at FROM learning_history
            WHERE memory_id=? ORDER BY revision DESC""",(mid,))]

    @app.post("/demo/memory/{mid}")
    async def decide(mid:str,data:Decision,user=Depends(teacher)):
        db=db_factory()
        item=lookup(db,mid,user)
        with db:
            if item["revision"]!=data.revision:
                raise HTTPException(409,"记录已更新，请刷新后再操作。")
            action, state, uid = data.action,item["status"],user["id"]
            if state=="pending" and action=="approve" and data.text:
                rid=make_rule(db,item["project_id"],data.text,
                              item["source_id"] if item["source_type"]=="reply" else None)
                change_rule(db,rid,uid)
                _change(db,mid,"approved",data.text,uid,rid)
                return {"ok":True,"rule_id":rid}
            if state=="pending" and action=="dismiss":
                _change(db,mid,"dismissed",None,uid)
            elif state=="current" and action=="withdraw":
                _change(db,mid,"withdrawn",None,uid)
            elif state=="current" and action=="correct" and data.text:
                _change(db,mid,"current",data.text,uid)
            elif state in ("dismissed","withdrawn") and action=="restore":
                if item["source_type"]=="practice" and not db.execute(
                        "SELECT 1 FROM research_items WHERE id=? AND status='done'",(item["source_id"],)).fetchone():
                    raise HTTPException(409,"这条记录已重新开启，请先确认完成。")
                if item["source_type"]=="report" and not db.execute(
                        "SELECT 1 FROM reports WHERE id=? AND status!='superseded'",(item["source_id"],)).fetchone():
                    raise HTTPException(409,"请查看更新后的周报。")
                _change(db,mid,"pending" if state=="dismissed" else "current",None,uid)
            else:
                raise HTTPException(409,"请检查当前状态和需要保存的内容。")
        return {"ok":True}
