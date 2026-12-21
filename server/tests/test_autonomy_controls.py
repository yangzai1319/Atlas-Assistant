"""Authenticated autonomy controls against the per-test SQLite database."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import autonomy
from app.db.autonomy import scan


A = "/api/v1/autonomy"
P = "/api/v1/projects"
START = datetime(2030, 1, 2, 6, tzinfo=timezone.utc)
PROJECT = {"name": "样本复核", "goal": "核对记录"}
TASK = {"title": "复核记录", "acceptance": "逐条核对数量", "prerequisite": "收到清单", "approval": "required"}
DONE = {**TASK, "status": "done", "result": "数量一致"}


@pytest.fixture()
def api(client, auth_headers, monkeypatch) -> TestClient:
    client.headers.update(auth_headers)
    monkeypatch.setattr(autonomy, "now", lambda: START)
    response = client.put(f"{A}/schedule", json={"offset": 0, "quiet_start": "00:00", "quiet_end": "00:00"})
    assert response.status_code == 200, response.text
    return client


@pytest.fixture()
def scan_day(settings, monkeypatch):
    def run(day=0):
        instant = START + timedelta(days=day)
        monkeypatch.setattr(autonomy, "now", lambda: instant)
        asyncio.run(scan(settings, now=instant))

    return run


def _create(api, path, data):
    response = api.post(path, json=data)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def pid(api):
    return _create(api, P, PROJECT)["project"]["project_id"]


def _get(api, path=A):
    response = api.get(path)
    assert response.status_code == 200, response.text
    return response.json()


def _notices(api, kind):
    return [n for n in _get(api)["notices"] if n["kind"] == kind]


def _open_actions(api, pid):
    return [a for a in _get(api, f"{P}/{pid}")["actions"] if a["status"] != "done"]


def _enable(api, nid):
    return api.post(f"{A}/notices/{nid}", json={"choice": "enable"})


def test_controls_require_authentication(client):
    assert _enable(client, "unknown").status_code == 401
    assert client.put(f"{A}/rules/unknown", json={"enabled": True}).status_code == 401
    assert client.post(f"{A}/commitments/unknown/fulfill", json={"result": "已交付"}).status_code == 401


def test_only_three_matching_completions_suggest_and_wait_for_confirmation(api, pid, scan_day):
    path = f"{P}/{pid}/actions"
    _create(api, path, {**DONE, "approval": "manual"})
    for _ in range(2):
        _create(api, path, DONE)
        scan_day()
        assert not _notices(api, "candidate")
    pending = _create(api, path, TASK)["item"]
    scan_day()
    assert not _notices(api, "candidate")

    assert api.put(f"{path}/{pending['id']}", json=DONE).status_code == 200
    scan_day()
    [candidate] = _notices(api, "candidate")
    assert candidate["project_id"] == pid
    assert candidate["payload"] == TASK
    scan_day(7)
    assert _notices(api, "candidate") == [candidate]
    assert not _get(api)["rules"]
    assert not _open_actions(api, pid)

    path = f"{A}/notices/{candidate['id']}"
    assert api.post(path, json={"choice": "save"}).status_code == 422
    assert api.post(path, json={"choice": "ack"}).status_code == 200
    assert _enable(api, candidate["id"]).status_code == 409
    scan_day(14)
    assert not _get(api)["rules"]
    assert not _open_actions(api, pid)


def test_matching_completions_accumulate_within_project_across_other_work(api, pid, scan_day):
    other = _create(api, P, {**PROJECT, "name": "独立项目"})["project"]["project_id"]
    _create(api, f"{P}/{other}/actions", DONE)
    for action in (DONE, DONE, {**DONE, "title": "整理清单"}):
        _create(api, f"{P}/{pid}/actions", action)
    scan_day()
    assert not _notices(api, "candidate")

    _create(api, f"{P}/{pid}/actions", DONE)
    scan_day()
    [notice] = _notices(api, "candidate")
    assert notice["project_id"] == pid
    assert notice["payload"] == TASK
    assert _enable(api, notice["id"]).status_code == 200


@pytest.fixture()
def candidate(api, pid, scan_day):
    for _ in range(3):
        _create(api, f"{P}/{pid}/actions", DONE)
    scan_day()
    [notice] = _notices(api, "candidate")
    return notice["id"]


@pytest.mark.parametrize("change", [{"prerequisite": "收到修订稿"}, {"acceptance": "核对签字"}],
                         ids=["prerequisite", "acceptance"])
def test_confirmation_rechecks_conditions_before_and_after_rescan(api, pid, candidate, scan_day, change):
    action = _get(api, f"{P}/{pid}")["actions"][0]
    changed = {**DONE, **change}
    assert api.put(f"{P}/{pid}/actions/{action['id']}", json=changed).status_code == 200
    assert _enable(api, candidate).status_code == 409
    scan_day()
    assert not _notices(api, "candidate")
    assert _enable(api, candidate).status_code == 409
    assert not _get(api)["rules"]


@pytest.fixture()
def rule(api, candidate):
    response = _enable(api, candidate)
    assert response.status_code == 200, response.text
    return candidate


def test_weekly_rule_creates_once_and_skips_outstanding_work(api, pid, rule, scan_day):
    assert _enable(api, rule).status_code == 409
    [stored] = _get(api)["rules"]
    assert stored["notice_id"] == rule and stored["project_id"] == pid
    assert stored["enabled"] and stored["next_due"] == "2030-01-09"
    assert not _open_actions(api, pid)
    scan_day(6)
    assert not _open_actions(api, pid)
    scan_day(7)
    [todo] = _open_actions(api, pid)
    assert {key: todo[key] for key in TASK} == TASK
    assert todo["status"] == "todo" and todo["result"] == ""
    scan_day(7)
    assert _open_actions(api, pid) == [todo]
    assert _get(api)["rules"][0]["next_due"] == "2030-01-16"
    assert not _notices(api, "candidate")

    scan_day(14)
    scan_day(14)
    assert _open_actions(api, pid) == [todo]
    assert _get(api)["rules"][0]["next_due"] == "2030-01-23"
    events = [e["action"] for e in _get(api, f"{A}/history")["events"] if e["notice_id"] == rule]
    assert events.count("created") == events.count("skipped") == 1


def test_paused_rule_resumes_with_a_fresh_week(api, pid, rule, scan_day):
    path = f"{A}/rules/{rule}"
    assert api.put(path, json={"enabled": False}).status_code == 200
    assert not _get(api)["rules"][0]["enabled"]
    scan_day(7)
    assert not _open_actions(api, pid)
    assert api.put(path, json={"enabled": True}).status_code == 200
    [resumed] = _get(api)["rules"]
    assert resumed["enabled"] and resumed["next_due"] == "2030-01-16"
    scan_day(13)
    assert not _open_actions(api, pid)
    scan_day(14)
    assert len(_open_actions(api, pid)) == 1


def test_paused_project_suppresses_enabled_rule(api, pid, rule, scan_day):
    assert api.put(f"{P}/{pid}", json={**PROJECT, "status": "paused"}).status_code == 200
    scan_day(7)
    assert _get(api)["rules"][0]["enabled"]
    assert not _open_actions(api, pid)


def test_commitment_can_be_fulfilled_once_and_cannot_enable_a_rule(api, pid, scan_day):
    data = {"project_id": pid, "person": "同学", "title": "交付清单", "due_date": "2030-01-02"}
    cid = _create(api, f"{A}/commitments", data)["id"]
    scan_day()
    [promise] = _get(api)["commitments"]
    assert {key: promise[key] for key in data} == data
    assert promise["id"] == cid and promise["result"] == ""
    [notice] = _notices(api, "commitment")
    assert notice["payload"]["id"] == cid
    assert _enable(api, notice["id"]).status_code == 422
    assert not _get(api)["rules"]

    path = f"{A}/commitments/{cid}/fulfill"
    assert api.post(path, json={"result": "已交付"}).status_code == 200
    assert api.post(path, json={"result": "替换记录"}).status_code == 409
    scan_day()
    assert not _notices(api, "commitment")
    [stored] = _get(api)["commitments"]
    assert stored["id"] == cid and stored["result"] == "已交付"


def test_invalid_sources_and_foreign_estimates_leave_policy_unchanged(api, pid):
    other = _create(api, P, {**PROJECT, "name": "独立项目"})["project"]["project_id"]
    aid = _create(api, f"{P}/{pid}/actions", TASK)["item"]["id"]
    estimate = {"estimates": {aid: {"minutes": 15}}}
    assert api.put(f"{A}/projects/{pid}", json=estimate).status_code == 200
    before = _get(api)["projects"]
    assert api.put(f"{A}/projects/{other}", json=estimate).status_code == 422
    assert api.put(f"{A}/projects/{pid}", json={"sources": ["unknown-source"]}).status_code == 422
    assert _get(api)["projects"] == before
