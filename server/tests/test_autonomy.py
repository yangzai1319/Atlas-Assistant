"""End-to-end heartbeat invariants with temporary data and a controllable clock."""

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app import autonomy
from app.db.autonomy import scan
from app.db.repository import Repository

BASE = "/api/v1/autonomy"


@pytest.fixture
def ready(client, auth_headers, settings, monkeypatch):
    client.headers.update(auth_headers)
    today = datetime.now(timezone.utc)
    monday = (today + timedelta(days=7 - today.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(autonomy, "now", lambda: monday)
    settings.autonomy_sources = {}
    result = client.put(BASE + "/schedule", json={"quiet_end": "22:00"})
    assert result.is_success
    return monday


def project(client, name="样品测量"):
    return client.post("/api/v1/projects", json={"name": name, "goal": "核对温度漂移"}).json()["project"]["project_id"]


def add(client, pid, section, **body):
    result = client.post(f"/api/v1/projects/{pid}/{section}", json=body)
    assert result.status_code == 201, result.text
    return result.json()["item"]["id"]


def notices(client, kind):
    return [n for n in client.get(BASE).json()["notices"] if n["kind"] == kind]


def test_auth_and_schedule_validation(client, auth_headers):
    assert client.get(BASE).status_code == 401
    assert client.post(BASE + "/scan").status_code == 401
    assert client.get(BASE + "/history").status_code == 401
    for bad in ({"morning": "25:00"}, {"offset": 841}, {"minutes": -1}, {"send": True}):
        assert client.put(BASE + "/schedule", headers=auth_headers, json=bad).status_code == 422


async def test_daily_weekly_quiet_restart_and_snooze(ready, client, settings, monkeypatch):
    pid = project(client)
    add(client, pid, "decisions", title="选择测量方法")
    add(client, pid, "actions", title="整理曲线", acceptance="复核误差")
    aid = add(client, pid, "actions", title="生成终稿", status="blocked", prerequisite="等待校准", acceptance="通过审核")
    add(client, pid, "milestones", title="提交终稿", due_date=ready.date().isoformat())
    client.put(BASE + "/schedule", json={"morning": "07:00", "quiet_start": "21:00", "quiet_end": "09:00"})
    await scan(settings, ready)
    assert not client.get(BASE).json()["notices"]
    assert not client.get(BASE + "/count").json()["count"]
    with sqlite3.connect(settings.db_path) as db:
        assert db.execute("SELECT count(*) FROM ws_events WHERE event_type='autonomy.ready'").fetchone()[0] == 0
    later = ready + timedelta(hours=1)
    monkeypatch.setattr(autonomy, "now", lambda: later)
    await asyncio.gather(scan(settings, later), scan(settings, later))
    assert len(notices(client, "weekly")) == len(notices(client, "daily")) == 1
    day = notices(client, "daily")[0]
    assert "选择测量方法" in day["reason"] and "整理曲线" in day["suggestion"]
    assert notices(client, "deadline")[0]["priority"] == 3
    assert client.get(BASE + "/count").json()["count"] == len(client.get(BASE).json()["notices"])
    url = BASE + "/notices/" + day["id"]
    assert client.post(url, json={"choice": "snooze"}).is_success
    await scan(settings, later + timedelta(minutes=59))
    assert not notices(client, "daily")
    await scan(settings, later + timedelta(hours=1))
    assert notices(client, "daily")[0]["id"] == day["id"]
    assert client.post(url, json={"choice": "dismiss", "note": "已知悉"}).is_success
    assert client.post(url, json={"choice": "ack"}).status_code == 409
    client.put(f"/api/v1/projects/{pid}/actions/{aid}", json={"title": "生成终稿", "acceptance": "通过审核"})
    await scan(settings, later + timedelta(days=1))
    assert not notices(client, "blocker")
    assert "已逾期" in notices(client, "deadline")[0]["title"]
    assert len(notices(client, "weekly")) == 1
    assert "生成终稿" in notices(client, "daily")[0]["reason"]
    events = client.get(BASE + "/history").json()["events"]
    assert any(e["action"] == "dismiss" and e["detail"] == "已知悉" for e in events)
    assert any(e["action"] == "closed" for e in events)
    assert all(e["lane_id"].startswith("autonomy:") for e in events)


async def test_observations_filters_recovery_and_evidence(ready, client, settings, tmp_path):
    log, feed = tmp_path / "simulation.log", tmp_path / "items.json"
    log.write_text("failed to converge", "utf8")
    feed.write_text(json.dumps([{"title": "新型温度计", "id": "paper-01"}, {"title": "其他学科"}]), "utf8")
    settings.autonomy_sources = {"观察": f"log:{log}", "论文": f"feed:{feed}"}
    pid, other = project(client), project(client, "第二组")
    aid = add(client, pid, "actions", title="下一轮仿真", acceptance="残差在范围内")
    assert client.put(BASE + "/projects/" + pid, json={
        "keywords": ["温度"], "sources": ["观察", "论文"], "estimates": {aid: {"compute": True}},
    }).is_success
    await scan(settings, ready)
    assert str(tmp_path) not in client.get(BASE).text
    assert "仿真异常" in client.get(BASE).json()["plan"][0]["deferred"]
    alert, = notices(client, "research")
    item, = notices(client, "opportunity")
    assert alert["project_id"] == item["project_id"] == pid
    assert "可能原因" in alert["reason"] and "残差" in alert["suggestion"]
    for n in [alert, item]:
        assert client.post(BASE + "/notices/" + n["id"], json={"choice": "save"}).is_success
    assert all(e["confidence"] == "unverified" for e in client.get("/api/v1/projects/" + pid).json()["evidence"])
    assert not client.get("/api/v1/projects/" + other).json()["evidence"]
    log.unlink()
    await scan(settings, ready)
    assert notices(client, "source") and not notices(client, "opportunity")
    assert "日志恢复" in client.get(BASE).json()["plan"][0]["deferred"]
    log.write_text("failed to converge", "utf8")
    await scan(settings, ready)
    assert not notices(client, "research") and not notices(client, "source")
    log.write_text("failed to converge\nrecovered", "utf8")
    await scan(settings, ready)
    assert not client.get(BASE).json()["plan"][0]["deferred"]
    log.write_text("out of memory", "utf8")
    await scan(settings, ready)
    assert notices(client, "research")[0]["title"] == "资源不足"


async def test_plan_and_review_use_only_linked_projects(ready, client, settings):
    a, b = project(client), project(client, "第二组")
    aid = add(client, a, "actions", title="运行试验", acceptance="通过")
    bid = add(client, b, "actions", title="整理清单", acceptance="逐条核对")
    add(client, a, "decisions", title="温度基准", status="decided", outcome="采用旧表", rationale="一致性较好")
    add(client, b, "evidence", summary="温度基准变化", confidence="disputed", source_ref="记录一", source_type="manual")
    client.put(BASE + "/projects/" + a, json={"priority": 3, "estimates": {aid: {"minutes": 60, "compute": True}}})
    client.put(BASE + "/schedule", json={"minutes": 60})
    await scan(settings, ready)
    tasks = client.get(BASE).json()["plan"]
    assert tasks[0]["id"] == aid and tasks[1]["deferred"] == "剩余时间不足"
    assert all(n["priority"] == 1 for n in notices(client, "review"))
    eid = add(client, a, "evidence", summary="温度偏移", confidence="disputed", source_ref="记录二", source_type="manual")
    client.put(BASE + "/schedule", json={"minutes": 60, "compute_available": False})
    await scan(settings, ready)
    tasks = client.get(BASE).json()["plan"]
    assert tasks[0]["id"] == bid and tasks[1]["deferred"] == "等待算力"
    review, = notices(client, "review")
    assert review["payload"]["evidence_id"] == eid and review["priority"] == 3
    assert client.post(BASE + "/notices/" + review["id"], json={"choice": "snooze"}).is_success
    add(client, a, "evidence", summary="温度待复核", source_ref="记录三", source_type="manual")
    await scan(settings, ready + timedelta(minutes=30))
    assert not notices(client, "review")
    await scan(settings, ready + timedelta(hours=1))
    assert "温度待复核" in notices(client, "review")[0]["reason"]
    await scan(settings, ready + timedelta(days=8))
    assert notices(client, "review")[0]["id"] != review["id"]
    assert notices(client, "idle")


async def test_heartbeat_rolls_back_and_retries(ready, client, settings, monkeypatch):
    project(client)
    async def broken(*args):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as guard:
        guard.setattr(Repository, "insert_event", broken)
        with pytest.raises(RuntimeError, match="interrupted"):
            await scan(settings, ready)
    assert client.get(BASE).json()["last"] is None
    await scan(settings, ready)
    assert len(notices(client, "daily")) == 1


async def test_goal_alignment_due_change_and_weekly_catchup(ready, client, settings, monkeypatch):
    pid = project(client)
    add(client, pid, "actions", title="打印清单", acceptance="复核")
    target = add(client, pid, "actions", title="校准温度漂移", acceptance="通过")
    cid = client.post(BASE + "/commitments", json={
        "project_id": pid, "person": "同事", "title": "交付曲线", "due_date": ready.date().isoformat(),
    }).json()["id"]
    await scan(settings, ready)
    dashboard = client.get(BASE).json()
    assert dashboard["plan"][0]["id"] == target
    assert notices(client, "commitment")
    revised = {"due_date": (ready + timedelta(days=15)).date().isoformat(),
               "updated_at": dashboard["commitments"][0]["updated_at"]}
    monkeypatch.setattr(autonomy, "now", lambda: ready + timedelta(minutes=1))
    path = BASE + "/commitments/" + cid
    assert client.put(path, json=revised).is_success
    assert client.put(path, json=revised).status_code == 409
    await scan(settings, ready + timedelta(days=8))
    await scan(settings, ready + timedelta(days=9))
    assert not notices(client, "commitment")
    assert len(notices(client, "weekly")) == 2
    assert any("改为" in n["reason"] for n in notices(client, "weekly"))
    assert any(e["action"] == "rescheduled" for e in client.get(BASE + "/history").json()["events"])


async def test_scan_endpoint_handles_invalid_source_without_exposing_config(ready, client, settings):
    pid = project(client)
    settings.autonomy_sources = {"实验": "malformed-private-path"}
    assert client.put(BASE + "/projects/" + pid, json={"sources": ["实验"]}).is_success
    assert client.post(BASE + "/scan").is_success
    assert "malformed-private-path" not in client.get(BASE).text
    assert notices(client, "source")
