"""Read-only, paged IMAP transport. Never expose provider diagnostics to clients."""

from __future__ import annotations

import asyncio
import hashlib
import imaplib
import json
import re
import ssl
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import Message
from email.parser import BytesHeaderParser, BytesParser
from email.policy import default
from html.parser import HTMLParser
from typing import Awaitable, Callable

from app.config import Settings
from app.db.autonomy import transaction
from app.db.projects import rows
from app.db.repository import Repository, utc_now

_SYNC_ERROR = "邮箱同步异常，请检查连接和配置，稍后重试。"
_RETRY_ERROR = "部分来信待重试，已保留处理进度。"
_HEADER_LIMIT = 16 * 1024


@dataclass(frozen=True)
class MailAttachment:
    filename: str
    mime_type: str
    payload: bytes


@dataclass(frozen=True)
class IncomingMail:
    uid: str
    message_id: str
    sender_address: str
    sender_name: str
    subject: str
    body_text: str
    external_thread_id: str
    attachments: tuple[MailAttachment, ...] = ()
    received_at: str | None = None


def _sender(message: Message) -> tuple[str, str]:
    fields = message.get_all("From", [])
    if len(fields) != 1 or fields[0].defects or len(fields[0].addresses) != 1:
        return "", ""
    address = fields[0].addresses[0]
    if (not address.domain or not address.username or any(g.display_name for g in fields[0].groups)
            or not re.fullmatch(r"[^@\s,;<>\x00-\x1f]+@[^@\s,;<>\x00-\x1f]+", address.addr_spec)):
        return "", ""
    return address.display_name.strip(), address.addr_spec.lower()


def _message_id(message: Message) -> str:
    fields = message.get_all("Message-ID", [])
    if len(fields) == 1 and not fields[0].defects:
        value = str(fields[0]).strip()
        if re.fullmatch(r"<[^<>\s@]+@[^<>\s@]+>", value):
            return value
    return ""


class _BodyText(HTMLParser):
    """Extract plain text only, without rendering markup or loading remote resources."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = set()

    def handle_starttag(self, tag, attrs):
        if tag in {"head", "script", "style", "iframe", "object", "svg", "template"}:
            self.hidden.add(tag)
        elif tag in {"p", "div", "li", "br", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        self.hidden.discard(tag)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def parse_message(raw: bytes, uid: str, received_at: str | None = None) -> IncomingMail:
    message = BytesParser(policy=default).parsebytes(raw)
    name, sender = _sender(message)
    mid = _message_id(message) or "sha256:" + hashlib.sha256(raw).hexdigest()
    body = message.get_body(preferencelist=("plain", "html"))
    text = ""
    if body:
        try:
            text = body.get_content().strip()
        except LookupError:
            text = (body.get_payload(decode=True) or b"").decode("utf-8", "replace").strip()
        if body.get_content_type() == "text/html":
            parser = _BodyText()
            parser.feed(text)
            parser.close()
            text = "".join(parser.parts).strip()
    attachments = []
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = (part.get_filename() or "").replace("\\", "/").split("/")[-1]
        if part.get_content_type() != "application/pdf" and not filename.lower().endswith(".pdf"):
            continue
        payload = part.get_payload(decode=True) or b""
        if not payload.startswith(b"%PDF-"):
            continue
        stem = re.sub(r"[\x00-\x1f\x7f]", "", filename)
        stem = stem[:-4] if stem.lower().endswith(".pdf") else stem
        attachments.append(MailAttachment((stem[:150] or "attachment") + ".pdf", "application/pdf", payload))
    return IncomingMail(
        uid=uid, message_id=mid, sender_address=sender, sender_name=name,
        subject=str(message.get("Subject", "")).strip(), body_text=text,
        external_thread_id=str(message.get("In-Reply-To", "")).strip() or mid,
        attachments=tuple(attachments), received_at=received_at,
    )


def _number(connection, field: str) -> int:
    _, data = connection.response(field)
    value = int(data[0])
    if not 1 <= value <= 0xFFFFFFFF:
        raise ValueError(field)
    return value


def _internaldate(metadata: bytes) -> str:
    # IMAP month names are English regardless of the gateway's locale.
    match = re.search(rb'\bINTERNALDATE "([ \d]\d)-([a-z]{3})-(\d{4} \d\d:\d\d:\d\d [+-]\d{4})"', metadata, re.I)
    if not match:
        raise ValueError("INTERNALDATE")
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    month = months.index(match[2].decode().lower()) + 1
    value = f"{int(match[1])}-{month}-{match[3].decode()}"
    stamp = datetime.strptime(value, "%d-%m-%Y %H:%M:%S %z")
    return stamp.astimezone(timezone.utc).isoformat(timespec="seconds")


class ImapInboxClient:
    """One TLS session per poll. Only the worker thread runs blocking calls."""

    def __init__(self, settings: Settings):
        self.cfg = settings
        self.connection = None

    def open(self) -> tuple[int, int]:
        cfg = self.cfg
        if not cfg.imap_host or not cfg.imap_username or not cfg.imap_password:
            raise ValueError("IMAP configuration incomplete")
        self.connection = conn = imaplib.IMAP4_SSL(
            cfg.imap_host, cfg.imap_port, ssl_context=ssl.create_default_context(), timeout=cfg.imap_timeout_sec,
        )
        if conn.login(cfg.imap_username, cfg.imap_password)[0] != "OK":
            raise RuntimeError("LOGIN")
        status, data = conn.select(cfg.imap_mailbox, readonly=True)
        if status != "OK":
            raise RuntimeError("EXAMINE")
        self.count = int(data[0])
        return _number(conn, "UIDVALIDITY"), _number(conn, "UIDNEXT")

    def close(self):
        if self.connection:
            with suppress(Exception):
                self.connection.logout()

    def search(self, low: int, high: int) -> list[int]:
        status, data = self.connection.uid("SEARCH", None, "UID", f"{low}:{high}")
        if status != "OK" or not data or not isinstance(data[0], bytes):
            raise RuntimeError("UID SEARCH")
        found = sorted({int(n) for n in data[0].split()})
        if found and (found[0] < low or found[-1] > high):
            raise RuntimeError("UID range")
        return found

    def _sequence_uid(self, seq: int) -> int:
        status, data = self.connection.fetch(str(seq), "(UID)")
        match = re.search(rb"\bUID (\d+)\b", data[0] or b"") if status == "OK" and data else None
        if not match or self.connection.response("EXPUNGE")[1][0] is not None:
            raise RuntimeError("IMAP sequence changed")
        return int(match[1])

    def initial_cursor(self, uidnext: int) -> int:
        count = min(self.count, self.cfg.imap_initial_lookback)
        if not count:
            return uidnext - 1
        # Sequence numbers count extant messages even when UIDs have wide gaps.
        first = self._sequence_uid(self.count - count + 1)
        if not 1 <= first < uidnext:
            raise RuntimeError("IMAP initial range")
        return first - 1

    def next_existing(self, low: int, uidnext: int) -> int:
        # Sparse mailboxes can start billions of UIDs from 1. Locate the first
        # surviving UID with at most 32 single-number probes, never fetch content.
        left, right, candidate = 1, self.count, uidnext
        while left <= right:
            seq = (left + right) // 2
            uid = self._sequence_uid(seq)
            if uid < low:
                left = seq + 1
            else:
                candidate = min(uid, candidate)
                right = seq - 1
        return candidate

    def _fetch(self, uid: int, section: str, limit: int) -> tuple[bytes, int, bytes] | None:
        date = " INTERNALDATE" if section else ""
        status, data = self.connection.uid(
            "FETCH", str(uid), f"(UID RFC822.SIZE{date} BODY.PEEK[{section}]<0.{limit}>)",
        )
        if status != "OK" or not data:
            raise RuntimeError("UID FETCH")
        literals = [p for p in data if isinstance(p, tuple)]
        if not literals and not self.search(uid, uid):
            return None  # Expunged since enumeration.
        if len(literals) != 1:
            raise RuntimeError("IMAP literal")
        prefix, payload = literals[0]
        # UID and RFC822.SIZE may appear on either side of the literal.
        trailer = data[data.index(literals[0]) + 1:]
        metadata = prefix + b" " + b" ".join(t for t in trailer if isinstance(t, bytes))
        uids = re.findall(rb"\bUID (\d+)\b", metadata, re.I)
        size = re.search(rb"\bRFC822\.SIZE (\d+)\b", metadata, re.I)
        if uids != [str(uid).encode()] or not size or len(payload) > limit:
            raise RuntimeError("IMAP metadata")
        return payload, int(size[1]), metadata

    def header(self, uid: int) -> tuple[str, str, int, bytes] | None:
        result = self._fetch(uid, "HEADER.FIELDS (FROM MESSAGE-ID)", _HEADER_LIMIT)
        if result is None:
            return None
        raw, size, metadata = result
        if not raw.endswith((b"\r\n\r\n", b"\n\n")) or size > self.cfg.imap_max_message_bytes:
            return None
        message = BytesHeaderParser(policy=default).parsebytes(raw)
        return _sender(message)[1], _message_id(message), size, metadata

    def body(self, uid: int, size: int, received_at: str) -> IncomingMail | None:
        result = self._fetch(uid, "", size)
        if result is None:
            return None
        if len(result[0]) != size or result[1] != size:
            raise RuntimeError("IMAP incomplete message")
        return parse_message(result[0], str(uid), received_at)


def _key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _allowed(contacts: list[dict], configured: list[str]) -> set[str]:
    counts = {}
    for contact in contacts:
        for address in {a.strip().lower() for a in contact["addresses"]}:
            counts[address] = counts.get(address, 0) + 1
    return {a for a, count in counts.items() if count == 1} | {a.strip().lower() for a in configured}


class ImapInboxPoller:
    """Advance the scan cursor only together with a durable queue of discovered UIDs."""

    def __init__(self, cfg: Settings, repo: Repository):
        self.cfg = cfg
        self.repo = repo
        self.mailbox = _key(cfg.imap_host, cfg.imap_port, cfg.imap_username, cfg.imap_mailbox)
        self.lock = asyncio.Lock()
        self.last_sync = None
        self.error = None
        self.initialized = False

    def status(self) -> dict:
        return {"enabled": self.cfg.imap_enabled, "last_sync": self.last_sync, "error": self.error}

    async def initialize(self):
        if self.initialized or not self.cfg.imap_enabled:
            return
        async with transaction(self.cfg) as db:
            await db.execute("""CREATE TABLE IF NOT EXISTS imap_mailboxes(
                mailbox TEXT PRIMARY KEY, validity INTEGER, last_uid INTEGER DEFAULT 0, last_sync TEXT)""")
            await db.execute("""CREATE TABLE IF NOT EXISTS imap_work(
                mailbox TEXT, validity INTEGER, uid INTEGER, queued INTEGER NOT NULL,
                draft_id TEXT REFERENCES draft_tasks(draft_id), failed INTEGER DEFAULT 0,
                PRIMARY KEY(mailbox,validity,uid))""")
            await db.execute("INSERT OR IGNORE INTO imap_mailboxes(mailbox) VALUES(?)", (self.mailbox,))
            state, = await rows(db, "SELECT last_sync FROM imap_mailboxes WHERE mailbox=?", self.mailbox)
            self.last_sync = state["last_sync"]
            if await rows(db, "SELECT 1 FROM imap_work WHERE mailbox=? AND failed=1 LIMIT 1", self.mailbox):
                self.error = _RETRY_ERROR
        self.initialized = True

    async def _page(self, client, validity, uidnext):
        state, = await rows(self.repo.conn, "SELECT * FROM imap_mailboxes WHERE mailbox=?", self.mailbox)
        cursor = state["last_uid"]
        if validity != state["validity"]:
            cursor = await asyncio.to_thread(client.initial_cursor, uidnext)
        low, high = cursor + 1, min(uidnext - 1, cursor + 4096)
        found = await asyncio.to_thread(client.search, low, high) if low <= high else []
        if not found and high < uidnext - 1:
            low = await asyncio.to_thread(client.next_existing, high + 1, uidnext)
            high = min(uidnext - 1, low + 4095)
            if low <= high:
                found = await asyncio.to_thread(client.search, low, high)
        page = found[:self.cfg.imap_fetch_limit]
        end = page[-1] if len(found) > len(page) else max(high, cursor)
        async with transaction(self.cfg) as db:
            # Preserve already imported messages that still need local PDF processing.
            changed = await db.execute(
                """UPDATE imap_mailboxes SET validity=?,last_uid=?
                   WHERE mailbox=? AND validity IS ? AND last_uid=?""",
                (validity, end, self.mailbox, state["validity"], state["last_uid"]),
            )
            if not changed.rowcount:
                raise RuntimeError("IMAP cursor changed")
            await db.execute("DELETE FROM imap_work WHERE mailbox=? AND validity<>? AND draft_id IS NULL",
                             (self.mailbox, validity))
            await db.executemany("INSERT OR IGNORE INTO imap_work(mailbox,validity,uid,queued) VALUES(?,?,?,?)",
                                 [(self.mailbox, validity, uid, time.time_ns()) for uid in page])

    async def _receive(self, client, key, allowed, ingest):
        uid = key[2]
        header = await asyncio.to_thread(client.header, uid)
        if not header:
            return None
        sender, mid, size, metadata = header
        if not sender or sender not in allowed:
            return None
        # The external message's primary key doubles as a permanent receipt across UID resets.
        if mid and await self.repo.get_external_message("imap_" + _key(self.mailbox, sender, mid)):
            return None
        message = await asyncio.to_thread(client.body, uid, size, _internaldate(metadata))
        if not message or message.sender_address != sender or (mid and message.message_id != mid):
            return None
        ext_id = "imap_" + _key(self.mailbox, sender, message.message_id)
        return await ingest(message, key, ext_id)

    async def poll_once(self, ingest: Callable[..., Awaitable[str | None]], finish: Callable[[str], Awaitable]):
        if not self.cfg.imap_enabled:
            return 0
        async with self.lock:
            try:
                await self.initialize()
                return await self._poll(ingest, finish)
            except Exception:
                self.error = _SYNC_ERROR
                raise RuntimeError(_SYNC_ERROR) from None

    async def _poll(self, ingest, finish):
        client = ImapInboxClient(self.cfg)
        processed = 0
        try:
            validity, uidnext = await asyncio.to_thread(client.open)
            await self._page(client, validity, uidnext)
            allowed = _allowed(await self.repo.list_contacts(), self.cfg.imap_allowed_senders)
            limit = self.cfg.imap_fetch_limit
            work = await rows(self.repo.conn, """SELECT * FROM imap_work WHERE mailbox=? AND draft_id IS NULL
                              ORDER BY queued,uid LIMIT ?""", self.mailbox, limit)
            # Local recovery has a separate slot even when new mail fills the entire page.
            work += await rows(self.repo.conn, """SELECT * FROM imap_work WHERE mailbox=? AND draft_id IS NOT NULL
                               ORDER BY queued,uid LIMIT ?""", self.mailbox, max(1, limit - len(work)))
            for item in work:
                key = self.mailbox, item["validity"], item["uid"]
                try:
                    draft_id = item["draft_id"] or await self._receive(client, key, allowed, ingest)
                    if draft_id:
                        await finish(draft_id)
                        processed += 1
                except Exception:
                    # Move an unsuccessful item behind its peers, never discard its checkpoint.
                    async with transaction(self.cfg) as db:
                        await db.execute("""UPDATE imap_work SET failed=1,queued=?
                                         WHERE mailbox=? AND validity=? AND uid=?""", (time.time_ns(), *key))
                else:
                    async with transaction(self.cfg) as db:
                        await db.execute("DELETE FROM imap_work WHERE mailbox=? AND validity=? AND uid=?", key)
        finally:
            await asyncio.to_thread(client.close)
        async with transaction(self.cfg) as db:
            failed = await rows(db, "SELECT 1 FROM imap_work WHERE mailbox=? AND failed=1 LIMIT 1", self.mailbox)
            stamp = utc_now()
            if not failed:
                await db.execute("UPDATE imap_mailboxes SET last_sync=? WHERE mailbox=?", (stamp, self.mailbox))
        self.error = _RETRY_ERROR if failed else None
        if not failed:
            self.last_sync = stamp
        return processed
