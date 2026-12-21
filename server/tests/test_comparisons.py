"""No gateway, accounts or model connections. Synthetic files and a temporary SQLite database."""
import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.comparisons import process_comparisons
from app.harness.codex_client import TurnResult

OLD = "2025-01-01T00:00:00+00:00"
NEW = "2025-01-02T00:00:00+00:00"
ROW = "A,4.5,300"
BASE = "按 77 K 比较"
ITEM = dict(difference="测量温度不同", condition="核对温度和单位", quote=ROW, page=None, line=3,
            baseline_kind="decisions", baseline_id="d", baseline_quote=BASE)


class Fake:
    mode = "codex"

    def __init__(self, db):
        self.db = db
        self.threads = []
        self.prompts = []
        self.reply = {"items": [ITEM]}
        self.event = None
        self.during_turn = None

    async def ensure_thread(self, **kwargs):
        self.threads.append(kwargs)
        return f"test-{len(self.threads)}"

    async def run_turn(self, *, thread_id, prompt, attachments, on_delta, on_approval_request):
        assert not attachments
        self.db.execute("BEGIN EXCLUSIVE")
        self.db.commit()
        self.prompts.append(json.loads(prompt))
        if self.during_turn:
            await self.during_turn()
        if self.event == "approval":
            self.denied = not await on_approval_request({})
        if isinstance(self.reply, Exception):
            raise self.reply
        events = [{"type": "mcpToolCall"}] if self.event == "tool" else []
        return TurnResult(thread_id, "turn", json.dumps(self.reply), tool_events=events)


@pytest.fixture
def case(tmp_path):
    cfg = SimpleNamespace(db_path=tmp_path / "db.sqlite", harness_mode="codex",
                          codex_workdir=tmp_path, media_dir=tmp_path / "media")
    for sub in ("blobs", "parsed"):
        (cfg.media_dir / sub).mkdir(parents=True)
    path = cfg.media_dir / "blobs" / "sample.csv"
    path.write_bytes(("\ufeffid,I,T\r\n\r\n" + ROW + "\r\n").encode())
    db = sqlite3.connect(cfg.db_path, isolation_level=None, timeout=0)
    db.row_factory = sqlite3.Row
    db.executescript((Path(__file__).parents[1] / "app/db/schema.sql").read_text(encoding="utf-8"))
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("""INSERT INTO autonomy_state(key,value) VALUES('schedule','{"auto_compare":true}')""")
    for pid in ("p", "other"):
        db.execute("""INSERT INTO projects(project_id,name,goal,owner,status,created_at,updated_at)
                      VALUES(?,?,'goal','owner','active',?,?)""", (pid, pid, OLD, OLD))
    for did, pid, state, outcome in (("d", "p", "decided", BASE), ("other-d", "other", "decided", "别的课题"),
                                     ("open", "p", "pending", "尚未决定")):
        db.execute("""INSERT INTO project_decisions(id,project_id,title,status,outcome,rationale,created_at,updated_at)
                      VALUES(?,?,'温度设置',?,?,'现有设备范围',?,?)""", (did, pid, state, outcome, OLD, OLD))
    db.execute("""INSERT INTO media_assets(asset_id,sha256,filename,mime_type,media_kind,size_bytes,storage_path,
                  parse_status,created_at,updated_at) VALUES('a','test','sample.csv','text/csv','data',?,?,
                  'ready',?,?)""", (path.stat().st_size, str(path), OLD, OLD))
    for eid, kind, ref, summary, confidence, stamp in (
        ("e", "media", "a", "新材料摘要", "supported", NEW),
        ("old", "media", "a", "同一份材料", "supported", OLD),
        ("b", "manual", "manual", "温度为 77 K", "supported", OLD),
        ("u", "manual", "manual", "未经核对", "unverified", OLD),
    ):
        db.execute("""INSERT INTO project_evidence(id,project_id,source_type,source_ref,source_label,source_excerpt,
                      summary,confidence,created_at,updated_at) VALUES(?,'p',?,?,'label','',?,?,?,?)""",
                   (eid, kind, ref, summary, confidence, stamp, stamp))
    db.execute("INSERT INTO comparison_jobs(evidence_id,created_at,updated_at) VALUES('e',?,?)", (NEW, NEW))
    db.execute("""INSERT INTO autonomy_notices(id,project_id,kind,identity,priority,title,reason,suggestion,
                  payload,created_at) VALUES('keep','p','review','keep',1,'keep','','','{}',?)""", (OLD,))
    try:
        yield cfg, db, Fake(db), path
    finally:
        db.close()


def job(db):
    return db.execute("SELECT * FROM comparison_jobs WHERE evidence_id='e'").fetchone()


def notices(db):
    return db.execute("SELECT * FROM autonomy_notices WHERE kind='comparison'").fetchall()


async def test_csv_turn_isolated_exact_payload_and_idempotent(case):
    cfg, db, fake, path = case
    before = list(db.execute("SELECT * FROM project_decisions"))
    await process_comparisons(cfg, fake)
    assert job(db)["status"] == "done"
    thread, = fake.threads
    assert thread["existing_thread_id"] is None and thread["sandbox_mode"] == "read-only"
    assert thread["system_instructions"].startswith("Lane: comparison:p:e\n")
    prompt, = fake.prompts
    assert prompt["material"] == [{"line": 1, "text": "id,I,T"}, {"line": 3, "text": ROW}]
    assert [(r["kind"], r["id"]) for r in prompt["baselines"]] == [("decisions", "d"), ("evidence", "b")]
    assert str(path) not in str(prompt)
    notice, = notices(db)
    assert notice["project_id"] == "p" and notice["priority"] == 2 and notice["released_at"] is None
    assert json.loads(notice["payload"]) == dict(evidence_id="e", asset_id="a", filename="sample.csv", items=[ITEM])
    assert list(db.execute("SELECT * FROM project_decisions")) == before
    assert db.execute("SELECT closed_at FROM autonomy_notices WHERE id='keep'").fetchone()[0] is None
    assert db.execute("SELECT count(*) FROM comparison_jobs").fetchone()[0] == 1
    db.execute("UPDATE autonomy_notices SET choice='ignore' WHERE kind='comparison'")
    db.execute("UPDATE comparison_jobs SET status='pending'")
    await process_comparisons(cfg, fake)
    assert len(fake.threads) == len(notices(db)) == 1
    assert notices(db)[0]["choice"] == "ignore"


def make_pdf(cfg, db, spans=None):
    path = cfg.media_dir / "parsed" / "a.md"
    text = "heading\nfirst page\n## 第 2 页\nMeasured at 300 K."
    path.write_text(text, encoding="utf-8")
    meta = {"page_spans": spans if spans is not None else [[8, 18], [text.index("Measured"), len(text)]]}
    db.execute("""UPDATE media_assets SET filename='paper.pdf',media_kind='document',l2_markdown_path=?,
                  metadata_json=?""", (str(path), json.dumps(meta)))
    return dict(ITEM, page=2, line=None, quote="Measured at 300 K.", baseline_kind="evidence",
                baseline_id="b", baseline_quote="温度为 77 K")


async def test_pdf_spans_supported_evidence_and_expiration(case):
    cfg, db, fake, _ = case
    item = make_pdf(cfg, db)
    db.execute("DELETE FROM project_decisions")
    fake.reply = {"items": [item]}
    await process_comparisons(cfg, fake)
    assert fake.prompts[0]["material"] == [{"page": 1, "text": "first page"}, {"page": 2, "text": item["quote"]}]
    assert json.loads(notices(db)[0]["payload"])["items"] == [item]
    db.execute("UPDATE project_evidence SET confidence='disputed' WHERE id='b'")
    await process_comparisons(cfg, fake)
    assert notices(db)[0]["closed_at"] and len(fake.threads) == 1
    assert db.execute("SELECT closed_at FROM autonomy_notices WHERE id='keep'").fetchone()[0] is None


@pytest.mark.parametrize("change", [
    dict(page=1), dict(page=True), dict(page="2"), dict(line=1), dict(quote="heading"),
    dict(quote="measured at 300 K."), dict(quote="   "), dict(baseline_kind="decisions"),
    dict(baseline_id="e"), dict(baseline_id="other-d", baseline_kind="decisions", baseline_quote="别的课题"),
    dict(baseline_quote=BASE), dict(baseline_quote="温度为77 K"), dict(condition=" "), dict(action="update"),
])
async def test_reject_whole_sheet_on_wrong_provenance_or_shape(case, change):
    cfg, db, fake, _ = case
    item = make_pdf(cfg, db)
    fake.reply = {"items": [item, dict(item, **change)]}
    await process_comparisons(cfg, fake)
    assert not notices(db) and job(db)["status"] == "pending" and job(db)["error"]


@pytest.mark.parametrize("bad", [
    {"items": [dict(ITEM, line=2)]}, {"items": [dict(ITEM, line=None, page=3)]},
    {"items": [ITEM, ITEM]}, {"items": [dict(ITEM, quote=q) for q in (ROW, "4.5", "300", "A,4")]},
    {"items": [], "extra": "ignored?"}, {"bad": []}, RuntimeError("private-test-detail"), "approval", "tool",
])
async def test_one_delayed_retry_and_no_raw_error(case, bad):
    cfg, db, fake, _ = case
    if isinstance(bad, str):
        fake.event = bad
    else:
        fake.reply = bad
    await process_comparisons(cfg, fake)
    await process_comparisons(cfg, fake)
    assert len(fake.threads) == 1 and not notices(db)
    assert job(db)["status"] == "pending" and job(db)["error"] and "private" not in job(db)["error"]
    if bad == "approval":
        assert fake.denied
    db.execute("UPDATE comparison_jobs SET updated_at=?", (OLD,))
    await process_comparisons(cfg, fake)
    await process_comparisons(cfg, fake)
    assert job(db)["status"] == "failed" and len(fake.threads) == 2 and not notices(db)


async def test_tsv_retry_and_three_items(case):
    cfg, db, fake, path = case
    path.write_text("sample\tcurrent\ttemperature\nA\t4.5\t300\nB\t4.6\t301\nC\t4.7\t302", encoding="utf-8")
    db.execute("UPDATE media_assets SET filename='experiment.tsv'")
    fake.reply = RuntimeError()
    await process_comparisons(cfg, fake)
    db.execute("UPDATE comparison_jobs SET updated_at=?", (OLD,))
    items = [dict(ITEM, line=i, quote=q) for i, q in enumerate(path.read_text(encoding="utf-8").splitlines()[1:], 2)]
    fake.reply = {"items": items}
    await process_comparisons(cfg, fake)
    assert job(db)["status"] == "done" and not job(db)["error"]
    assert json.loads(notices(db)[0]["payload"])["items"] == items
    assert all(t["existing_thread_id"] is None for t in fake.threads)


@pytest.mark.parametrize("setup", [
    "DELETE FROM autonomy_state", """UPDATE autonomy_state SET value='{"auto_compare":false}'""",
    "UPDATE projects SET status='paused'", "UPDATE media_assets SET parse_status='processing'",
    "UPDATE media_assets SET filename='image.png'", "DELETE FROM comparison_jobs",
    "UPDATE project_evidence SET source_type='manual' WHERE id='e'",
    "UPDATE project_evidence SET updated_at='2025-02-01' WHERE id='e'",
    "UPDATE project_decisions SET status='pending'; UPDATE project_evidence SET confidence='disputed' WHERE id='b'",
    "UPDATE project_decisions SET updated_at='2025-02-01'; UPDATE project_evidence SET updated_at='2025-02-01' WHERE id='b'",
])
async def test_no_model_without_eligible_material_and_baseline(case, setup):
    cfg, db, fake, _ = case
    db.executescript(setup)
    await process_comparisons(cfg, fake)
    assert not fake.threads and not notices(db)


async def test_mock_and_missing_harness_do_not_claim(case):
    cfg, db, fake, _ = case
    await process_comparisons(cfg, None)
    cfg.harness_mode = "mock"
    await process_comparisons(cfg, fake)
    cfg.harness_mode, fake.mode = "codex", "mock"
    await process_comparisons(cfg, fake)
    assert not fake.threads and job(db)["status"] == "pending"


@pytest.mark.parametrize("change", [
    "UPDATE project_decisions SET outcome='变更' WHERE id='d'", "UPDATE projects SET status='done'",
    "UPDATE project_evidence SET project_id='other' WHERE id='e'", "UPDATE media_assets SET sha256='changed'",
    "UPDATE project_evidence SET confidence='disputed' WHERE id='b'", "file",
    """UPDATE autonomy_state SET value='{"auto_compare":false}'""",
])
async def test_recheck_after_model(case, change):
    cfg, db, fake, path = case

    async def mutate():
        if change == "file":
            path.write_text("replaced", encoding="utf-8")
        else:
            db.execute(change)

    fake.during_turn = mutate
    await process_comparisons(cfg, fake)
    assert job(db)["status"] == ("cancelled" if "auto_compare" in change else "stale")
    assert not notices(db)


async def test_exclusive_claim_and_recovery_reject_late_model(case):
    cfg, db, fake, _ = case
    entered, release = asyncio.Event(), asyncio.Event()

    async def block():
        entered.set()
        await release.wait()

    fake.during_turn = block
    first = asyncio.create_task(process_comparisons(cfg, fake))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        second = Fake(db)
        second.reply = {"items": []}
        await process_comparisons(cfg, second)
        assert not second.threads
        db.execute("UPDATE comparison_jobs SET updated_at=?", (OLD,))
        await process_comparisons(cfg, second)
        assert len(second.threads) == 1 and job(db)["status"] == "done"
    finally:
        release.set()
        await first
    assert not notices(db)


async def test_bounded_batch_and_no_backfill(case):
    cfg, db, fake, _ = case
    db.execute("INSERT INTO comparison_jobs(evidence_id,created_at,updated_at) VALUES('old',?,?)", (OLD, OLD))
    fake.reply = {"items": []}
    await process_comparisons(cfg, fake)
    assert len(fake.threads) == 1 and not notices(db)
    assert db.execute("SELECT count(*) FROM comparison_jobs WHERE status='pending'").fetchone()[0] == 1


@pytest.mark.parametrize("spans", [[[0, 4], [2, 7]], [[False, 1]], [[0, 1000]], [[0, -1]]])
async def test_malformed_pdf_index(case, spans):
    cfg, db, fake, _ = case
    make_pdf(cfg, db, spans)
    await process_comparisons(cfg, fake)
    assert job(db)["status"] == "stale" and not fake.threads


@pytest.mark.parametrize("missing", [False, True])
async def test_material_must_exist_inside_vault(case, missing):
    cfg, db, fake, path = case
    outside = cfg.media_dir.parent / "unlinked.csv"
    if not missing:
        outside.write_bytes(path.read_bytes())
    db.execute("UPDATE media_assets SET storage_path=?", (str(outside),))
    await process_comparisons(cfg, fake)
    assert job(db)["status"] == "stale" and not fake.threads


@pytest.mark.parametrize("body", ["first\n" * 400 + ROW, "first\n" + "x" * 48000 + ROW])
async def test_only_complete_lines_inside_input_budget(case, body):
    cfg, db, fake, path = case
    path.write_text(body, encoding="utf-8")
    fake.reply = {"items": [dict(ITEM, line=401)]}
    await process_comparisons(cfg, fake)
    material = fake.prompts[0]["material"]
    assert len(material) <= 400 and all(s["text"] == "first" for s in material)
    assert not notices(db) and job(db)["error"]


async def test_deleted_job_cannot_publish_and_source_removal_closes_old_sheet(case):
    cfg, db, fake, _ = case
    await process_comparisons(cfg, fake)
    await process_comparisons(cfg, fake)
    assert notices(db)[0]["closed_at"] is None
    db.execute("DELETE FROM project_evidence WHERE id='e'")
    assert job(db) is None
    await process_comparisons(cfg, fake)
    assert notices(db)[0]["closed_at"] and len(fake.threads) == 1
