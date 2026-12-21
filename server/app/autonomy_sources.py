"""Read-only inputs configured by the server. Never return raw exceptions or source paths."""

from __future__ import annotations

import asyncio
import hashlib
import html
import ipaddress
import json
import os
import re
import socket
import stat
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

import httpx

_TAIL = 64 * 1024
_LIMIT = 1024 * 1024
_ITEMS = 50
_TIMEOUT = 10
_PARALLEL = 4


def _read(target: str, log: bool) -> bytes:
    if target.replace("\\", "/").startswith("//") or ":" in target[2:] or "://" in target:
        raise ValueError
    path = Path(target)
    if os.name == "nt":
        reserved = getattr(os.path, "isreserved", lambda p: Path(p).is_reserved())
        if reserved(target):
            raise ValueError
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError
    if not stat.S_ISREG(info.st_mode):
        raise ValueError
    flags = getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with open(path, "rb", buffering=0, opener=lambda p, mode: os.open(p, mode | flags)) as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError
        if log:
            f.seek(max(0, info.st_size - _TAIL))
            return f.read(_TAIL)
        data = f.read(_LIMIT + 1)
        if len(data) > _LIMIT:
            raise ValueError
        return data


def _https(target: str):
    url = urlsplit(target)
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.port not in (None, 443)
            or "\\" in target or "%" in url.netloc or re.search(r"[\x00-\x20\x7f]", target)):
        raise ValueError
    return url


async def _download(target: str) -> bytes:
    host = _https(target).hostname.encode("idna").decode("ascii")
    records = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    for ip in addresses:
        if (not ip.is_global or ip.is_multicast or ip.is_reserved
                or (ip.version == 6 and (ip.is_site_local or ip.ipv4_mapped or ip.sixtofour or ip.teredo))):
            raise ValueError
    # Pin the validated address, keeping the original HTTP authority and TLS identity.
    # A single transport request avoids proxies, redirects and URL-bearing client logs.
    url = httpx.URL(target).copy_with(host=str(addresses[0]))
    request = httpx.Request("GET", url, headers={
        "Host": f"[{host}]" if ":" in host else host, "Accept-Encoding": "identity",
    }, extensions={"sni_hostname": host, "timeout": httpx.Timeout(5).as_dict()})
    async with httpx.AsyncHTTPTransport(trust_env=False) as transport:
        response = await transport.handle_async_request(request)
        try:
            if response.status_code != 200 or response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError
            if int(response.headers.get("content-length", 0)) > _LIMIT:
                raise ValueError
            data = bytearray()
            async for chunk in response.aiter_raw():
                if len(data) + len(chunk) > _LIMIT:
                    raise ValueError
                data.extend(chunk)
            return bytes(data)
        finally:
            await response.aclose()


def _key(alias: str, identity: str) -> str:
    return hashlib.sha256(f"{alias}\0{identity}".encode()).hexdigest()[:32]


_ISSUES = (
    (r"failed to converge|did not converge|not converged|non[- ]?convergen(?:ce|t)|convergence fail(?:ed|ure)|"
     r"step size too small|time step too small|diverg(?:ed|ence)|不收敛|未收敛|收敛失败|步长过小|发散",
     "求解不收敛", "初值、边界条件或步长可能不合适", "核对最后收敛点和残差，保留检查点后评估缩小步长"),
    (r"out of memory|\boom(?:[-_]?kill(?:er|ed)?)?\b|cannot allocate memory|memory limit exceeded|"
     r"no space left on device|disk quota exceeded|resource exhausted|内存不足|磁盘空间不足|资源耗尽",
     "资源不足", "内存、存储或作业配额可能不足", "查看资源用量和配额，保留现场并联系调度者"),
    (r"\bfatal(?: error)?\b|segmentation fault|segfault|floating point exception|simulation aborted|"
     r"致命错误|段错误|仿真中止",
     "致命错误", "输入、数值状态或求解器运行环境可能异常", "保留日志与检查点，核对首个报错和输入版本"),
)
_RECOVERY = re.compile(
    r"\b(?:recovered|converged successfully|(?:completed|finished|terminated) (?:successfully|normally)|"
    r"normal termination|exit(?:ed with)? (?:code|status)[:= ]+0)\b|\bconverged[.!]?\s*$|^\s*success\s*$|"
    r"已恢复|恢复正常|成功收敛|已收敛|正常结束|仿真成功", re.I)


def _log(alias: str, data: bytes) -> list[dict[str, str]]:
    if b"\0" in data:
        raise ValueError
    issues = {}
    for line in data.decode("utf-8", "replace").splitlines():
        if _RECOVERY.search(line) and not re.search(r"\b(?:not|never|no|failed|non)\b|未恢复|尚未", line, re.I):
            issues.clear()
            continue
        for pattern, title, cause, action in _ISSUES:
            if hit := re.search(pattern, line, re.I):
                # Only copy the matched diagnostic, never arbitrary surrounding log data.
                issues[title] = dict(key=_key(alias, title), title=title, detail=hit[0], cause=cause, next=action)
    return list(issues.values())


class _Tree(ET.TreeBuilder):
    depth = count = 0

    def doctype(self, *args):
        raise ValueError

    def start_ns(self, prefix, uri):
        if len(uri) > 1024:
            raise ValueError

    def start(self, tag, attrs):
        self.depth += 1
        self.count += 1
        if self.depth > 32 or self.count > 10000:
            raise ValueError
        return super().start(tag.rsplit("}", 1)[-1], attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag.rsplit("}", 1)[-1])


def _xml(data: bytes):
    root = ET.fromstring(data, parser=ET.XMLParser(target=_Tree()))
    if root.tag == "feed":
        entries = root.findall("entry")
    elif root.tag == "rss" and root.find("channel") is not None:
        entries = root.findall("channel/item")
    elif root.tag == "RDF":
        entries = root.findall("item")
    else:
        raise ValueError
    for entry in entries:
        fields = {child.tag: "".join(child.itertext()).strip() for child in entry}
        for link in entry.findall("link"):
            if link.get("rel", "alternate") == "alternate" and link.get("href"):
                fields["link"] = link.get("href")
                break
        yield fields


_SENSITIVE = re.compile(
    r"authorization|bearer\s|cookie|password|passwd|secret|token[\s:=/_-]|api[ _-]?key|private key|"
    r"(?:key|auth|pwd)\s*[:=]|密钥|密码|令牌|凭证|\b(?:sk-|eyJ)[\w.-]{6,}|[a-z0-9_-]{32,}|://|@|[a-z]:[\\/]|\\"
    r"|(?:^|\s|[=('\"])/[\w.]|(?:\d{1,3}\.){3}\d{1,3}|::|(?:[\da-f]+:){3}", re.I)


def _text(value: str, limit: int) -> str:
    value = html.unescape(value[:4096])
    value = re.sub(r"<[^<>]*>", " ", value)
    value = " ".join("".join(c for c in value if c.isprintable() or c.isspace()).split())
    return "[已脱敏]" if _SENSITIVE.search(value) else value[:limit]


def _reference(value: str) -> str:
    if not value or len(value) > 2048:
        return ""
    if re.fullmatch(r"[\w.-]{1,80}", value) and not _SENSITIVE.search(value):
        return value
    try:
        url = _https(value)
    except ValueError:
        return ""
    if (not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", url.hostname)
            or url.hostname.endswith((".internal", ".local", ".localhost", ".lan"))
            or not re.fullmatch(r"[/\w.-]{0,256}", url.path)
            or _SENSITIVE.search(url.hostname + url.path)):
        return ""
    return f"https://{url.hostname}{url.path}"


def _feed(alias: str, data: bytes) -> list[dict[str, str]]:
    if data.removeprefix(b"\xef\xbb\xbf").lstrip().startswith((b"[", b"{")):
        rows = json.loads(data)
        if isinstance(rows, dict):
            rows = rows.get("items")
        if not isinstance(rows, list):
            raise ValueError
    else:
        rows = _xml(data)
    items = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError

        def field(*names):
            return next((row[n].strip() for n in names if isinstance(row.get(n), str) and row[n].strip()), "")

        detail = field("detail", "summary", "description", "content", "encoded", "content_text", "content_html")
        title = field("title") or detail
        if not title:
            raise ValueError
        uid = field("id", "guid", "key")
        if not uid and type(row.get("id")) is int:
            uid = str(row["id"])
        link = field("ref", "link", "url")
        ref = _reference(link) or _reference(uid)
        # Query strings may distinguish articles but must never appear in the result.
        key = _key(alias, uid or (link if "?" in link else ref) or title)
        items[key] = dict(
            key=key, title=_text(title, 200), detail=_text(detail, 600), ref=ref or f"{alias}#{key}",
            published=_text(field("published", "pubDate", "updated", "date", "date_published"), 80),
        )
        if len(items) >= _ITEMS:
            break
    return list(items.values())


async def collect(sources: dict[str, str]) -> dict[str, list[dict[str, str]] | str]:
    """Collect independently, preserving configured aliases and suppressing sensitive errors."""
    slots = asyncio.Semaphore(_PARALLEL)

    async def one(alias, spec):
        async with slots:
            try:
                async with asyncio.timeout(_TIMEOUT):
                    kind, _, target = spec.partition(":")
                    if kind not in ("log", "feed") or not target or len(target) > 4096:
                        return "来源配置无效"
                    if kind == "feed" and target.lower().startswith("https://"):
                        data = await _download(target)
                    else:
                        data = await asyncio.to_thread(_read, target, kind == "log")
                    return await asyncio.to_thread(_log if kind == "log" else _feed, alias, data)
            except (TimeoutError, httpx.TimeoutException):
                return "采集超时"
            except FileNotFoundError:
                return "来源文件不存在"
            except PermissionError:
                return "来源访问被拒绝"
            except Exception:
                return "来源不可用或内容格式异常"

    results = await asyncio.gather(*(one(alias, spec) for alias, spec in sources.items()))
    return dict(zip(sources, results))
