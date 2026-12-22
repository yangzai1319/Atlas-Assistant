"""Disposable gateway acceptance. No remote model, user data or production configuration."""
import asyncio
import json
import sqlite3
import time
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import demo, demo_dispatch


@pytest.fixture
def space(tmp_path, monkeypatch):
    for k in ("ATLAS_PROVISION", "ATLAS_LITERATURE_URL", "ATLAS_STATIC_DIR"):
        monkeypatch.delenv(k, raising=False)
    for k, v in dict(ATLAS_ACCESS_HASH=demo.digest("offline-teacher"), ATLAS_TEACHER_HASH=demo.digest("bootstrap"),
                     ATLAS_RUNNER_TOKEN=uuid4().hex, ATLAS_RUNNER_MODE="mock").items():
        monkeypatch.setenv(k, v)
    calls, steering = [], []
    path = tmp_path / "test.sqlite3"
    async def respond(request):
        data = json.loads(request.content)
        if request.url.path == "/steer":
            steering.append(data)
            return httpx.Response(200,json={"ok":True})
        assert request.url.path == "/run"
        calls.append(data)
        if data['prompt'].startswith("hold-open"):
            await asyncio.sleep(.75)
        return httpx.Response(200, text=json.dumps(dict(type="result",agent="main",text="离线结果"))+"\n")

    app = demo.create_app(database=path,transport=httpx.MockTransport(respond))
    with TestClient(app) as client:
        assert sum(getattr(r,"path","")=="/demo/login" for r in app.routes)==1
        teacher = client.post("/demo/login",json=dict(key="offline-teacher")).json()
        identities = {"T":teacher['id'], "A":'a'*32, "B":'b'*32, "C":'c'*32}
        auth = {"T":{"Authorization":"Bearer "+teacher['token']}}
        with sqlite3.connect(path) as db:
            db.execute("INSERT INTO projects VALUES('other','other')")
            for name in "ABC":
                uid = identities[name]
                token = uuid4().hex
                auth[name] = {"Authorization":"Bearer "+token}
                db.execute("INSERT INTO members VALUES (?,?,?,?,0)",(uid,name,"student",uuid4().hex))
                db.execute("INSERT INTO sessions VALUES (?,?,?)",(demo.digest(token),uid,time.time()+600))
                db.execute("INSERT INTO membership VALUES (?,?)",(uid,"other" if name=="C" else "research"))

        def post(who, route, payload=None, code=200):
            resp=client.post("/demo/"+route,headers=auth[who],json=payload or {})
            assert resp.status_code==code,(route,resp.status_code,resp.text[:120])
            return resp.json()

        def state(who):
            response=client.get("/demo/state",headers=auth[who])
            assert response.is_success
            return response.json()

        def send(who,prompt,wait=True,**options):
            payload=dict(prompt=prompt,domain="auto",project_id="research",request_id=str(uuid4()))|options
            tid=post(who,"tasks",payload)["id"]
            for _ in range(220):
                entry=next(t for t in state(who)["tasks"] if t["id"]==tid)
                if entry["status"] in (("done","draft") if wait else ("running",)):
                    return entry
                assert entry["status"]!="failed",entry["result"]
                time.sleep(.012)
            pytest.fail("timed out waiting for simulated execution")
        yield client,post,state,send,auth,identities,calls,steering,path


def test_search_old_share_private_plans_and_approved_evidence(space):
    client,post,state,send,auth,ids,calls,_,path = space
    teacher=send("T","请梳理已有记录")
    def share(body):
        return post("T",f"tasks/{teacher['id']}/share",{"text":body})['id']
    first=share("蓝莓折射实验 n=31，参照组已复测")
    for i in range(16):
        share("年度财务材料 "+str(i))
    note = post("T","notes",dict(request_id=str(uuid4()),project_id="research",
                     title="蓝莓折射实验内部备注",body="仅教师旧笔记"))["id"]
    post("T","plans",dict(request_id=str(uuid4()),project_id="research",title="蓝莓数据归档",due="2027-02-15"))
    student = send("A","蓝莓折射实验结果怎样")
    assert "n=31" in calls[-1]["prompt"] and "仅教师旧笔记" not in calls[-1]["prompt"]
    assert any(r["ref"]=="share:"+first and r["label"]=="共享1" for r in student["evidence"])
    assert not post("C","knowledge",dict(across=True,q="蓝莓"))["results"]
    post("B","knowledge",dict(across=True,ref="note:"+note),404)
    post("C","knowledge",dict(project_id="research",q="蓝莓"),403)
    send("T","蓝莓折射实验及截止计划")
    assert "仅教师旧笔记" in calls[-1]["prompt"] and "2027-02-15" in calls[-1]["prompt"]
    follow = send("A","精简回答",parent_id=student["id"])
    assert follow["domains"]==student["domains"]
    assert client.delete("/demo/shares/"+first,headers=auth["T"]).is_success
    assert all(t["unavailable"] and not t["evidence"] for t in state("A")["tasks"])
    assert not post("A","knowledge",dict(q="蓝莓",across=True))["results"]
    send("A","蓝莓折射实验")
    assert "n=31" not in calls[-1]["prompt"] and calls[-1]["scope"]!=calls[0]["scope"]
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA quick_check").fetchone()[0]=="ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall()==[]


def test_student_private_notes_hidden_even_with_direct_task_ids(space):
    client,post,state,send,auth,ids,calls,_,path = space
    nid=post("A","notes",dict(project_id="research",title="独立记录",body="紫晶沉积曲线",
                              request_id=str(uuid4())))["id"]
    post("B","tasks",dict(project_id="research",prompt="复核",request_id=str(uuid4()),
                           source_ref="note:"+nid,source_version=1),404)
    post("A","tasks",dict(project_id="research",prompt="复核",request_id=str(uuid4()),
                           source_ref="note:"+nid,source_version=2),409)
    first = send("A","请帮我核查",source_ref="note:"+nid,source_version=1)
    assert "紫晶沉积曲线" in calls[-1]["prompt"] and first["private"]
    second = send("A","精简回答",parent_id=first["id"])
    assert second["private"] and not state("T")["tasks"] and not state("B")["tasks"]
    assert not post("T","knowledge",dict(q="紫晶",across=True))["results"]
    for route in ("reply","share","rule"):
        post("T",f"tasks/{first['id']}/{route}",dict(text="不得访问"),404)
    post("T","notes",dict(title="引用",body="test",project_id="research",source_id=first["id"],
                           request_id=str(uuid4())),404)
    post("A",f"notes/{nid}/archive",dict(confirm=True,version=1))
    assert all(t["unavailable"] for t in state("A")["tasks"])


def test_confirmed_report_and_feedback_become_scoped_revisable_memory(space):
    client,post,state,send,auth,ids,calls,_,path = space
    rid=post("A","reports",dict(project_id="research",request_id=str(uuid4()),
              title="薄膜复核",progress="原始硫化样片共 21 片。",blockers="环境缺档",plan="增加样本"))["id"]
    assert not state("A")["memory"]["items"]
    post("T","reports/"+rid+"/review",dict(decision="accepted",feedback="以后每次先给结论，再列环境条件。"))
    saved=state("T")["memory"]["items"]
    assert {i["kind"] for i in saved}=={"preference","fact","feedback"}
    fact = next(i for i in saved if i["kind"]=="fact")
    candidate=next(i for i in saved if i["status"]=="pending")
    assert len(state("A")["memory"]["items"])==2 and not state("B")["memory"]["items"]
    assert "21 片" in post("A","memory/"+fact["id"]+"/source")["body"]
    post("B","memory/"+fact["id"]+"/source",code=404)
    post("B","memory/"+fact["id"]+"/history",code=403)
    send("A","导师上次对硫化样片有什么指导")
    assert "21 片" in calls[-1]["prompt"] and "先给结论" in calls[-1]["prompt"]
    send("B","导师上次对硫化样片有什么指导")
    assert "21 片" not in calls[-1]["prompt"] and "先给结论" not in calls[-1]["prompt"]
    post("T","memory/"+candidate["id"],dict(action="approve",revision=1,text="汇报时先列主要发现。"))
    send("B","梳理汇报安排")
    assert "先列主要发现" in calls[-1]["prompt"] and "环境缺档" not in calls[-1]["prompt"]
    route = "memory/"+fact["id"]
    post("T",route,dict(action="correct",text="硫化样片订正为 23 片",revision=1))
    post("T",route,dict(action="withdraw",revision=1),409)
    assert state("A")["tasks"][0]["unavailable"]
    send("A","上次硫化样片的进展")
    assert "23 片" in calls[-1]["prompt"] and "21 片" not in calls[-1]["prompt"]
    post("T",route,dict(action="withdraw",revision=2))
    send("A","上次硫化样片的进展")
    assert "23 片" not in calls[-1]["prompt"] and "21 片" not in calls[-1]["prompt"]
    post("T",route,dict(action="restore",revision=3))
    assert [i["revision"] for i in post("T",route+"/history")]==[4,3,2,1]
    assert "23 片" in post("A","knowledge",dict(q="硫化",kind="fact",across=True))["results"][0]["excerpt"]



def test_revision_families_and_assignment_memory(space):
    client,post,state,send,auth,ids,calls,_,path=space
    def rule(body, previous=None):
        rid=post("T","rules",dict(project_id="research",text=body,previous=previous))["id"]
        post("T","rules/"+rid+"/activate")
        return rid
    one=rule("每次说明复现实验的温度")
    two=rule("同时写明测量时长")
    newer=rule("写明室温和误差",one)
    res=send("A","怎样准备复核")
    assert {e["ref"] for e in res["evidence"] if e["kind"]=="rule"}=={"rule:"+two,"rule:"+newer}
    assert "测量时长" in calls[-1]["prompt"] and "复现实验的温度" not in calls[-1]["prompt"]
    post("T","rules/"+one+"/activate")
    send("A","怎样准备复核")
    assert "复现实验的温度" in calls[-1]["prompt"] and "室温和误差" not in calls[-1]["prompt"]
    post("T","rules/"+one+"/retire")
    assert [r["id"] for r in state("T")["rules"] if r["status"]=="active"]==[two]
    item=post("T","research",dict(project_id="research",owner_id=ids["A"],request_id=str(uuid4()),
             title="样品校验",kind="commitment",due="2027-01-01"))["id"]
    route="research/"+item+"/update"
    post("A",route,dict(status="reported",note="校验样品数量 97",version=1))
    assert not state("A")["memory"]["items"]
    post("T",route,dict(status="done",note="教师个人复盘记录",version=2))
    items=state("A")["memory"]["items"]
    assert len(items)==1 and items[0]["source_type"]=="practice" and "97" in items[0]["body"]
    assert not state("B")["memory"]["items"]
    send("A","上次样品校验进展如何")
    assert "97" in calls[-1]["prompt"] and "教师个人复盘记录" not in calls[-1]["prompt"]
    post("T",route,dict(status="open",note="需要继续验证",version=3))
    assert not state("A")["memory"]["items"]
    post("T","memory/"+items[0]["id"],dict(action="restore",revision=2),409)


def test_escalation_and_cross_task_feedback_do_not_expose_private_drafts(space):
    client,post,state,send,auth,ids,calls,_,path=space
    critical=send("A","申请 40 小时 GPU 机时")
    assert critical["status"]=="draft" and critical["briefing"] and critical["result"]
    assert not calls and not state("T")["tasks"]
    action = "tasks/"+critical["id"]
    post("B",action+"/confirm",{},409)
    post("T",action+"/reply",dict(text="不能越过确认"),404)
    post("A",action+"/confirm",dict(remarks="先做小样本核验"))
    assert "先做小样本核验" in state("T")["tasks"][0]["remarks"]
    post("T",action+"/reply",dict(text="下次用浅蓝磁珠先核对收敛条件。"))
    assert not calls
    send("A","导师上次关于浅蓝磁珠的指导")
    assert "先核对收敛条件" in calls[-1]["prompt"]
    send("B","导师上次关于浅蓝磁珠的指导")
    assert "先核对收敛条件" not in calls[-1]["prompt"]
    post("T",action+"/reply",dict(text="下次做两次空白对照，使用黄色磁珠。"))
    send("A","导师关于磁珠的指导")
    assert "黄色磁珠" in calls[-1]["prompt"] and "浅蓝磁珠" not in calls[-1]["prompt"]
    assert sum(i["status"]=="pending" for i in state("T")["memory"]["items"])==1


def test_student_steering_idempotent_across_completion_and_busy_boundaries(space):
    client,post,state,send,auth,ids,calls,steering,path=space
    first=send("A","hold-open 分析测量条件",wait=False)
    assert first["lane_id"].endswith(":research:auto")
    data=dict(project_id="research",prompt="再核对测量误差",domain="auto",
              request_id=str(uuid4()),steer_id=first["id"])
    response=post("A","tasks",data)
    assert response==dict(id=first["id"],steered=True)
    assert response==post("A","tasks",data)
    post("A","tasks",dict(data,request_id=str(uuid4()),prompt="申请调拨设备"),409)
    post("A","tasks",dict(data,request_id=str(uuid4()),project_id=None),409)
    post("B","tasks",dict(data,request_id=str(uuid4())),409)
    assert len(steering)==1 and len(state("A")["tasks"])==1
    assert state("A")["tasks"][0]["steers"]==[{"prompt":data["prompt"],"status":"sent"}]
    send("B","分析条件")
    for _ in range(140):
        if state("A")["tasks"][0]["status"]=="done":
            break
        time.sleep(.01)
    assert state("A")["tasks"][0]["status"]=="done"
    assert response==post("A","tasks",data)
    post("A","tasks",dict(data,request_id=str(uuid4())),409)
    assert len(calls)==2 and len(steering)==1


@pytest.mark.parametrize("question",["分析已上传材料","论文提交前看摘要","contact 界面","bash 脚本报错","消融实验能否证明假设"])
def test_research_queries_can_be_processed(question):
    assert not demo_dispatch.needs_review(question)


def test_provision_problem_keeps_invitation_and_rolls_back_identity(space,monkeypatch):
    client,post,state,send,auth,ids,calls,steering,path=space
    invite=post("T","invites",dict(project_ids=["research"]))["invite"]
    class Provision:
        uid=None
        def __call__(self,uid):
            self.uid=uid
            raise HTTPException(503,"空间暂时无法创建")
    fail=Provision()
    monkeypatch.setattr(demo_dispatch,'provision_student',fail)
    resp=client.post("/demo/login",json=dict(invite=invite,name="新成员",key="offline-student"))
    assert resp.status_code==503 and fail.uid
    assert len(state("T")["invitations"])==1
    assert all(u["id"]!=fail.uid for u in state("T")["members"])
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM student_accounts WHERE member_id=?",(fail.uid,)).fetchone()[0]==0


def test_dismissed_draft_remains_owner_only(space):
    _, post, state, send, *_ = space
    draft = send("A", "申请 40 小时 GPU 机时")
    assert draft["status"] == "draft"
    assert not state("T")["tasks"]
    post("A", "tasks/" + draft["id"] + "/cancel")
    assert state("A")["tasks"][0]["status"] == "cancelled"
    assert not state("T")["tasks"]


def test_confirmed_progress_correction_expires_sharing(space):
    _, post, state, send, _, _, calls, *_ = space
    rid = post("A", "reports", dict(
        project_id="research", request_id=str(uuid4()), title="蓝灰测量",
        progress="样片确认 81 个", blockers="缺环境记录", plan="清点"))["id"]
    post("T", f"reports/{rid}/review", dict(
        decision="accepted", feedback="记得说明温度", share_progress=True))
    item = next(x for x in state("T")["memory"]["items"] if x["kind"]=="fact")
    send("B", "样片数量有多少")
    assert "81 个" in calls[-1]["prompt"]
    old_review = send("A", "预审周报", domain="weekly", report_id=rid)
    def meeting():
        tid = post("T", "meetings", dict(project_id="research", report_ids=[rid],
                     request_id=str(uuid4())))["id"]
        for _ in range(140):
            if any(t["id"]==tid and t["status"]=="done" for t in state("T")["tasks"]):
                return tid
            time.sleep(.01)
        pytest.fail("meeting timed out")
    old_meeting = meeting()
    assert "81 个" in calls[-1]["prompt"]
    post("T", "memory/"+item["id"], dict(action="correct", revision=1, text="修订后为 64 个"))
    send("B", "样片数量有多少")
    assert "81 个" not in calls[-1]["prompt"]
    assert "64 个" not in calls[-1]["prompt"]
    assert state("B")["tasks"][1]["unavailable"]
    assert not state("B")["shares"]
    assert next(r for r in state("A")["tasks"] if r["id"]==old_review["id"])["unavailable"]
    post("T", "meetings/history", dict(project_id="research", task_id=old_meeting), 404)
    send("A", "再预审周报", domain="weekly", report_id=rid)
    assert "64 个" in calls[-1]["prompt"] and "81 个" not in calls[-1]["prompt"]
    meeting()
    assert "64 个" in calls[-1]["prompt"] and "81 个" not in calls[-1]["prompt"]
    post("T", "memory/"+item["id"], dict(action="withdraw", revision=2))
    meeting()
    assert "64 个" not in calls[-1]["prompt"] and "81 个" not in calls[-1]["prompt"]


def test_reconfirmed_commitment_relearns_new_report(space):
    _, post, state, send, _, ids, calls, *_ = space
    item = post("T", "research", dict(project_id="research", owner_id=ids["A"],
                request_id=str(uuid4()), title="对照复核", kind="commitment", due="2027-01-01"))["id"]
    route = f"research/{item}/update"
    post("A", route, dict(status="reported", note="原始数值 72", version=1))
    post("T", route, dict(status="done", note="教师私人备注", version=2))
    previous = state("A")["memory"]["items"][0]
    post("T", route, dict(status="open", note="重测", version=3))
    assert not state("A")["memory"]["items"]
    post("A", route, dict(status="reported", note="重测结果 29", version=4))
    post("T", route, dict(status="done", note="教师私人备注", version=5))
    current = state("A")["memory"]["items"]
    assert len(current)==1 and "重测结果 29" in current[0]["body"] and "72" not in current[0]["body"]
    assert current[0]["id"] == previous["id"] and current[0]["revision"] == 3
    post("T", "memory/"+previous["id"], dict(action="withdraw", revision=3))
    post("T", route, dict(status="open", note="再测", version=6))
    post("A", route, dict(status="reported", note="第三轮", version=7))
    post("T", route, dict(status="done", note="已确认", version=8))
    assert not state("A")["memory"]["items"]


def test_learning_without_foreground_page(space):
    _, post, _, _, _, _, calls, _, path = space
    rid = post("A", "reports", dict(
        project_id="research", request_id=str(uuid4()), title="离线收件",
        progress="对照组样品 53 件", blockers="记录有缺项", plan="补齐"))["id"]
    post("T", f"reports/{rid}/review", dict(
        decision="accepted", feedback="以后每次注明单位"))
    with sqlite3.connect(path) as db:
        for _ in range(70):
            count = db.execute("""SELECT count(*) FROM learning l JOIN kb_catalog c
              ON c.ref='memory:'||l.id WHERE l.source_id=? AND l.kind IN ('feedback','fact')""",(rid,)).fetchone()[0]
            if count==2:
                break
            time.sleep(.1)
        assert count==2
        assert db.execute("SELECT COUNT(*) FROM learning_inbox").fetchone()[0]==0
    assert not calls
