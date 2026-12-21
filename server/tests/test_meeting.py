"""Shared agenda, policy changes and review links, using an isolated workspace."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pymupdf
import pytest

from app.comparisons import process_comparisons
from app.harness.codex_client import TurnResult


@pytest.fixture
def desk(client, auth_headers):
    client.headers.update(auth_headers)

    def call(method, path, body=None, expected=200, **kwargs):
        r = client.request(method, "/api/v1"+path, json=body, **kwargs)
        assert r.status_code == expected, (r.status_code, r.text[:240])
        return r.json() if r.headers.get("content-type","").startswith("application/json") else r

    call("PUT", "/autonomy/schedule", {"quiet_start":"00:00","quiet_end":"00:00"})
    return call


def contact(desk, name="Student A", address="member@example.invalid"):
    return desk("POST","/contacts",{"display_name":name,"addresses":[address],
                                      "relationship":"student"},201)["contact"]["contact_id"]


def project(desk, owner="我", name="薄膜测量"):
    return desk("POST","/projects",{"name":name,"owner":owner,"goal":"核对温度"},201)["project"]["project_id"]


def upload(desk, name="周报.pdf"):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for i, line in enumerate(["研究周报" if name=="周报.pdf" else "条件对照", "汇报人：Student A", "课题：薄膜测量",
                                  "本周进展", "已完成低温复测。", "卡点", "缺少标尺，无法核对。"]):
            page.insert_text((40,45+27*i), line, fontname="china-s")
        blob = pdf.tobytes()
    return desk("POST","/media/upload",files={"file":(name,blob,"application/pdf")})["asset"]["asset_id"]


def test_shared_projects_and_first_silence(desk, settings):
    owner = contact(desk)
    partner = contact(desk,"石同学","shi@example.invalid")
    pid = project(desk,"Student A")
    path = f"/people/{partner}/projects/{pid}"
    desk("PUT",path)
    desk("PUT",path)
    assert not any(m["quiet"] for m in desk("GET","/people/overview")["members"])
    past = (datetime.now(timezone.utc) - timedelta(days=11)).isoformat()
    with sqlite3.connect(settings.db_path) as db:
        db.execute("UPDATE projects SET created_at=?", (past,))
        db.execute("UPDATE project_members SET joined_at=?", (past,))
    desk("POST",f"/projects/{pid}/evidence",{"source_type":"manual","source_ref":"导师笔记","summary":"新资料"},201)
    desk("POST","/autonomy/scan")
    notices = [n for n in desk("GET","/autonomy")["notices"] if n["kind"]=="student_quiet"]
    assert {n["payload"]["contact_id"] for n in notices} == {owner,partner}
    assert all(n["payload"]["source"]["href"]=="#projects/"+pid for n in notices)
    assert all(m["quiet_days"]==11 for m in desk("GET","/people/overview")["members"])
    desk("PUT","/autonomy/schedule",{"silence_days":10,"auto_followup":False})
    reminders = [n for n in desk("GET","/autonomy")["notices"] if n["kind"]=="student_quiet"]
    assert len(reminders) == 2 and all(not n["payload"]["draft"] and "跟进稿" not in n["suggestion"] for n in reminders)
    proposal = desk("POST","/notes/proposal",{"text":"石同学可以试试另一套测量方法"})
    assert proposal["contact"]["contact_id"]==partner and proposal["project_id"]==pid
    desk("PUT","/autonomy/schedule",{"silence_days":0})
    assert not any(m["quiet"] for m in desk("GET","/people/overview")["members"])
    assert not any(n["kind"]=="student_quiet" for n in desk("GET","/autonomy")["notices"])
    desk("PUT","/autonomy/schedule",{"silence_days":10,"auto_followup":False})
    assert not desk("GET",f"/people/{owner}/brief")["proposal"]["draft"]
    desk("DELETE",path)
    assert not desk("GET",f"/people/{partner}/brief")["quiet"]


def test_recent_handover_and_shared_report_matching(desk, settings):
    from app.weekly import identify
    cid = contact(desk)
    pid = project(desk)
    past = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    with sqlite3.connect(settings.db_path) as db:
        db.execute("UPDATE projects SET created_at=?", (past,))
    desk("PUT", f"/projects/{pid}", dict(name="薄膜测量", owner="Student A", goal="核对温度"))
    assert desk("GET", f"/people/{cid}/brief")["quiet_days"] == 0
    contacts = [dict(contact_id=cid, display_name="Student A", addresses=["member@example.invalid"]),
                dict(contact_id="other", display_name="Student A", addresses=[])]
    projects = [dict(project_id=pid, owner="Student A", name="测量")]
    args = (["Weekly Report"], "week.pdf", contacts, projects, {"sender_address": "member@example.invalid"})
    assert identify(*args)[2] is None
    assert identify(*args, [dict(contact_id=cid, project_id=pid)])[2] == pid


def test_offline_materials_do_not_queue_for_later_model_use(desk, settings):
    pid = project(desk)
    aid = upload(desk, "论文.pdf")
    desk("PUT","/autonomy/schedule",{"auto_compare":True})
    desk("POST",f"/projects/{pid}/evidence",dict(source_type="media",source_ref=aid,summary="资料"),201)
    with sqlite3.connect(settings.db_path) as db:
        assert db.execute("SELECT count(*) FROM comparison_jobs").fetchone()[0] == 0


def test_duplicate_people_and_meeting_notes(desk):
    cid = contact(desk)
    pid = project(desk)
    other = contact(desk,address="second@example.invalid")
    day = (datetime.now(timezone.utc)-timedelta(days=2)).date().isoformat()
    task = dict(person="Student A",title="提交复测数据",project_id=pid,due_date=day)
    desk("POST","/autonomy/commitments",task,409)
    desk("POST","/autonomy/commitments",dict(task,direction="incoming"),422)
    desk("POST","/autonomy/commitments",dict(task,direction="incoming",contact_id=cid),201)
    desk("POST","/autonomy/commitments",dict(task,contact_id=other),201)
    desk("POST","/autonomy/commitments",dict(task,person="访客"),201)
    desk("POST",f"/projects/{pid}/decisions",dict(title="组会决定",status="decided",outcome="使用同一温度",
                                                rationale="方便比较"),201)
    people = {m["contact_id"]:m for m in desk("GET","/people/overview")["members"]}
    assert people[cid]["overdue"]==1 and not people[other]["overdue"]
    assert people[cid]["projects"][0]["decision"]["outcome"]=="使用同一温度"
    assert desk("GET",f"/people/{cid}/brief")["proposal"]["draft"]
    desk("PUT","/autonomy/schedule",{"auto_followup":False})
    assert desk("GET",f"/people/{cid}/brief")["proposal"] is None
    assert not any(n["kind"]=="student_followup" for n in desk("GET","/autonomy")["notices"])


def test_report_switch_budget_and_shared_blocker(desk):
    cid = contact(desk)
    other = contact(desk,"石同学","shi@example.invalid")
    pid = project(desk,"石同学")
    for update in ({"desk_limit":4},{"silence_days":-1},{"silence_days":91}):
        desk("PUT","/autonomy/schedule",update,422)
    prefs = dict(quiet_start="00:00",quiet_end="00:00",auto_reports=False,desk_limit=0)
    desk("PUT","/autonomy/schedule",prefs)
    aid = upload(desk)
    assert not desk("GET","/reports")["reports"]
    rid = desk("POST","/reports/import/"+aid)["id"]
    assert not desk("POST","/reports/desk")["reports"]
    desk("PUT","/autonomy/schedule",dict(prefs,desk_limit=1))
    assert len(desk("POST","/reports/desk")["reports"])==1
    desk("PUT","/autonomy/schedule",dict(prefs,desk_limit=0))
    assert not desk("POST","/reports/desk")["reports"]
    desk("PUT","/autonomy/schedule",{"minutes":60})
    assert not desk("GET","/autonomy")["schedule"]["auto_reports"]
    row = next(m for m in desk("GET","/people/overview")["members"] if m["contact_id"]==cid)
    assert row["pending"]==1
    report = desk("GET","/reports/"+rid)
    desk("POST","/reports/"+rid+"/review",dict(version=1,contact_id=cid,project_id=pid,
         choices=[dict(id=e["id"],action="confirm") for e in report["entries"]]))
    people = {m["contact_id"]:m for m in desk("GET","/people/overview")["members"]}
    assert people[cid]["blockers"][0]["report_id"]==rid and not people[other]["blockers"]
    assert not people[cid]["pending"] and people[cid]["progress"]["page"]==1


@pytest.mark.parametrize("pdf",[False, True])
async def test_real_evidence_to_cited_comparison(desk,settings,pdf):
    pid = project(desk)
    decision = desk("POST",f"/projects/{pid}/decisions",dict(title="测量条件",status="decided",
                   outcome="使用 77 K",rationale="早期条件"),201)["item"]["id"]
    aid = upload(desk,"论文.pdf") if pdf else desk("POST","/media/upload",files={
        "file":("results.csv",b"id,temp\n1,300\n2,280\n","text/csv")})["asset"]["asset_id"]
    settings.harness_mode="codex"
    desk("PUT","/autonomy/schedule",{"auto_compare":True,"quiet_end":"00:00","quiet_start":"00:00"})
    desk("POST",f"/projects/{pid}/evidence",dict(source_type="media",source_ref=aid,summary="测试"),201)

    class Reader:
        mode="codex"

        async def ensure_thread(self, **kw):
            assert kw["sandbox_mode"]=="read-only" and "comparison:" in kw["system_instructions"]
            return "isolated"

        async def run_turn(self, **kw):
            material = json.loads(kw["prompt"])["material"]
            text = material[0]["text"] if pdf else material[1]["text"]
            return TurnResult("isolated","turn",json.dumps({"items":[dict(
                difference="温度条件需核对",condition="实际温度",quote=text,page=1 if pdf else None,
                line=None if pdf else 2,baseline_kind="decisions",baseline_id=decision,baseline_quote="使用 77 K")]}))

    await process_comparisons(settings,Reader())
    desk("POST","/autonomy/scan")
    notice, = [n for n in desk("GET","/autonomy")["notices"] if n["kind"]=="comparison"]
    assert notice["id"] in desk("POST","/reports/desk")["notices"]
    url = "/autonomy/notices/"+notice["id"]+"/source/"
    original = desk("GET",url+"0")
    if pdf:
        assert original.content.startswith(b"\x89PNG") and original.headers["x-quote-match"]=="full"
    else:
        assert "1,300" in original.text and "2,280" in original.text
    desk("GET",url+"1",expected=404)
    desk("POST","/autonomy/notices/"+notice["id"],{"choice":"ack"})
    assert notice["id"] not in desk("POST","/reports/desk")["notices"]
    assert desk("GET","/projects/"+pid)["decisions"][0]["outcome"]=="使用 77 K"
