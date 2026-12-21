"""Offline TLS/IMAP transcripts and real authenticated review paths in temporary SQLite."""

import sqlite3
import ssl
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from email.policy import SMTP
from unittest.mock import AsyncMock

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.channels.imap import parse_message
from app.main import create_app

API = "/api/v1"
SENDER = "student@example.invalid"


def mail(mid="01", sender=SENDER, pdf=None):
    m = EmailMessage()
    m["From"] = sender
    if mid:
        m["Message-ID"] = f"<{mid}@example.invalid>"
    m["Subject"] = "周报"
    m.set_content("本周完成了两组复测。")
    if pdf:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename="../周报.pdf")
        m.add_attachment(b"ignored", maintype="application", subtype="octet-stream", filename="other.bin")
    return m.as_bytes(policy=SMTP)


def test_parse_mime_message_keeps_text_and_pdf_attachment():
    parsed = parse_message(mail("message-01", f"小明 <{SENDER}>", b"%PDF-test"), "17")
    assert parsed.message_id == "<message-01@example.invalid>"
    assert "两组复测" in parsed.body_text and parsed.sender_name == "小明"
    assert parsed.sender_address == SENDER
    pdf, = parsed.attachments
    assert (pdf.filename, pdf.payload) == ("周报.pdf", b"%PDF-test")


def test_html_only_keeps_readable_text_and_strips_active_content():
    message = EmailMessage()
    message["From"] = SENDER
    message.set_content(
        '<style>hidden</style><p>收到</p><script>alert()</script><p>谢谢</p>'
        '<img src="https://example.invalid/a"><a href="https://example.invalid/b">查看说明</a>'
        '<iframe src="https://example.invalid/c">hidden</iframe>', subtype="html",
    )
    assert parse_message(message.as_bytes(), "3").body_text == "收到\n谢谢查看说明"


class Mailbox:
    def __init__(self):
        self.validity = 7
        self.messages = {}
        self.headers = []
        self.bodies = []
        self.ranges = []
        self.broken = set()
        self.header_overrides = {}
        self.date = " 3-Jan-2024 00:15:06 +0800"
        self.login_error = False
        self.logouts = 0

    def connect(self, host, port, *, ssl_context, timeout):
        assert host == "mail.example.invalid" and port == 993 and timeout > 0
        assert ssl_context.check_hostname and ssl_context.verify_mode == ssl.CERT_REQUIRED
        return self

    def login(self, *args):
        if self.login_error:
            raise OSError("private-mail-server-diagnostic")
        return "OK", []

    def select(self, name, readonly):
        assert name == "INBOX" and readonly is True
        return "OK", [str(len(self.messages)).encode()]

    def response(self, field):
        if field == "EXPUNGE":
            return field, [None]
        value = {"UIDVALIDITY": self.validity, "UIDNEXT": max(self.messages, default=0) + 1}[field]
        return field, [str(value).encode()]

    def fetch(self, seq, query):
        assert query == "(UID)"
        uid = sorted(self.messages)[int(seq) - 1]
        return "OK", [f"{seq} (UID {uid})".encode()]

    def uid(self, action, *args):
        if action == "SEARCH":
            assert args[:2] == (None, "UID")
            low, high = map(int, args[2].split(":"))
            assert 1 <= low <= high < low + 4096
            self.ranges.append((low, high))
            return "OK", [b" ".join(str(k).encode() for k in self.messages if low <= k <= high)]
        assert action == "FETCH"
        uid, query = int(args[0]), args[1]
        if uid not in self.messages:
            return "OK", [None]
        raw = self.messages[uid]
        if "BODY.PEEK[HEADER.FIELDS (FROM MESSAGE-ID)]" in query:
            assert "INTERNALDATE" in query
            self.headers.append(uid)
            payload = self.header_overrides.get(uid, raw).partition(b"\r\n\r\n")[0] + b"\r\n\r\n"
        else:
            assert f"BODY.PEEK[]<0.{len(raw)}>" in query and uid in self.headers
            self.bodies.append(uid)
            if uid in self.broken:
                return "NO", [b"private-fetch-error"]
            payload = raw
        date = f' INTERNALDATE "{self.date}"' if self.date and "INTERNALDATE" in query else ""
        return "OK", [(f"1 (RFC822.SIZE {len(raw)}{date} BODY[]".encode(), payload), f" UID {uid})".encode()]

    def logout(self):
        self.logouts += 1


@pytest.fixture
def box(settings, monkeypatch):
    box = Mailbox()
    monkeypatch.setattr("app.channels.imap.imaplib.IMAP4_SSL", box.connect)
    # Drive each poll explicitly, including after a gateway restart.
    monkeypatch.setattr("app.main._imap_loop", AsyncMock(return_value=None))
    settings.imap_host = "mail.example.invalid"
    settings.imap_username = SENDER
    settings.imap_password = "offline-placeholder"
    return box


def poll(client, auth_headers):
    response = client.post(API + "/inbox/poll", headers=auth_headers)
    assert response.status_code == 200, response.text
    return response.json()


def status(client, auth_headers):
    return client.get(API + "/inbox/status", headers=auth_headers).json()


def drafts(client, auth_headers):
    return client.get(API + "/drafts", headers=auth_headers).json()["drafts"]


def test_disabled_auth_and_redacted_errors(box, client, settings, auth_headers, caplog):
    assert client.get(API + "/inbox/status").status_code == 401
    assert client.post(API + "/inbox/poll").status_code == 401
    assert status(client, auth_headers) == {"enabled": False, "last_sync": None, "error": None}
    assert poll(client, auth_headers)["enabled"] is False and box.logouts == 0
    settings.imap_enabled = True
    box.login_error = True
    response = client.post(API + "/inbox/poll", headers=auth_headers)
    assert response.status_code == 503
    view = status(client, auth_headers)
    assert view["error"] and view["last_sync"] is None
    for value in ("private-mail", "mail.example.invalid", SENDER, "offline-placeholder"):
        assert value not in str(view) + response.text + caplog.text
    box.login_error = False
    assert poll(client, auth_headers)["processed"] == 0
    assert status(client, auth_headers)["last_sync"] and status(client, auth_headers)["error"] is None


def test_initial_and_reset_default_to_new_mail_only(box, client, settings, auth_headers):
    settings.imap_enabled = True
    settings.imap_allowed_senders = [SENDER]
    assert settings.imap_initial_lookback == 0
    for epoch in (11, 12):
        box.validity = epoch
        box.messages = {1: mail("old"), 21: mail("history")}
        assert poll(client, auth_headers)["processed"] == 0
        assert 1 not in box.headers and 21 not in box.headers
        box.messages[22] = mail(str(epoch))
        assert poll(client, auth_headers)["processed"] == 1
    assert box.ranges == [(22, 22), (22, 22)]
    assert box.bodies == [22, 22]


def test_limited_history_uses_internaldate_not_date_header_or_poll_time(box, client, settings, auth_headers):
    settings.imap_enabled = True
    settings.imap_allowed_senders = [SENDER]
    settings.imap_initial_lookback = 2
    settings.imap_fetch_limit = 1
    box.messages = {4: mail("old"), 9000: b"Date: Wed, 1 Jan 2025 00:00:00 +0000\r\n" + mail("1"),
                    9010: mail("2")}
    assert poll(client, auth_headers)["processed"] == 1
    draft, = drafts(client, auth_headers)
    assert draft["external_message"]["received_at"] == "2024-01-02T16:15:06+00:00"
    box.date = None
    assert poll(client, auth_headers)["error"] and box.bodies == [9000]
    box.date = "31-Dec-2023 22:30:05 -0530"
    assert poll(client, auth_headers)["processed"] == 1
    received = {d["external_message"]["received_at"] for d in drafts(client, auth_headers)}
    assert received == {"2024-01-02T16:15:06+00:00", "2024-01-01T04:00:05+00:00"}
    assert box.headers == [9000, 9010, 9010]


def test_header_filter_unique_exact_addresses_only(box, client, settings, auth_headers):
    settings.imap_enabled = True
    settings.imap_initial_lookback = 8
    settings.imap_allowed_senders = [" Other@Example.Invalid "]
    duplicate = "dup@example.invalid"
    for name, addresses in [("小明", [SENDER.upper(), SENDER, duplicate]), ("小李", [duplicate])]:
        assert client.post(API + "/contacts", headers=auth_headers, json={
            "display_name": name, "addresses": addresses,
        }).status_code == 201
    box.messages = {
        1: mail("1", duplicate), 2: mail("2", f'"{SENDER}" <unknown@example.invalid>'),
        3: mail("3", f"{SENDER}, unknown@example.invalid"), 4: mail("4", SENDER),
        5: mail("5", "other@example.invalid"), 6: mail("6", SENDER) + b"x" * 1024,
        7: b"From: unknown@example.invalid\r\n" + mail("7"), 8: mail("8", "evil" + SENDER),
    }
    settings.imap_max_message_bytes = 900
    assert poll(client, auth_headers)["processed"] == 2
    assert box.headers == list(range(1, 9)) and box.bodies == [4, 5]
    messages = {d["external_message"]["sender_address"]: d["external_message"] for d in drafts(client, auth_headers)}
    assert messages[SENDER]["contact_id"] and messages["other@example.invalid"]["contact_id"] is None


def test_sparse_uids_and_sender_recheck(box, settings, client, auth_headers):
    settings.imap_enabled = True
    settings.imap_allowed_senders = [SENDER]
    assert poll(client, auth_headers)["processed"] == 0
    distant = 2_000_000_000
    box.messages = {distant: mail("bad", "unknown@example.invalid"), distant + 1: mail("good")}
    box.header_overrides[distant] = mail("bad")
    assert poll(client, auth_headers)["processed"] == 1
    assert box.ranges == [(1, 4096), (distant, distant + 1)]
    saved, = drafts(client, auth_headers)
    assert saved["external_message"]["sender_address"] == SENDER
    box.messages[distant + 100_000] = mail("next")
    assert poll(client, auth_headers)["processed"] == 1
    assert len(drafts(client, auth_headers)) == 2


def test_db_interruption_rolls_back_review_and_recovers(box, settings, client, auth_headers):
    settings.imap_enabled = True
    settings.imap_initial_lookback = 1
    settings.imap_allowed_senders = [SENDER]
    with pymupdf.open() as doc:
        doc.new_page().insert_text((35, 60), "Offline review")
        box.messages = {9: mail(pdf=doc.tobytes())}
    with sqlite3.connect(settings.db_path) as db:
        db.execute("""CREATE TRIGGER interrupt_review BEFORE INSERT ON draft_revisions
                      BEGIN SELECT RAISE(ABORT,'test interruption'); END""")
    assert poll(client, auth_headers)["error"]
    with sqlite3.connect(settings.db_path) as db:
        for table in ("external_messages", "draft_tasks", "draft_revisions", "media_assets"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM lanes WHERE lane_type='draft'").fetchone() == (0,)
        assert db.execute("SELECT uid,failed,draft_id FROM imap_work").fetchall() == [(9, 1, None)]
        db.execute("DROP TRIGGER interrupt_review")
    assert poll(client, auth_headers)["processed"] == 1
    assert len(drafts(client, auth_headers)) == 1


def test_pages_restart_uid_reset_and_independent_retry(box, settings, auth_headers):
    settings.imap_enabled = True
    settings.imap_initial_lookback = 4
    settings.imap_allowed_senders = [SENDER]
    settings.imap_fetch_limit = 2
    box.messages = {1: mail("a"), 3: mail("b"), 5: mail("c"), 8: mail("d")}
    box.broken.add(1)
    with TestClient(create_app(settings)) as client:
        response = poll(client, auth_headers)
        assert response["processed"] == 1 and response["error"] and "private" not in str(response)
        assert box.bodies == [1, 3]
    box.broken.clear()
    with TestClient(create_app(settings)) as client:
        assert poll(client, auth_headers)["processed"] == 2
        assert poll(client, auth_headers)["processed"] == 1
        assert box.ranges == [(1, 8), (4, 8)]
        assert box.bodies == [1, 3, 1, 5, 8]
        stamp = status(client, auth_headers)["last_sync"]
        assert stamp
    with TestClient(create_app(settings)) as client:
        assert status(client, auth_headers)["last_sync"] == stamp
        assert poll(client, auth_headers)["processed"] == 0 and len(box.headers) == 5
        box.validity += 1
        box.messages = {1: mail("e"), 2: mail("a")}
        assert poll(client, auth_headers)["processed"] == 1
        assert box.bodies == [1, 3, 1, 5, 8, 1]
        assert len(drafts(client, auth_headers)) == 5


def test_pdf_review_recovers_after_local_failure(box, settings, auth_headers, monkeypatch):
    settings.imap_enabled = True
    settings.imap_initial_lookback = 1
    settings.imap_allowed_senders = [SENDER]
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((35, 60), "本周进展", fontname="china-s")
        page.insert_text((35, 95), "已完成两组样品的低温复测。", fontname="china-s")
        box.messages = {2: mail(None, pdf=doc.tobytes())}
    with TestClient(create_app(settings)) as client:
        monkeypatch.setattr(client.app.state.media_parser, "parse_asset", AsyncMock(side_effect=OSError()))
        assert poll(client, auth_headers)["error"]
        original, = drafts(client, auth_headers)
    box.messages.clear()
    box.validity += 1
    with TestClient(create_app(settings)) as client:
        assert poll(client, auth_headers)["processed"] == 1
        draft, = drafts(client, auth_headers)
        assert draft["draft_id"] == original["draft_id"] and box.bodies == [2]
        assert status(client, auth_headers)["error"] is None
        with sqlite3.connect(settings.db_path) as db:
            asset, = db.execute("SELECT asset_id,parse_status FROM media_assets").fetchall()
            assert asset == (draft["external_message"]["media_ids"][0], "ready")
            assert db.execute("SELECT asset_id,ext_msg_id,state FROM weekly_reports").fetchall() == [
                (asset[0], draft["ext_msg_id"], "pending")]
            assert db.execute("SELECT count(*) FROM imap_work").fetchone() == (0,)


def test_bad_pdf_gets_one_retry_without_consuming_new_mail_slot(box, settings, client, auth_headers):
    settings.imap_enabled = True
    settings.imap_allowed_senders = [SENDER]
    settings.imap_initial_lookback = 1
    settings.imap_fetch_limit = 1
    box.messages = {1: mail("bad", pdf=b"%PDF-broken")}
    assert poll(client, auth_headers)["error"]
    box.messages[2] = mail("new")
    assert poll(client, auth_headers)["error"] is None
    assert box.bodies == [1, 2] and len(drafts(client, auth_headers)) == 2
    with sqlite3.connect(settings.db_path) as db:
        assert db.execute("SELECT parse_status FROM media_assets").fetchall() == [("failed",)]
        assert db.execute("SELECT count(*) FROM audit_log WHERE action='imap.pdf_failed'").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM imap_work").fetchone() == (0,)


def test_only_current_imap_reply_can_be_handled_and_never_sent(box, settings, client, auth_headers):
    settings.imap_enabled = True
    settings.imap_initial_lookback = 1
    settings.imap_allowed_senders = [SENDER]
    box.messages = {2: mail()}
    with ThreadPoolExecutor(2) as pool:
        counts = list(pool.map(lambda _: poll(client, auth_headers)["processed"], range(2)))
    assert sorted(counts) == [0, 1] and box.bodies == [2]
    draft, = drafts(client, auth_headers)
    url = API + "/drafts/" + draft["draft_id"]
    version = {"expected_version": 1}
    assert client.post(url + "/handled", json=version).status_code == 401
    for body in ({}, {"expected_version": True}, {"expected_version": "1"}):
        assert client.post(url + "/handled", headers=auth_headers, json=body).status_code == 422
    send = {**version, "idempotency_key": "blocked"}
    assert client.post(url + "/approve-send", headers=auth_headers, json=send).status_code == 409
    assert client.post(url + "/dismiss", headers=auth_headers).status_code == 409
    assert client.get(url, headers=auth_headers).json()["draft"] == draft
    assert not client.app.state.sandbox_adapter.sent_ledger
    with pytest.raises(KeyError):
        client.app.state.channels.get("imap")
    assert client.post(url + "/revise", headers=auth_headers, json={
        **version, "edited_body": "复制这版。",
    }).status_code == 200
    assert client.post(url + "/handled", headers=auth_headers, json=version).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: client.post(url + "/handled", headers=auth_headers,
                                                       json={"expected_version": 2}), range(2)))
    assert sorted(r.status_code for r in results) == [200, 409]
    done = next(r for r in results if r.is_success).json()["draft"]
    assert done["state"] == "DISMISSED" and done["current_version"] == 2
    assert not done["sent_at"] and not done["send_receipt"] and not done["idempotency_key"]
    with sqlite3.connect(settings.db_path) as db:
        assert db.execute("SELECT action FROM audit_log WHERE target_id=? AND action='draft.handled'",
                          (draft["draft_id"],)).fetchall() == [("draft.handled",)]
        assert db.execute("SELECT status FROM lanes WHERE lane_id=?", (draft["lane_id"],)).fetchone() == ("archived",)
    assert not client.app.state.sandbox_adapter.sent_ledger


def test_manual_ingest_cannot_spoof_imap_and_sandbox_still_works(client, auth_headers):
    data = {"sender_address": SENDER, "body_text": "请确认。"}
    for channel in ["imap", "unknown"]:
        assert client.post(API + "/inbox/ingest", headers=auth_headers,
                           json={**data, "channel": channel}).status_code == 422
    draft = client.post(API + "/inbox/ingest", headers=auth_headers, json=data).json()["draft"]
    url = API + "/drafts/" + draft["draft_id"]
    assert client.post(url + "/handled", headers=auth_headers, json={"expected_version": 1}).status_code == 409
    assert client.post(url + "/approve-send", headers=auth_headers, json={"idempotency_key": " "}).status_code == 409
    for _ in range(2):
        sent = client.post(url + "/approve-send", headers=auth_headers,
                           json={"expected_version": 1, "idempotency_key": "once"}).json()["draft"]
        assert sent["state"] == "SENT"
    assert len(client.app.state.sandbox_adapter.sent_ledger) == 1
