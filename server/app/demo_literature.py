"""Public Crossref metadata and private keyword subscriptions for the demo gateway."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import sqlite3
import time
from collections import OrderedDict
from typing import Any, Callable, Mapping
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

PAGE_SIZE = 10
MAX_PAGE = 100
WINDOW = 20
INTERVAL = 12 * 3600
MAX_TOPICS = 8
_SELECT = "DOI,title,author,issued,container-title,publisher,volume,issue,page,type"
_UNAVAILABLE = "公开检索暂未启用，请管理员检查 ATLAS_LITERATURE_URL。"


class Keywords(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=120)

    @field_validator("query")
    @classmethod
    def public_terms(cls, value: str) -> str:
        if (not value.isprintable() or not value.strip()
                or re.search(r"//|www\.|@|\\|\b(?:https?|file|ftp|data|javascript):", value, re.I)):
            raise ValueError("请填写单行公开检索词。")
        return " ".join(value.split())


class Search(Keywords):
    page: int = Field(default=1, strict=True, ge=1, le=MAX_PAGE)


class Subscribe(Keywords):
    project_id: str | None = Field(default=None, min_length=1, max_length=200)


class Pause(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: StrictBool


def _endpoint() -> str:
    # The operator is the sole authority for the upstream host. No URL joins,
    # credentials, custom paths, query strings, redirects or proxy inheritance.
    url = os.environ.get("ATLAS_LITERATURE_URL", "")
    if len(url) <= 270 and re.fullmatch(r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-zA-Z]{2,63}(?::443)?/works",
                    url, re.ASCII | re.I) and url.endswith("/works"):
        return url
    return ""


def _text(value: Any, limit: int) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    if not isinstance(value, str):
        return ""
    clean = " ".join(re.sub(r"<[^>]*>", "", html.unescape(value)).split())
    return clean if len(clean) <= limit else clean[:limit] + "…"


def _work(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    doi = raw.get("DOI")
    title = _text(raw.get("title"), 500)
    if not title or not isinstance(doi, str) or not re.fullmatch(r"10\.[0-9]{4,9}/[^\s<>]{1,240}", doi):
        return None
    names = []
    authors = raw.get("author")
    if isinstance(authors, list):
        for author in authors[:6]:
            if isinstance(author, dict):
                name = _text(author.get("name"), 90) or " ".join(
                    _text(author.get(k), 60) for k in ("given", "family")
                ).strip()
                if name:
                    names.append(name)
        if names and len(authors) > 6:
            names.append("等")
    try:
        year = raw["issued"]["date-parts"][0][0]
        if type(year) is not int or not 1000 <= year <= 9999:
            year = None
    except (KeyError, TypeError, IndexError):
        year = None
    return dict(doi=doi, title=title, authors=names, year=year,
                venue=_text(raw.get("container-title"), 160) or _text(raw.get("publisher"), 160),
                volume=_text(raw.get("volume"), 32), issue=_text(raw.get("issue"), 32),
                pages=_text(raw.get("page"), 48), kind=_text(raw.get("type"), 60),
                source="Crossref", verified=False)


def _parse(content: bytes, limit: int) -> dict:
    try:
        payload = json.loads(content)
        message = payload["message"]
        items, total = message["items"], message["total-results"]
        if (payload.get("status") != "ok" or not isinstance(items, list)
                or type(total) is not int or total < len(items) or len(items) > limit):
            raise ValueError
        works = {}
        for raw in items:
            item = _work(raw)
            if item:
                works.setdefault(item["doi"].casefold(), item)
        if items and not works:
            raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError):
        raise HTTPException(502, "Crossref 返回的数据缺少有效的题录信息，请稍后重试。") from None
    return dict(items=list(works.values()), total=total, skipped=len(items) - len(works),
                fetched_at=int(time.time()))


class _Crossref:
    """One in-flight request per gateway, shared by the UI and watcher."""

    def __init__(self, transport=None):
        self.transport = transport
        self.busy = False
        self.ready_at = 0.0

    async def fetch(self, query: str, page: int | None = None) -> dict:
        url = _endpoint()
        if not url:
            raise HTTPException(503, _UNAVAILABLE)
        if self.busy or time.monotonic() < self.ready_at:
            raise HTTPException(429, "公开检索正在限频，请稍后再试。")
        rows = WINDOW if page is None else PAGE_SIZE
        params = {"query.bibliographic": query, "rows": rows, "select": _SELECT}
        if page is None:
            params.update(sort="created", order="desc")
        else:
            params["offset"] = (page - 1) * rows
        self.busy = True
        self.ready_at = time.monotonic() + 1.1
        try:
            async with asyncio.timeout(15), httpx.AsyncClient(
                transport=self.transport, follow_redirects=False, trust_env=False, timeout=10,
                headers={"Accept": "application/json", "User-Agent": "AtlasLiterature/1.0"},
            ) as client:
                async with client.stream("GET", url, params=params) as response:
                    if response.status_code == 429:
                        delay = response.headers.get("retry-after", "")
                        seconds = int(delay) if re.fullmatch(r"[0-9]{1,6}", delay) else 60
                        self.ready_at = time.monotonic() + max(60, seconds)
                        raise HTTPException(429, "Crossref 正在限频，请稍后再试。")
                    if response.status_code != 200:
                        raise HTTPException(502, f"Crossref 返回 HTTP {response.status_code}，请稍后重试。")
                    content = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(content) + len(chunk) > 2_000_000:
                            raise HTTPException(502, "题录响应过大，请缩小检索范围。")
                        content.extend(chunk)
                    result = _parse(bytes(content), rows)
                    policy = response.headers.get("cache-control", "").lower()
                    result["_cacheable"] = not re.search(r"no-store|no-cache|max-age\s*=", policy)
                    return result
        except (TimeoutError, httpx.TimeoutException):
            raise HTTPException(504, "Crossref 响应超时，请稍后重试。") from None
        except httpx.HTTPError:
            raise HTTPException(502, "暂时无法连接 Crossref，请稍后重试。") from None
        finally:
            self.busy = False


_crossref = _Crossref()


def init_literature(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS literature_topics(
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES members(id),
        project_id TEXT REFERENCES projects(id), query TEXT NOT NULL, normalized TEXT NOT NULL,
        paused INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1,
        due INTEGER NOT NULL, attempted_at INTEGER, checked_at INTEGER, error TEXT,
        new_count INTEGER, skipped INTEGER NOT NULL DEFAULT 0, items TEXT NOT NULL DEFAULT '[]'
    )""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS literature_unique
                  ON literature_topics(owner_id, coalesce(project_id,''), normalized)""")
    db.execute("""CREATE INDEX IF NOT EXISTS literature_due ON literature_topics(due) WHERE paused=0""")
    db.execute("""CREATE TABLE IF NOT EXISTS literature_seen(
        topic_id TEXT REFERENCES literature_topics(id) ON DELETE CASCADE,
        doi TEXT NOT NULL, PRIMARY KEY(topic_id,doi)
    )""")


# Recheck membership for reads, writes, and background work, including after network I/O.
_VISIBLE = """EXISTS (SELECT 1 FROM members m WHERE m.id=t.owner_id
    AND m.role IN ('student','teacher') AND (t.project_id IS NULL OR EXISTS (
        SELECT 1 FROM projects p WHERE p.id=t.project_id AND (m.role='teacher' OR EXISTS (
            SELECT 1 FROM membership a WHERE a.member_id=m.id AND a.project_id=p.id
        ))
    )))"""


def _active(db, user):
    return user["role"] in ("student", "teacher") and db.execute(
        "SELECT 1 FROM members WHERE id=? AND role=?", (user["id"], user["role"])
    ).fetchone() is not None


def literature_state(db: sqlite3.Connection, user: Mapping[str, Any]) -> dict:
    if not _active(db, user):
        return dict(enabled=False, subscriptions=[])
    rows = db.execute(
        f"""SELECT id,project_id,query,paused,due,attempted_at,checked_at,error,new_count,skipped
            FROM literature_topics t WHERE owner_id=? AND {_VISIBLE} ORDER BY rowid DESC""",
        (user["id"],),
    )
    return dict(enabled=bool(_endpoint()), subscriptions=[dict(r, paused=bool(r["paused"])) for r in rows])


def register_literature(app: FastAPI, actor: Callable, teacher: Callable, db_factory: Callable) -> None:
    # Teachers have exactly the same personal API as students.
    cache: OrderedDict[tuple, dict] = OrderedDict()

    async def private(response: Response, user=Depends(actor)):
        response.headers["Cache-Control"] = "private, no-store"
        if not _active(db_factory(), user):
            raise HTTPException(403, "当前身份已失效。")

    router = APIRouter(prefix="/demo/literature", dependencies=[Depends(private)])

    @router.post("/search")
    async def search(data: Search, user=Depends(actor)):
        endpoint = _endpoint()
        if not endpoint:
            raise HTTPException(503, _UNAVAILABLE)
        key = (user["id"], endpoint, data.query, data.page)
        now = time.time()
        while cache and next(iter(cache.values()))["fetched_at"] <= now - 600:
            cache.popitem(last=False)
        if key in cache:
            return dict(cache[key], cached=True)
        result = await _crossref.fetch(data.query, data.page)
        if not _active(db_factory(), user):
            raise HTTPException(403, "当前身份已失效。")
        result.update(query=data.query, page=data.page, cached=False,
                      has_more=data.page < MAX_PAGE and data.page * PAGE_SIZE < result["total"])
        if result.pop("_cacheable"):
            cache[key] = result
        if len(cache) > 128:
            cache.popitem(last=False)
        return result

    @router.post("/subscriptions")
    async def subscribe(data: Subscribe, user=Depends(actor)):
        if not _endpoint():
            raise HTTPException(503, _UNAVAILABLE)
        db, uid = db_factory(), user["id"]
        with db:
            if not db.execute(
                f"SELECT 1 FROM (SELECT ? AS owner_id, ? AS project_id) t WHERE {_VISIBLE}",
                (uid, data.project_id),
            ).fetchone():
                raise HTTPException(403, "没有该课题的访问权限。")
            args = (uid, data.project_id, data.query.casefold())
            prior = db.execute("""SELECT id FROM literature_topics
                                  WHERE owner_id=? AND project_id IS ? AND normalized=?""", args).fetchone()
            if prior:
                return {"id": prior[0], "existing": True}
            count = db.execute("SELECT count(*) FROM literature_topics WHERE owner_id=?", (uid,)).fetchone()[0]
            if count >= MAX_TOPICS:
                raise HTTPException(429, f"每人最多跟踪 {MAX_TOPICS} 个主题，请先移除部分主题。")
            sid = uuid4().hex
            db.execute("""INSERT INTO literature_topics(id,owner_id,project_id,normalized,query,due)
                          VALUES (?,?,?,?,?,?)""", (sid, *args, data.query, int(time.time())))
        return {"id": sid, "existing": False}

    def topic(db, uid, sid):
        row = db.execute(f"SELECT * FROM literature_topics t WHERE owner_id=? AND id=? AND {_VISIBLE}",
                         (uid, sid)).fetchone()
        if not row:
            raise HTTPException(404, "跟踪主题不存在或已移除。")
        return row

    @router.post("/subscriptions/{sid}/items")
    async def items(sid: str, user=Depends(actor)):
        row = topic(db_factory(), user["id"], sid)
        return dict(items=json.loads(row["items"]), checked_at=row["checked_at"], new_count=row["new_count"])

    @router.post("/subscriptions/{sid}/pause")
    async def pause(sid: str, data: Pause, user=Depends(actor)):
        db = db_factory()
        with db:
            row = topic(db, user["id"], sid)
            if row["paused"] != data.paused:
                db.execute("UPDATE literature_topics SET paused=?,version=version+1 WHERE id=?",
                           (data.paused, sid))
        return {"paused": data.paused}

    @router.delete("/subscriptions/{sid}")
    async def remove(sid: str, user=Depends(actor)):
        db = db_factory()
        with db:
            topic(db, user["id"], sid)
            db.execute("DELETE FROM literature_topics WHERE id=?", (sid,))
        return {"ok": True}

    app.include_router(router)


async def _check_due(db: sqlite3.Connection) -> None:
    if not _endpoint() or _crossref.busy or time.monotonic() < _crossref.ready_at:
        return
    row = db.execute(
        f"""SELECT * FROM literature_topics t WHERE paused=0 AND due<=? AND {_VISIBLE}
            ORDER BY due,rowid LIMIT 1""", (int(time.time()),)
    ).fetchone()
    if not row:
        return
    try:
        result = await _crossref.fetch(row["query"])
        error = None
    except HTTPException as exc:
        error = exc.detail
    now = int(time.time())
    with db:
        changed = db.execute(
            f"""UPDATE literature_topics AS t SET attempted_at=?,due=?,error=?,version=version+1
                WHERE id=? AND version=? AND paused=0 AND {_VISIBLE}""",
            (now, now + (3600 if error else INTERVAL), error, row["id"], row["version"]),
        )
        if not changed.rowcount or error:
            return
        fresh = []
        for item in result["items"]:
            if db.execute("INSERT OR IGNORE INTO literature_seen VALUES (?,?)",
                          (row["id"], item["doi"].casefold())).rowcount:
                fresh.append(dict(item, fetched_at=now))
        # Keep only a small reading list. The DOI index survives window changes.
        recent = (fresh + json.loads(row["items"]))[:WINDOW]
        count = len(fresh) if row["checked_at"] is not None else None
        db.execute("""UPDATE literature_topics SET checked_at=?,new_count=?,skipped=?,items=? WHERE id=?""",
                   (now, count, result["skipped"], json.dumps(recent, ensure_ascii=False), row["id"]))


async def watch_literature(db: sqlite3.Connection) -> None:
    while True:
        try:
            await _check_due(db)
        except sqlite3.Error:
            logging.getLogger(__name__).exception("文献订阅数据库暂不可用")
        await asyncio.sleep(30)
