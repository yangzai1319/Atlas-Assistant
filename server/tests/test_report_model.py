"""Exercise codex-mode readers with a local fake and synthetic page spans only."""
import json
import sqlite3
from datetime import date

import pytest

from app.harness.codex_client import TurnResult
from app.report_reader import read_report

API = "/api/v1"
QUOTE = r"复测得到 $I_D=2.3\,\mathrm{mA}$ at 5 K."
PLAN = "Will submit the plot by Friday."
PAGES = ["Weekly report\nDate: 2026-12-21\n" + QUOTE, PLAN + "\n已完成复核。"]
PROGRESS = dict(page=1, kind="progress", quote=QUOTE, summary=r"在 5 K 下测得 $I_D=2.3\,\mathrm{mA}$")
PROMISE = dict(page=2, kind="commitment", quote=PLAN, summary="周五交图", due_date="2026-12-25")


class FakeHarness:
    mode = "codex"

    def __init__(self, reply, db_path=None):
        self.reply = reply
        self.db_path = db_path
        self.threads = []
        self.prompts = []
        self.denied = False

    async def ensure_thread(self, **kwargs):
        assert kwargs["sandbox_mode"] == "read-only" and kwargs["existing_thread_id"] is None
        self.threads.append(kwargs["system_instructions"])
        return f"fake-{len(self.threads)}"

    async def run_turn(self, *, thread_id, prompt, attachments, on_delta, on_approval_request):
        assert not attachments
        if self.db_path:
            with sqlite3.connect(self.db_path, timeout=0) as db:
                db.execute("BEGIN IMMEDIATE")
        self.prompts.append(json.loads(prompt))
        await on_delta({"delta": "private"})
        if isinstance(self.reply, Exception):
            raise self.reply
        events = []
        if self.reply == "approval":
            self.denied = await on_approval_request({"kind": "requestApproval"}) is False
        if self.reply == "tool":
            events = [{"type": "mcpToolCall"}]
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        if self.reply in ("approval", "tool"):
            text = json.dumps({"entries": [PROGRESS]})
        return TurnResult(thread_id, "turn", text, tool_events=events)


@pytest.fixture
def api(client, auth_headers):
    client.headers.update(auth_headers)
    return client


def import_report(api, tmp_path, name):
    async def create():
        repo = api.app.state.repo
        content, spans = "not part of the page", []
        for page in PAGES:
            content += "\n## synthetic heading\n"
            spans.append([len(content), len(content) + len(page)])
            content += page
        path = tmp_path / f"{name}.md"
        path.write_text(content, encoding="utf-8")
        asset = await repo.create_media_asset(
            sha256=name, filename=f"{name}.pdf", mime_type="application/pdf",
            media_kind="document", size_bytes=1, storage_path=str(path), metadata={"page_spans": spans},
        )
        await repo.update_media_parse(asset["asset_id"], parse_status="ready", l2_markdown_path=str(path))
        return asset["asset_id"]

    url = API + "/reports/import/" + api.portal.call(create)
    rid = api.post(url).json()["id"]
    assert api.post(url).json()["id"] == rid
    return api.get(API + "/reports/" + rid).json()


def test_model_page_evidence_validation_isolation_and_unlock(api, settings, tmp_path):
    invalid = [
        dict(PROGRESS, quote="not part of the page"), dict(PROGRESS, quote="synthetic heading"),
        dict(PROGRESS, quote=QUOTE.replace("mA", "MA")), dict(PROGRESS, quote="伪造的引文"),
        dict(PROGRESS, page=2), dict(PROGRESS, page=True), dict(PROGRESS, page=0), dict(PROGRESS, page=3),
        dict(PROGRESS, summary=" "), dict(PROGRESS, summary="x" * 501), dict(PROGRESS, kind="send"),
        dict(PROGRESS, due_date="2026-12-25"), dict(PROMISE, due_date="2026-02-30"),
        dict(PROMISE, due_date="2026-12-26"), dict(PROMISE, due_date=123), dict(PROMISE, send=True),
    ]
    fake = FakeHarness({"entries": [*invalid, PROGRESS, PROMISE]}, settings.db_path)
    settings.harness_mode = "codex"
    api.app.state.harness = fake
    for name in ["one", "two"]:
        result = import_report(api, tmp_path, name)
        assert result["anchor"] == "2026-12-21" and "核验" in result["warning"]
        first, second = result["entries"]
        assert first["quote"] == QUOTE and first["summary"] == PROGRESS["summary"]
        assert second["due_date"] == "2026-12-25" and second["page"] == 2
        assert first["decision"] == second["decision"] == "pending"
        assert "report:" + result["id"] in fake.threads[-1]
        assert fake.prompts[-1]["pages"] == [{"page": 1, "text": PAGES[0]}, {"page": 2, "text": PAGES[1]}]
    assert len(set(fake.threads)) == len(fake.threads) == 2
    assert not api.app.state.sandbox_adapter.sent_ledger


@pytest.mark.parametrize("reply", [
    RuntimeError("private"), "garbage", {"entries": [dict(PROGRESS, quote="伪造内容")]},
    "approval", "tool", None,
])
async def test_rule_fallback_and_mock(settings, reply):
    fake = FakeHarness(reply)
    args = (settings, fake, "one", PAGES, date(2026, 12, 21))
    baseline, _, anchor = await read_report(*args)
    assert baseline and not fake.threads
    settings.harness_mode = "codex"
    entries, warning, base = await read_report(settings, fake if reply is not None else None, *args[2:])
    assert entries == baseline and base == anchor and "回退" in warning and "private" not in warning
    if reply == "approval":
        assert fake.denied


def test_context_revision_never_sends_or_fakes_success(api, settings):
    draft = api.post(API + "/inbox/ingest", json={
        "sender_address": "test@example.invalid", "subject": "测量", "body_text": "请核对曲线。",
    }).json()["draft"]
    url = API + "/drafts/" + draft["draft_id"]
    settings.harness_mode = "codex"
    fake = FakeHarness({"body_text": "请补充曲线的测量条件。"}, settings.db_path)
    api.app.state.drafts.harness = fake
    response = api.post(url + "/revise", json={
        "user_feedback": "请他补充测量条件", "expected_version": 1, "edited_body": "请补充曲线。",
    })
    updated = response.json()["draft"]
    assert updated["current_version"] == 3 and updated["state"] == "PENDING_REVIEW"
    assert updated["body_text"] == fake.reply["body_text"] and updated["recipients"] == draft["recipients"]
    assert draft["lane_id"] in fake.threads[0] and "chat:general" not in fake.threads[0]
    assert fake.prompts[0]["incoming"]["body_text"] == "请核对曲线。"
    assert fake.prompts[0]["current_body"] == "请补充曲线。"
    for reply in [RuntimeError("private"), {"body_text": "改稿", "send": True}, "approval", "tool", None]:
        fake.reply = reply
        response = api.post(url + "/revise", json={"user_feedback": "换个语气", "expected_version": 3})
        assert response.status_code == 409 and "REVISION_UNAVAILABLE" in response.json()["detail"]
        assert "private" not in response.text
        assert api.get(url).json()["draft"] == updated
    assert fake.denied and fake.prompts[-1]["previous_feedback"][-1] == "请他补充测量条件"
    assert not api.app.state.sandbox_adapter.sent_ledger


def test_author_lock_default_project_and_evidence_reference(api, settings, tmp_path):
    def contact(name):
        return api.post(API + "/contacts", json={"display_name": name, "addresses": []}).json()["contact"]["contact_id"]

    def project(name):
        return api.post(API + "/projects", json={"name": name, "goal": "核对结果"}).json()["project"]["project_id"]

    first, other = contact("甲同学"), contact("乙同学")
    one, two = project("测量"), project("绘图")
    settings.harness_mode = "codex"
    api.app.state.harness = FakeHarness({"entries": [PROGRESS, PROMISE]})
    report = import_report(api, tmp_path, "owners")
    url = API + "/reports/" + report["id"]
    a, b = [{"id": e["id"], "action": "confirm"} for e in report["entries"]]
    body = dict(version=1, contact_id=first, project_id=one, choices=[a, dict(b, contact_id=other)])
    assert api.post(url + "/review", json=body).status_code == 422
    result = api.post(url + "/review", json=dict(body, choices=[a])).json()
    saved, pending = result["entries"]
    assert saved["assigned_project_id"] == one and pending["assigned_project_id"] is None
    body.update(version=2, project_id=two, choices=[b])
    assert api.post(url + "/review", json=dict(body, contact_id=other)).status_code == 409
    assert api.post(url + "/review", json=dict(body, contact_id=None, choices=[dict(b, contact_id=other)])).status_code == 409
    result = api.post(url + "/review", json=body).json()
    assert result["project_id"] == two and [e["project_id"] for e in result["entries"]] == [one, two]
    with sqlite3.connect(settings.db_path) as db:
        db.execute("""INSERT INTO project_decisions(id,project_id,title,status,outcome,rationale,evidence_id,
                      created_at,updated_at) VALUES ('ref',?,'引用','pending','','',?,'now','now')""",
                   (one, saved["evidence_id"]))
    undo = url + "/entries/" + a["id"] + "/retract"
    response = api.post(undo, json={"version": 3})
    assert response.status_code == 409 and "引用" in response.json()["detail"]
    assert api.get(url).json()["entries"][0]["decision"] == "confirmed"


async def test_only_first_report_reaches_model(settings):
    settings.harness_mode = "codex"
    fake = FakeHarness({"entries": [PROGRESS, PROMISE]})
    rows, warning, _ = await read_report(settings, fake, "split", [PAGES[0], "周报\n" + PLAN], date(2026, 12, 21))
    assert len(rows) == 1 and rows[0][1] == QUOTE and "多份" in warning
    assert fake.prompts[0]["pages"] == [{"page": 1, "text": PAGES[0]}]


def test_student_and_report_review_share_daily_desk_budget(api, settings):
    api.put(API + "/autonomy/schedule", json={"quiet_start": "00:00", "quiet_end": "00:00"})
    with sqlite3.connect(settings.db_path) as db:
        for index, kind in enumerate(["review", "student_quiet", "student_followup", "review", "source"]):
            payload = {"report_id": "report_one"} if index == 3 else {}
            db.execute("""INSERT INTO autonomy_notices(id,identity,kind,priority,title,reason,suggestion,
                          payload,created_at,released_at) VALUES (?,?,?,2,'测试','','',?,?,'ready')""",
                       (str(index), str(index), kind, json.dumps(payload), str(index)))
    for _ in range(2):
        assert api.post(API + "/reports/desk").json()["notices"] == ["1", "2", "3"]
