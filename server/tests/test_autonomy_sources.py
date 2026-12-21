"""Synthetic feeds, log tails and transport doubles. No external connections."""

import asyncio
import ipaddress
import json
import os

import httpx
import pytest

from app import autonomy_sources as src


async def test_log_tail_dedup_recovery_and_recurrence(tmp_path):
    path = tmp_path / "solver.log"
    sources = {"solver": f"log:{path}"}
    path.write_bytes(b"Fatal error\n" + b"." * src._TAIL + b"\n")
    assert await src.collect(sources) == {"solver": []}
    with path.open("a", encoding="utf-8") as log:
        log.write("step 1: Newton did not converge token=hidden\n")
        log.write("step 2: 不收敛 /hidden/run\nout of memory hidden@lab.invalid\nnot recovered\n")
    problems = (await src.collect(sources))["solver"]
    assert [p["detail"] for p in problems] == ["不收敛", "out of memory"]
    assert "hidden" not in str(problems)
    assert all(set(p) == {"key", "title", "detail", "cause", "next"} and all(p.values()) for p in problems)
    with path.open("a", encoding="utf-8") as log:
        log.write("recovered\nFatal error\n仿真正常结束\n")
    assert await src.collect(sources) == {"solver": []}
    path.write_bytes(b"failed to converge\nSegmentation fault\n")
    again = (await src.collect(sources))["solver"]
    assert again[0]["key"] == problems[0]["key"]
    assert again[1]["title"] == "致命错误"


async def test_actual_rss_and_namespaced_atom(tmp_path):
    rss, atom = tmp_path / "rss", tmp_path / "atom"
    rss.write_text("""<?xml version="1.0"?><rss version="2.0"><channel><title>Lab</title>
      <item><title>实验进展</title><guid>paper-1</guid><link>https://paper.invalid/a?q=hidden#x</link>
      <description><![CDATA[<p>A &amp; B</p>]]></description><pubDate>Fri, 01 May 2026 12:30:00 GMT</pubDate>
      </item></channel></rss>""", encoding="utf-8")
    atom.write_text("""<feed xmlns="urn:example:atom"><entry>
      <id>urn:paper:2</id><title>Result</title><link rel="self" href="https://paper.invalid/feed"/>
      <link href="https://paper.invalid/paper/2"/><updated>2026-05-01T12:30:00Z</updated>
      <summary type="xhtml"><div xmlns="urn:example:xhtml">Some <b>text</b></div></summary>
      </entry></feed>""", encoding="utf-8")
    result = await src.collect({"r": f"feed:{rss}", "a": f"feed:{atom}"})
    r, a = result["r"][0], result["a"][0]
    assert r == dict(key=r["key"], title="实验进展", detail="A & B", ref="https://paper.invalid/a",
                     published="Fri, 01 May 2026 12:30:00 GMT")
    assert a == dict(key=a["key"], title="Result", detail="Some text", ref="https://paper.invalid/paper/2",
                     published="2026-05-01T12:30:00Z")


async def test_json_identity_limits_and_sensitive_fields(tmp_path):
    path = tmp_path / "feed.json"
    config = {"lab": f"feed:{path}"}
    row = dict(id="paper-1", title="A", summary="raw", url="https://paper.invalid/item")
    path.write_text(json.dumps([row, row]), encoding="utf-8-sig")
    [first] = (await src.collect(config))["lab"]
    assert first["detail"] == "raw" and first["published"] == ""
    row.update(title="A revised", summary="科研摘要" * 200)
    rows = [row, dict(title="hidden@lab.invalid", detail="Authorization: Bearer hidden",
                      published="C:\\hidden\\file", ref="https://user:hidden@lab.invalid/a")]
    rows += [dict(title=f"Paper {i}", summary="/hidden/path") for i in range(80)]
    path.write_text(json.dumps({"items": rows}), encoding="utf-8")
    result = (await src.collect(config))["lab"]
    assert len(result) == src._ITEMS and result[0]["key"] == first["key"]
    assert result[0]["detail"] == "科研摘要" * 150
    assert result[1]["ref"].startswith("lab#")
    assert "hidden" not in str(result)
    rows = [dict(title="Note", link=f"https://lab.invalid/article?id=hidden{i}") for i in range(2)]
    path.write_text(json.dumps(rows), encoding="utf-8")
    papers = (await src.collect(config))["lab"]
    assert len(papers) == 2 and "hidden" not in str(papers)


async def test_local_limits_and_errors_are_isolated(tmp_path):
    bad = {
        "doctype": b'<!DOCTYPE feed [<!ENTITY x "hidden">]><feed><entry><title>&x;</title></entry></feed>',
        "utf16": '<!DOCTYPE feed><feed/>'.encode("utf-16"),
        "deep": b"<feed>" * 40 + b"</feed>" * 40,
        "namespace": b'<feed xmlns="' + b"x" * 2048 + b'"/>',
        "nodes": b"<feed>" + b"<a/>" * 10001 + b"</feed>",
        "oversize": b"[]" + b" " * src._LIMIT,
        "html": b"<html/>", "broken": b"[{", "invalid": b"[null]",
    }
    specs = {}
    for alias, payload in bad.items():
        path = tmp_path / alias
        path.write_bytes(payload)
        specs[alias] = f"feed:{path}"
    ok = tmp_path / "good"
    ok.write_bytes(b"[]")
    specs.update(good=f"feed:{ok}", missing=f"log:{tmp_path / 'hidden'}", directory=f"log:{tmp_path}",
                 unc=r"log:\\hidden.invalid\share\data", scheme="file:hidden", empty="log:", bad=None)
    if hasattr(os, "mkfifo"):
        fifo = tmp_path / "pipe"
        os.mkfifo(fifo)
        specs["fifo"] = f"log:{fifo}"
    if os.name == "posix":
        link = tmp_path / "link"
        link.symlink_to(ok)
        specs["symlink"] = f"feed:{link}"
    result = await src.collect(specs)
    assert result.keys() == specs.keys() and result.pop("good") == []
    assert all(isinstance(v, str) and 0 < len(v) < 32 and "hidden" not in v for v in result.values())
    assert await src.collect({}) == {}


async def test_reject_unsafe_urls_before_connect(monkeypatch):
    lookups, connections = [], []

    async def resolve(host, *args, **kwargs):
        lookups.append(host)
        return [(None, None, None, "", (str(ipaddress.IPv6Address(1)), 443))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kw: connections.append(kw))
    specs = dict(http="feed:http://bad.invalid", remote_log="log:https://bad.invalid",
                 credentials="feed:https://user:hidden@bad.invalid", port="feed:https://bad.invalid:22/",
                 local="feed:https://local.invalid")
    result = await src.collect(specs)
    assert lookups == ["local.invalid"] and not connections
    assert all(isinstance(v, str) and "hidden" not in v for v in result.values())


async def test_https_pin_stream_limit_no_redirect_or_compression(monkeypatch):
    # TEST-NET-1 stands in for a public address only inside this mock.
    address = "192.0.2.1"
    monkeypatch.setattr(ipaddress.IPv4Address, "is_global", property(lambda self: True))
    calls = []

    async def resolve(host, *args, **kwargs):
        records = [(None, None, None, "", (address, 443))]
        if host == "mixed.invalid":
            records.append((None, None, None, "", (str(ipaddress.IPv6Address(1)), 443)))
        return records

    def respond(request):
        calls.append(request)
        return httpx.Response(
            302 if request.url.path == "/redirect" else 200,
            headers={"/redirect": {"Location": "https://other.invalid"},
                     "/encoded": {"Content-Encoding": "gzip"}}.get(request.url.path, {}),
            stream=httpx.ByteStream(b"[]" + (b" " * src._LIMIT if request.url.path == "/large" else b"")),
        )

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kw: httpx.MockTransport(respond))
    specs = {k: f"feed:https://feed.invalid/{k}" for k in ("ok", "redirect", "large", "encoded")}
    result = await src.collect({**specs, "mixed": "feed:https://mixed.invalid"})
    assert result.pop("ok") == [] and all(isinstance(v, str) for v in result.values())
    assert len(calls) == 4
    for request in calls:
        assert request.url.host == address
        assert request.headers["host"] == request.extensions["sni_hostname"] == "feed.invalid"


async def test_timeout_and_concurrency(monkeypatch):
    active = peak = 0

    async def slow(target):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(5)
        finally:
            active -= 1

    monkeypatch.setattr(src, "_download", slow)
    monkeypatch.setattr(src, "_TIMEOUT", 0.03)
    result = await src.collect({str(i): "feed:https://slow.invalid" for i in range(9)})
    assert peak == src._PARALLEL and active == 0
    assert set(result.values()) == {"采集超时"}
