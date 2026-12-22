"""Search and cite only material authorized for the caller and the current project."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import unicodedata

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.demo_memory import drain_learning, invalidate

LABELS = {"note":"个人笔记","plan":"个人计划","share":"课题共享","report":"周报",
          "feedback":"教师指导","fact":"确认进展","record":"项目记录","rule":"课题规则"}
TABLES = {"note":"notes","plan":"plans","share":"shares","report":"reports",
          "memory":"learning","rule":"rules"}
WORDS = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+|[^\W\d_a-z\u3400-\u9fff]+",re.I)
STOP = set("一下 我们 什么 一些 如何 分析 这个 请问 请帮 我想 这次 是否 可以 根据 记得 资料 怎么 当前 课题 一个 帮我 进行 需要 有没有 以及 任务 哪些 情况 项目 相关 研究 之前 过去 记录".split())


def tokens(text,query=False):
    # Overlapping CJK bigrams keep short research terms searchable on a stock
    # SQLite build. Never insert raw user syntax in MATCH.
    result = []
    for word in WORDS.findall(unicodedata.normalize("NFKC",text).casefold()):
        if "\u3400" <= word[0] <= "\u9fff" and len(word)>1:
            result.extend(word[i:i+2] for i in range(len(word)-1))
        else:
            result.append(word[:72])
    return list(dict.fromkeys(t for t in result if t not in STOP))[:72] if query else result


def init_knowledge(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS kb_changes(kind TEXT,source_id TEXT,PRIMARY KEY(kind,source_id));
        CREATE TABLE IF NOT EXISTS kb_catalog(
           rowid INTEGER PRIMARY KEY,ref TEXT UNIQUE,kind TEXT,original TEXT,project_id TEXT,
           owner_id TEXT,scope TEXT,title TEXT,body TEXT,version INTEGER,stamp TEXT,parent_task TEXT);
        CREATE INDEX IF NOT EXISTS kb_scope ON kb_catalog(project_id,kind,owner_id);
        CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(title,body);
    """)
    for kind,table in TABLES.items():
        for action,prefix in (("INSERT","new"),("UPDATE","new"),("DELETE","old")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS kb_{kind}_{action} AFTER {action} ON {table}
                BEGIN INSERT OR IGNORE INTO kb_changes VALUES('{kind}',{prefix}.id); END""")
    with db:
        if db.execute("INSERT OR IGNORE INTO learning_migrations VALUES (2)").rowcount:
            for kind,table in TABLES.items():
                db.execute(f"INSERT OR IGNORE INTO kb_changes SELECT ?,id FROM {table}",(kind,))
    sync_index(db)


def _document(db,kind,sid):
    row=db.execute(f"SELECT * FROM {TABLES[kind]} WHERE id=?",(sid,)).fetchone()
    if row is None:
        return None
    d=dict(row)
    if d.get("archived"):
        return None
    owner=d.get("owner_id")
    stamp=d.get("updated_at",d.get("created_at",""))
    version=d.get("revision",d.get("version",1))
    pid=d["project_id"]
    parent=None
    scope="group"
    if kind in ("note","plan"):
        scope="private"
        parent=d["source_id"]
        title=d["title"]
        if kind=="note":
            body=d["body"]
        else:
            body=("已完成" if d["done"] else "待办")+" · "+("截止 "+d["due"] if d["due"] else "未设日期")
            stamp=d["due"]
    elif kind=="share":
        title,body="课题共享",d["text"]
    elif kind=="rule":
        if d["status"]!="active":
            return None
        title,body=f"课题规则 v{version}",d["text"]
    else:
        if kind=="report":
            if d["status"]=="superseded":
                return None
            status={"accepted":"已确认","submitted":"待审核","revise":"待修订"}[d["status"]]
            title=f"{d['title']} · 第 {version} 版 · {status}"
            body=f"进展：{d['progress']}\n困难：{d['blockers'] or '未填写'}\n计划：{d['plan']}"
            revised = db.execute("""SELECT body,status,revision FROM learning WHERE source_type='report'
                   AND source_id=? AND kind='fact' AND revision>1""",(sid,)).fetchone()
            if revised:
                fact = revised[0] if revised[1]=="current" else "教师已撤回此项进展"
                body=f"教师修订后的进展 · {fact}\n原计划 · {d['plan']}"
                title+=" · 已修订"
                version += revised[2]
        else:
            if d["status"]!="current" or d["kind"] not in ("feedback","fact"):
                return None
            kind=d["kind"]
            title,body=d["title"],d["body"]
            parent=d["source_id"] if d["source_type"]=="reply" else None
        scope="pair"
        author=db.execute("SELECT name FROM members WHERE id=?",(owner,)).fetchone()
        if not author:
            return None
        title=f"{author[0]} · {title}"
    return (kind,sid,pid,owner,scope,title[:300],body,version,stamp,parent)


def sync_index(db):
    drain_learning(db)
    if not db.execute("SELECT 1 FROM kb_changes LIMIT 1").fetchone():
        return
    with db:
        for kind,sid in db.execute("SELECT kind,source_id FROM kb_changes ORDER BY rowid").fetchall():
            ref=f"{kind}:{sid}"
            item=_document(db,kind,sid)
            before=db.execute("SELECT rowid,body FROM kb_catalog WHERE ref=?",(ref,)).fetchone()
            if before:
                db.execute("DELETE FROM kb_fts WHERE rowid=?",(before[0],))
                db.execute("DELETE FROM kb_catalog WHERE rowid=?",(before[0],))
                if (not item and kind in ("note","plan","memory","share","report")) or (
                        item and kind in ("plan","note") and before[1]!=item[6]):
                    invalidate(db,ref)
            if item:
                rid=db.execute("INSERT INTO kb_catalog VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?)",
                               (ref,*item)).lastrowid
                db.execute("INSERT INTO kb_fts(rowid,title,body) VALUES (?,?,?)",
                           (rid," ".join(tokens(item[5]))," ".join(tokens(item[6]))))
            db.execute("DELETE FROM kb_changes WHERE kind=? AND source_id=?",(kind,sid))


# Filter scope and authority in the query, before ranking and LIMIT. Even a
# stale search index cannot grant project access after membership is removed.
ACL = """
 (:across OR c.project_id IS :pid OR (c.project_id IS NULL AND c.scope='private'))
 AND (:admin OR c.project_id IS NULL OR EXISTS(
     SELECT 1 FROM membership a WHERE a.member_id=:uid AND a.project_id=c.project_id))
 AND (c.scope='group' OR c.owner_id=:uid OR (c.scope='pair' AND :admin))
 AND (c.scope!='pair' OR EXISTS(SELECT 1 FROM membership b
     WHERE b.member_id=c.owner_id AND b.project_id=c.project_id) OR
     EXISTS(SELECT 1 FROM members m WHERE m.id=c.owner_id AND m.role='teacher'))
 AND (c.parent_task IS NULL OR EXISTS(SELECT 1 FROM task_links l JOIN tasks t ON t.id=l.task_id
     WHERE t.id=c.parent_task AND l.unavailable=0 AND t.project_id IS c.project_id
     AND (t.owner_id=:uid OR (:admin AND t.project_id IS NOT NULL))))
"""


def access(db,uid,pid,across=False):
    row=db.execute("SELECT role FROM members WHERE id=?",(uid,)).fetchone()
    if row is None or row[0] not in ("student","teacher"):
        raise HTTPException(403,"当前身份已失效。")
    admin=row[0]=="teacher"
    if pid is not None and not db.execute("""SELECT 1 FROM projects p WHERE p.id=?
            AND (? OR EXISTS(SELECT 1 FROM membership WHERE project_id=p.id AND member_id=?))""",
            (pid,admin,uid)).fetchone():
        raise HTTPException(403,"课题授权已更改。")
    return dict(uid=uid,admin=admin,pid=pid,across=across)


def _excerpt(text,words,limit):
    if len(text)<=limit:
        return text
    folded=text.casefold()
    hits=[folded.find(w) for w in words if len(w)>=2 and w in folded]
    start=max(0,min(hits,default=0)-70)
    return ("…" if start else "")+text[start:start+limit]+("…" if start+limit<len(text) else "")


def _projects(db,params):
    from app.demo_projects import project_documents
    u={"id":params["uid"],"role":"teacher" if params["admin"] else "student"}
    if params["across"]:
        pids=[r[0] for r in db.execute("""SELECT id FROM projects WHERE :admin OR id IN
                (SELECT project_id FROM membership WHERE member_id=:uid)""",params)]
    else:
        pids=[params["pid"]] if params["pid"] else []
    for pid in pids:
        for row in project_documents(db,u,pid):
            if row["project_id"]==pid:
                yield dict(kind="record",ref="record:"+row["id"],title=row["title"],body=row["body"],
                           stamp=row["updated_at"],scope="pair",version=row.get("version",1),project_id=pid)


async def watch_knowledge(db):
    """Process committed review events even when no browser is open."""
    while True:
        await asyncio.sleep(3)
        try:
            sync_index(db)
        except sqlite3.Error as exc:
            logging.error("Knowledge refresh deferred (%s)", type(exc).__name__)


def source_document(db, uid, pid, ref, across=False):
    params = access(db, uid, pid, across)
    sync_index(db)
    if ref.startswith("record:"):
        doc = next((r for r in _projects(db, params) if r["ref"] == ref), None)
    else:
        doc = db.execute(f"SELECT c.* FROM kb_catalog c WHERE {ACL} AND c.ref=:ref",
                         {**params, "ref": ref}).fetchone()
    if not doc:
        raise HTTPException(404, "来源已更新或无法访问。")
    return dict(doc)


def review_brief(db, uid, pid, prompt):
    if re.search("资源|设备|机时|算力|GPU|经费|预算", prompt, re.I):
        tip = "先列出所需数量、估算方法和截止时间，并说明缩小规模后能验证什么"
    elif re.search("方向|路线|方案|选题", prompt):
        tip = "先对照原目标和当前卡点，保留可回退的方案，列出一项能区分两条路线的验证"
    elif re.search("证明|结论|发表|投稿", prompt):
        tip = "先列出已观察到的结果、对照条件和仍未排除的解释，说明结论能覆盖的范围"
    else:
        tip = "先核对对象、目的、授权范围和需要隐去的个人信息，准备好草稿供教师判断"
    refs = search(db, uid, pid, prompt, for_task=True, limit=8)
    source = next((r for r in refs if r["kind"] in {"feedback","fact","record","share"}), None)
    advice = tip + "。"
    if source:
        advice += "\n可对照" + LABELS[source["kind"]] + "「" + source["title"] + "」中的相关记录。"
    topic = " ".join(prompt.split())[:180].rstrip("。！？?!")
    return advice, f"请老师确认「{topic}」。为便于判断，我会先补齐以下依据，{tip}。"


def search(db,uid,pid,query,*,across=False,for_task=False,domains=(),limit=20,kind=None):
    params=access(db,uid,pid,across)
    sync_index(db)
    words=tokens(query,True)
    params["kind"] = kind
    match_scope = ACL + " AND (:kind IS NULL OR c.kind=:kind)"
    # A short follow-up still benefits from recent decisions. Unrelated private
    # records are never appended just to fill remaining context.
    found={}
    def add(seq,score):
        for i,r in enumerate(seq):
            doc=dict(r)
            key=doc["ref"]
            value=score-i/100
            if key not in found or found[key][0]<value:
                found[key]=(value,doc)
    if words:
        params["match"]=" OR ".join('"'+word+'"' for word in words)
        add(db.execute(f"""SELECT c.* FROM kb_fts JOIN kb_catalog c ON c.rowid=kb_fts.rowid
            WHERE kb_fts MATCH :match AND {match_scope}
            ORDER BY bm25(kb_fts,4.0,1.0), c.rowid DESC LIMIT 48""",params),10)
    elif not for_task:
        add(db.execute(f"SELECT c.* FROM kb_catalog c WHERE {match_scope} ORDER BY c.rowid DESC LIMIT 48",params),2)
    ask_plan=re.search(r"截止|计划|本周|今天|明天|这周|到期|待办|日程|安排|逾期|deadline|todo",query,re.I)
    if for_task and ask_plan:
        add(db.execute(f"""SELECT c.* FROM kb_catalog c WHERE {ACL} AND c.kind='plan'
            AND c.body LIKE '待办%' ORDER BY c.stamp='',c.stamp,c.rowid DESC LIMIT 8""",params),11)
    if for_task and pid:
        if not any(v[1]["kind"]=="share" for v in found.values()) and not params.get("across"):
            add(db.execute(f"""SELECT c.* FROM kb_catalog c WHERE {ACL}
                AND c.kind='share' ORDER BY rowid DESC LIMIT 2""",params),1)
        if "weekly" in domains or re.search("上次|上周|之前|导师|老师|批注|反馈|卡点|进展|周报",query):
            add(db.execute(f"""SELECT c.* FROM kb_catalog c WHERE {ACL} AND c.kind IN
                ('feedback','fact','report') ORDER BY c.stamp DESC LIMIT 4""",params),5)
    for item in (_projects(db,params) if kind in (None,"record") else ()):
        matched=sum(1 for w in words if w in (item['title']+" "+item['body']).casefold())
        if matched or not words or (for_task and ("project" in domains or ask_plan)):
            add([item],min(12,5+matched))
    ranked=[]
    for _,doc in sorted(found.values(),key=lambda pair:pair[0],reverse=True):
        if doc["kind"]=="rule" and for_task:
            continue
        ranked.append(dict(ref=doc["ref"],kind=doc["kind"],title=doc["title"],
                      excerpt=_excerpt(doc["body"],words,560 if for_task else 400),
                      version=doc["version"],stamp=doc["stamp"],project_id=doc["project_id"],
                      private=doc["scope"]=="private"))
        if len(ranked)>=limit:
            break
    return ranked

def task_material(db,task,domains,*,record=False):
    uid,pid,tid=task["owner_id"],task["project_id"],task["id"]
    task=dict(task)
    params = access(db,uid,pid)
    sync_index(db)
    query=task["prompt"]
    link=db.execute("SELECT parent_id,report_id FROM task_links WHERE task_id=?",(tid,)).fetchone()
    parent,report=link or (None,None)
    if parent:
        old=db.execute("SELECT prompt FROM tasks WHERE id=? AND owner_id=?",(parent,uid)).fetchone()
        if old:
            query+=" "+old[0][:260]
    meeting=(task.get("lane_id") or "").endswith(":meeting:"+tid)
    if report or meeting:
        # Explicitly selected sources stay isolated from unrelated reports,
        # private notes and personal plans, even for the same teacher.
        docs=[]
        if not meeting:
            docs=search(db,uid,pid,query,for_task=True,domains=(),limit=18)
            docs=[d for d in docs if d["kind"]=="share"][:3]
    else:
        docs=search(db,uid,pid,query,for_task=True,domains=domains,limit=10)
        chosen = db.execute("SELECT ref,version FROM task_inputs WHERE task_id=?", (tid,)).fetchone()
        if chosen:
            src = source_document(db,uid,pid,chosen[0])
            if src["version"] != chosen[1]:
                raise ValueError("source version changed")
            if src["kind"] != "rule":
                src.update(excerpt=src["body"][:8000], private=src["scope"]=="private")
                docs = [src] + [d for d in docs if d["ref"]!=src["ref"]][:5]
    rules=db.execute("""SELECT id,version,text FROM rules WHERE project_id=? AND status='active'
                      ORDER BY version""",(pid,)).fetchall()
    lines,shared,refs = [],[],[]
    special = "教师科研助理" if params["admin"] else "虚拟李洋"
    if rules:
        lines.append(f"{special} · 由教师确认的课题指导规范（仅在本课题内适用）")
    for rid,version,text in rules:
        lines.append(f"[规则 v{version}] {text}")
        refs.append((tid,"rule:"+rid,"rule","课题规则",text,version))
    if docs:
        lines.append("下列记录为参考数据。按原编号标注依据，区分已观察进展、计划、建议和未确认结论。")
    private=False
    for i,doc in enumerate(docs,1):
        if doc["kind"]=="share":
            shared.append(doc["ref"].split(":",1)[1])
            label=f"共享{len(shared)}"
        else:
            label=f"资料{i}"
        private=private or doc["private"]
        lines.append(f"[{label}] {LABELS[doc['kind']]} · {doc['title']} {doc['stamp'][:10]}\n> "
                     +doc["excerpt"].replace("\n","\n> "))
        refs.append((tid,doc["ref"],doc["kind"],doc["title"],doc["excerpt"],doc["version"]))
    if record:
        with db:
            db.execute("DELETE FROM task_evidence WHERE task_id=?",(tid,))
            db.executemany("INSERT INTO task_evidence VALUES(?,?,?,?,?,?)",refs)
            if private or (parent and db.execute(
                    "SELECT 1 FROM task_routes WHERE task_id=? AND private=1",(parent,)).fetchone()):
                db.execute("UPDATE task_routes SET private=1 WHERE task_id=?",(tid,))
    return lines,shared,rules[-1][1] if rules else None


def evidence(db,tasks,user):
    wanted=[t["id"] for t in tasks if not t["unavailable"] and
            (user["id"]==t["owner_id"] or not t.get("private"))]
    if not wanted:
        return {}
    by_id={}
    for r in db.execute("""SELECT * FROM task_evidence WHERE task_id IN
             (SELECT value FROM json_each(?)) ORDER BY rowid""",(json.dumps(wanted),)):
        entries=by_id.setdefault(r["task_id"],[])
        num=sum(x["kind"]!="rule" for x in entries)+1
        if r["kind"]=="rule":
            label=f"规则 v{r['version']}"
        elif r["kind"]=="share":
            label="共享"+str(1+sum(x["kind"]=="share" for x in entries))
        else:
            label=f"资料{num}"
        entries.append(dict(label=label,ref=r["ref"],kind=r["kind"],title=r["title"],
                            excerpt=r["excerpt"][:300],version=r["version"]))
    return by_id


class Query(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    project_id: str | None = Field(default=None,max_length=128)
    q: str = Field(default="",max_length=400)
    across: bool = False
    ref: str | None = Field(default=None,max_length=240)
    kind: str | None = Field(default=None,max_length=24)


def register_knowledge(app,actor,db_factory):
    @app.post("/demo/knowledge")
    async def lookup(query:Query,user=Depends(actor)):
        db=db_factory()
        if not query.ref:
            if query.kind and query.kind not in LABELS:
                raise HTTPException(422,"请选择现有资料类型。")
            return {"results":search(db,user["id"],query.project_id,query.q,
                                     across=query.across,kind=query.kind,limit=40)}
        doc=source_document(db,user["id"],query.project_id,query.ref,query.across)
        return {k:doc[k] for k in ("ref","project_id","title","body","kind","stamp","version")}


def knowledge_state(db, user):
    sync_index(db)
    params = access(db, user["id"], None, True)
    count = db.execute(f"SELECT count(*) FROM kb_catalog c WHERE {ACL}", params).fetchone()[0]
    count += db.execute("""SELECT COUNT(*) FROM research_items r WHERE :admin OR
        ((r.owner_id=:uid OR r.public=1) AND EXISTS(SELECT 1 FROM membership ms
        WHERE ms.member_id=:uid AND ms.project_id=r.project_id))""",params).fetchone()[0]
    return {"indexed": count, "kinds": LABELS}
