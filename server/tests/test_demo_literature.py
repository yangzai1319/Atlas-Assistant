from __future__ import annotations

import asyncio
import json
import sqlite3

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.demo_literature as module
from app.demo_literature import (
    _Crossref,
    init_literature,
    literature_state,
    register_literature,
    watch_literature,
)


def database() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE members(id TEXT PRIMARY KEY, role TEXT NOT NULL);
        CREATE TABLE projects(id TEXT PRIMARY KEY);
        CREATE TABLE membership(member_id TEXT, project_id TEXT);
    """)
    db.executemany("INSERT INTO members VALUES (?,?)", [("student", "student"), ("other", "student")])
    db.execute("INSERT INTO projects VALUES ('p1')")
    db.execute("INSERT INTO membership VALUES ('student','p1')")
    init_literature(db)
    return db


def application(db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, transport):
    monkeypatch.setenv("ATLAS_LITERATURE_URL", "https://crossref.test/works")
    app = FastAPI()
    user = {"id": "student", "role": "student"}
    app.state.user = user
    register_literature(app, lambda: app.state.user, lambda: user, lambda: db)
    monkeypatch.setattr(module, "_crossref", _Crossref(transport))
    return app


def payload():
    return {"status": "ok", "message": {
        "total-results": 2,
        "items": [
            {"DOI": "10.1000/alpha", "title": ["<b>First paper</b>"],
             "author": [{"given": "Ada", "family": "Lovelace"}],
             "issued": {"date-parts": [[2025]]}, "container-title": ["Journal"]},
            {"DOI": "10.1000/alpha", "title": ["duplicate"]},
        ],
    }}


def test_search_uses_public_query_and_deduplicates(monkeypatch):
    seen = []
    def handler(request: httpx.Request):
        seen.append(request.url)
        return httpx.Response(200, json=payload())

    db = database()
    with TestClient(application(db, monkeypatch, httpx.MockTransport(handler))) as client:
        response = client.post("/demo/literature/search", json={"query": "single event DRAM", "page": 1})
    assert response.status_code == 200
    body = response.json()
    assert body["items"][0]["doi"] == "10.1000/alpha"
    assert body["items"][0]["verified"] is False
    assert body["skipped"] == 1
    assert seen[0].params["query.bibliographic"] == "single event DRAM"
    assert seen[0].params["rows"] == "10"
    assert seen[0].params["select"] == "DOI,title,author,issued,container-title,publisher,volume,issue,page,type"


def test_rejects_urls_and_keeps_subscriptions_private(monkeypatch):
    db = database()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload()))
    app = application(db, monkeypatch, transport)
    with TestClient(app) as client:
        bad = client.post("/demo/literature/search", json={"query": "https://private.example/prompt"})
        created = client.post("/demo/literature/subscriptions", json={"query": "DRAM", "project_id": "p1"})
    assert bad.status_code == 422
    assert created.status_code == 200
    state = literature_state(db, {"id": "student", "role": "student"})
    assert state["subscriptions"][0]["query"] == "DRAM"
    assert literature_state(db, {"id": "other", "role": "student"})["subscriptions"] == []


@pytest.mark.asyncio
async def test_watcher_records_new_dois_and_error(monkeypatch):
    db = database()
    monkeypatch.setenv("ATLAS_LITERATURE_URL", "https://crossref.test/works")
    monkeypatch.setattr(module, "_crossref", _Crossref(httpx.MockTransport(
        lambda request: httpx.Response(200, json=payload()))))
    db.execute("""INSERT INTO literature_topics(id,owner_id,query,normalized,due)
                  VALUES ('topic','student','DRAM','dram',0)""")
    await module._check_due(db)
    row = db.execute("SELECT checked_at,new_count,items FROM literature_topics WHERE id='topic'").fetchone()
    assert row["checked_at"] is not None and row["new_count"] is None
    assert json.loads(row["items"])[0]["doi"] == "10.1000/alpha"

    module._crossref = _Crossref(httpx.MockTransport(
        lambda request: httpx.Response(503, json={"message": "down"})))
    db.execute("UPDATE literature_topics SET due=0,version=version+1")
    await module._check_due(db)
    assert "HTTP 503" in db.execute(
        "SELECT error FROM literature_topics WHERE id='topic'").fetchone()[0]


@pytest.mark.asyncio
async def test_watcher_can_be_cancelled(monkeypatch):
    db = database()
    monkeypatch.setenv("ATLAS_LITERATURE_URL", "")
    task = asyncio.create_task(watch_literature(db))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_cache_scope_expiry_revocation_and_rate(monkeypatch):
    db = database()
    requests = []

    def handler(request):
        requests.append(request)
        assert not request.content
        assert set(request.url.params) == {"query.bibliographic", "rows", "offset", "select"}
        assert not {"cookie", "authorization", "x-atlas-member"}.intersection(request.headers)
        return httpx.Response(200, json=payload())

    app = application(db, monkeypatch, httpx.MockTransport(handler))
    path = "/demo/literature/search"
    with TestClient(app) as client:
        def search():
            return client.post(path, json={"query": "public", "page": 2})

        first = search()
        assert first.headers["cache-control"] == "private, no-store"
        assert requests[0].url.params["offset"] == "10"
        assert search().json()["cached"] and len(requests) == 1
        app.state.user["id"] = "other"
        assert search().status_code == 429
        module._crossref.ready_at = 0
        assert not search().json()["cached"] and len(requests) == 2
        db.execute("UPDATE members SET role='revoked' WHERE id='other'")
        assert search().status_code == 403
        assert not literature_state(db, app.state.user)["enabled"]
        app.state.user["id"] = "student"
        module._crossref.ready_at = 0
        monkeypatch.setattr(module.time, "time", lambda: first.json()["fetched_at"] + 601)
        assert not search().json()["cached"] and len(requests) == 3


def test_public_only_and_no_redirect_or_stale_reuse(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(200, json=payload(), headers={"cache-control": "no-store"})
        return httpx.Response(302, headers={"location": "https://other.test/works"})

    app = application(database(), monkeypatch, httpx.MockTransport(handler))
    path = "/demo/literature/search"
    with TestClient(app) as client:
        for body in [{"query": "public", "url": "https://other.test/works"},
                     {"query": "title", "materials": "draft"}, {"query": "line\nmore"},
                     {"query": "file:local"}, {"query": "x", "page": 101}]:
            assert client.post(path, json=body).status_code == 422
        assert client.post(path, json={"query": "public"}).status_code == 200
        module._crossref.ready_at = 0
        assert client.post(path, json={"query": "public"}).status_code == 502
        for url in ["", "http://service.test/works", "https://user@service.test/works",
                    "https://service.test/works?q=1", "https://service.test/other"]:
            monkeypatch.setenv("ATLAS_LITERATURE_URL", url)
            assert client.post(path, json={"query": "public"}).status_code == 503
        assert len(seen) == 2


@pytest.mark.asyncio
async def test_topic_lifecycle_new_items_and_loss_of_access(monkeypatch):
    db = database()
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.params["sort"] == "created"
        assert request.url.params["query.bibliographic"] == "topic"
        result = payload()
        if len(calls) > 1:
            result["message"]["items"][1].update(DOI="10.1000/beta", title=["New"])
        return httpx.Response(200, json=result)

    app = application(db, monkeypatch, httpx.MockTransport(handler))
    path = "/demo/literature/subscriptions"

    async def check():
        db.execute("UPDATE literature_topics SET due=0")
        db.commit()
        module._crossref.ready_at = 0
        await module._check_due(db)

    with TestClient(app) as client:
        body = {"query": "topic", "project_id": "p1"}
        sid = client.post(path, json=body).json()["id"]
        assert client.post(path, json=body).json()["existing"]
        base = path + "/" + sid
        await check()
        assert client.post(base + "/pause", json={"paused": True}).json()["paused"]
        await check()
        assert len(calls) == 1
        assert not client.post(base + "/pause", json={"paused": False}).json()["paused"]
        await check()
        details = client.post(base + "/items", json={})
        assert "no-store" in details.headers["cache-control"]
        assert details.json()["new_count"] == 1
        assert [w["title"] for w in details.json()["items"]] == ["New", "First paper"]
        await check()
        assert client.post(base + "/items", json={}).json()["new_count"] == 0
        app.state.user["id"] = "other"
        assert client.post(path, json=body).status_code == 403
        assert client.post(base + "/items", json={}).status_code == 404
        assert client.delete(base).status_code == 404
        app.state.user["id"] = "student"
        db.execute("DELETE FROM membership")
        db.commit()
        assert not literature_state(db, app.state.user)["subscriptions"]
        assert client.post(base + "/items", json={}).status_code == 404
        assert client.post(base + "/pause", json={"paused": True}).status_code == 404
        await check()
        assert len(calls) == 3
        db.execute("INSERT INTO membership VALUES ('student','p1')")
        assert client.delete(base).status_code == 200
        assert not db.execute("SELECT 1 FROM literature_seen").fetchone()


@pytest.mark.asyncio
async def test_revoke_during_background_fetch_discards_response(monkeypatch):
    db = database()

    def handler(request):
        db.execute("DELETE FROM membership")
        db.commit()
        return httpx.Response(200, json=payload())

    app = application(db, monkeypatch, httpx.MockTransport(handler))
    with TestClient(app) as client:
        client.post("/demo/literature/subscriptions", json={"query": "topic", "project_id": "p1"})
        await module._check_due(db)
        assert not literature_state(db, app.state.user)["subscriptions"]
        assert not db.execute("SELECT 1 FROM literature_seen").fetchone()
        assert db.execute("SELECT items FROM literature_topics").fetchone()[0] == "[]"
