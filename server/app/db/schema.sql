PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

-- 1. Isolated conversation / execution lanes mapped to Codex threads
CREATE TABLE IF NOT EXISTS lanes (
    lane_id TEXT PRIMARY KEY,
    lane_type TEXT NOT NULL CHECK(lane_type IN ('chat','ops','draft','heartbeat')),
    title TEXT NOT NULL,
    codex_thread_id TEXT,
    est_context_tokens INTEGER NOT NULL DEFAULT 0,
    compaction_count INTEGER NOT NULL DEFAULT 0,
    checkpoint_summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived')),
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 2. Multimodal messages stored per lane
CREATE TABLE IF NOT EXISTS messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT UNIQUE NOT NULL,
    lane_id TEXT NOT NULL REFERENCES lanes(lane_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant','system','approval_card','draft_card')),
    content_md TEXT NOT NULL,
    structured_json TEXT NOT NULL DEFAULT '{}',
    media_ids_json TEXT NOT NULL DEFAULT '[]',
    token_estimate INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_lane_seq ON messages(lane_id, seq);

-- 3. Durable monotonic event stream for mobile/desktop reconnect catch-up
CREATE TABLE IF NOT EXISTS ws_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    lane_id TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- 4. Media vault & resumable chunked uploads
CREATE TABLE IF NOT EXISTS upload_sessions (
    upload_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    total_size INTEGER NOT NULL,
    total_chunks INTEGER NOT NULL,
    received_chunks_json TEXT NOT NULL DEFAULT '[]',
    expected_sha256 TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','completed','aborted')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_assets (
    asset_id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    media_kind TEXT NOT NULL CHECK(media_kind IN ('image','video','audio','document','data','other')),
    size_bytes INTEGER NOT NULL,
    storage_path TEXT NOT NULL,
    preview_path TEXT,
    parse_status TEXT NOT NULL DEFAULT 'pending' CHECK(parse_status IN ('pending','processing','ready','failed')),
    parse_error TEXT,
    l1_summary TEXT NOT NULL DEFAULT '',
    l2_markdown_path TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_sha256 ON media_assets(sha256);

-- 5. Contacts & tiered temporal long-term memory
CREATE TABLE IF NOT EXISTS contacts (
    contact_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    relationship TEXT NOT NULL DEFAULT 'collaborator',
    addresses_json TEXT NOT NULL DEFAULT '[]',
    language_pref TEXT NOT NULL DEFAULT 'zh-CN',
    style_rules_md TEXT NOT NULL DEFAULT '',
    notes_md TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_facts (
    fact_id TEXT PRIMARY KEY,
    tier TEXT NOT NULL CHECK(tier IN ('L0','L1','L2')),
    scope TEXT NOT NULL DEFAULT 'global',
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    source_ref TEXT,
    embedding_json TEXT,
    valid_from TEXT NOT NULL,
    valid_until TEXT,
    superseded_by TEXT,
    confidence REAL NOT NULL DEFAULT 0.9,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_scope_valid ON memory_facts(scope, valid_until);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    fact_id UNINDEXED,
    title,
    content,
    scope,
    tags
);

-- 6. Pluggable external inbox & HITL draft -> review -> revise -> send FSM
CREATE TABLE IF NOT EXISTS external_messages (
    ext_msg_id TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    external_thread_id TEXT NOT NULL,
    sender_address TEXT NOT NULL,
    sender_name TEXT NOT NULL DEFAULT '',
    contact_id TEXT REFERENCES contacts(contact_id),
    subject TEXT NOT NULL DEFAULT '',
    body_text TEXT NOT NULL,
    media_ids_json TEXT NOT NULL DEFAULT '[]',
    received_at TEXT NOT NULL,
    triage_status TEXT NOT NULL DEFAULT 'ingested' CHECK(triage_status IN ('ingested','drafted','archived','ignored'))
);

CREATE TABLE IF NOT EXISTS draft_tasks (
    draft_id TEXT PRIMARY KEY,
    ext_msg_id TEXT NOT NULL REFERENCES external_messages(ext_msg_id),
    lane_id TEXT NOT NULL REFERENCES lanes(lane_id),
    channel TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN (
        'DRAFTING','PENDING_REVIEW','REVISING','SNOOZED',
        'SENDING','SENT','SEND_FAILED','DISMISSED'
    )),
    current_version INTEGER NOT NULL DEFAULT 1,
    recipient_json TEXT NOT NULL,
    subject TEXT NOT NULL,
    body_text TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    cited_memory_ids_json TEXT NOT NULL DEFAULT '[]',
    proposed_pref_update TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT UNIQUE,
    approval_actor TEXT,
    approved_at TEXT,
    sent_at TEXT,
    send_receipt_json TEXT NOT NULL DEFAULT '{}',
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS draft_revisions (
    revision_id TEXT PRIMARY KEY,
    draft_id TEXT NOT NULL REFERENCES draft_tasks(draft_id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    user_feedback TEXT,
    body_text TEXT NOT NULL,
    diff_unified TEXT NOT NULL DEFAULT '',
    cited_memory_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

-- 7. Execution approvals (Codex high-risk ops) & research ops snapshots
CREATE TABLE IF NOT EXISTS ops_approvals (
    approval_id TEXT PRIMARY KEY,
    lane_id TEXT NOT NULL,
    turn_id TEXT,
    kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    command_or_payload TEXT NOT NULL,
    risk_tier INTEGER NOT NULL DEFAULT 2,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','denied','expired')),
    decision_note TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS ops_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    target_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('healthy','warning','critical','unknown')),
    summary TEXT NOT NULL,
    metrics_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    target_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

-- Project facts are independent of chat history and execution approvals.
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    goal TEXT NOT NULL,
    owner TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','paused','done')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_milestones (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(project_id),
    title TEXT NOT NULL,
    due_date TEXT,
    status TEXT NOT NULL CHECK(status IN ('pending','done')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_project_milestones ON project_milestones(project_id);

CREATE TABLE IF NOT EXISTS project_evidence (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(project_id),
    source_type TEXT NOT NULL CHECK(source_type IN ('manual','message','media','snapshot','draft')),
    source_ref TEXT NOT NULL,
    source_label TEXT NOT NULL,
    source_excerpt TEXT NOT NULL,
    source_time TEXT,
    summary TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK(confidence IN ('unverified','supported','disputed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_id, id)
);

CREATE TABLE IF NOT EXISTS project_decisions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(project_id),
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','decided')),
    outcome TEXT NOT NULL,
    rationale TEXT NOT NULL,
    evidence_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id, evidence_id) REFERENCES project_evidence(project_id, id)
);
CREATE INDEX IF NOT EXISTS idx_project_decisions ON project_decisions(project_id, status);

CREATE TABLE IF NOT EXISTS project_actions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(project_id),
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('todo','blocked','done')),
    prerequisite TEXT NOT NULL,
    approval TEXT NOT NULL CHECK(approval IN ('manual','required')),
    acceptance TEXT NOT NULL,
    result TEXT NOT NULL,
    evidence_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id, evidence_id) REFERENCES project_evidence(project_id, id)
);
CREATE INDEX IF NOT EXISTS idx_project_actions ON project_actions(project_id, status);

-- Monotonic cursor keeps same-second edits distinct across worker restarts.
CREATE TABLE IF NOT EXISTS project_changes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(project_id),
    section TEXT NOT NULL,
    item_id TEXT NOT NULL,
    label TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_project_changes ON project_changes(project_id, seq);

CREATE TABLE IF NOT EXISTS project_digests (
    project_id TEXT PRIMARY KEY REFERENCES projects(project_id),
    last_seq INTEGER NOT NULL,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Global schedule, per-project watch policies and latest successful scan.
CREATE TABLE IF NOT EXISTS autonomy_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS commitments (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(project_id),
    person TEXT NOT NULL,
    title TEXT NOT NULL,
    due_date TEXT NOT NULL,
    result TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
-- Existing manually logged promises are outbound. Weekly reports are inbound.
CREATE TABLE IF NOT EXISTS commitment_parties (
    commitment_id TEXT PRIMARY KEY REFERENCES commitments(id) ON DELETE CASCADE,
    contact_id TEXT REFERENCES contacts(contact_id) ON DELETE SET NULL,
    direction TEXT NOT NULL CHECK(direction IN ('incoming','outgoing'))
);
CREATE INDEX IF NOT EXISTS commitments_due ON commitments(project_id, due_date);

CREATE TABLE IF NOT EXISTS autonomy_notices (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(project_id),
    kind TEXT NOT NULL,
    identity TEXT NOT NULL,
    priority INTEGER NOT NULL,
    title TEXT NOT NULL,
    reason TEXT NOT NULL,
    suggestion TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    released_at TEXT,
    snooze_until TEXT,
    choice TEXT,
    closed_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS active_identity ON autonomy_notices(identity) WHERE closed_at IS NULL;
CREATE INDEX IF NOT EXISTS notice_queue ON autonomy_notices(choice, closed_at, released_at);

CREATE TABLE IF NOT EXISTS autonomy_history (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    notice_id TEXT REFERENCES autonomy_notices(id),
    project_id TEXT REFERENCES projects(project_id),
    lane_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- One explicitly confirmed, fixed task template per project and signature.
CREATE TABLE IF NOT EXISTS autonomy_rules (
    notice_id TEXT PRIMARY KEY REFERENCES autonomy_notices(id),
    project_id TEXT NOT NULL REFERENCES projects(project_id),
    identity TEXT NOT NULL UNIQUE,
    next_due TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1))
);

-- One review per immutable PDF. A correction never changes the quotation.
CREATE TABLE IF NOT EXISTS weekly_reports (
    id TEXT PRIMARY KEY,
    sha256 TEXT UNIQUE NOT NULL,
    asset_id TEXT NOT NULL REFERENCES media_assets(asset_id),
    ext_msg_id TEXT REFERENCES external_messages(ext_msg_id),
    contact_id TEXT REFERENCES contacts(contact_id) ON DELETE SET NULL,
    project_id TEXT REFERENCES projects(project_id),
    person TEXT NOT NULL,
    basis TEXT NOT NULL,
    anchor TEXT NOT NULL,
    warning TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','reviewed','ignored')),
    snooze_until TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS report_entries (
    id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL REFERENCES weekly_reports(id),
    page INTEGER NOT NULL,
    quote TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('progress','commitment','blocker')),
    summary TEXT NOT NULL,
    due_date TEXT,
    decision TEXT NOT NULL DEFAULT 'pending' CHECK(decision IN ('pending','confirmed','ignored')),
    evidence_id TEXT UNIQUE REFERENCES project_evidence(id),
    record_id TEXT UNIQUE,
    reviewed_by TEXT,
    reviewed_at TEXT
);
CREATE TABLE IF NOT EXISTS report_entry_targets (
    entry_id TEXT PRIMARY KEY REFERENCES report_entries(id) ON DELETE CASCADE,
    contact_id TEXT REFERENCES contacts(contact_id) ON DELETE SET NULL,
    project_id TEXT REFERENCES projects(project_id),
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS report_queue ON report_entries(report_id,decision);
CREATE INDEX IF NOT EXISTS weekly_state ON weekly_reports(state,snooze_until);
CREATE TABLE IF NOT EXISTS desk_exposures (
    day TEXT NOT NULL,
    target TEXT NOT NULL,
    PRIMARY KEY(day,target)
);
CREATE INDEX IF NOT EXISTS desk_seen ON desk_exposures(target,day);

CREATE TABLE IF NOT EXISTS comparison_jobs (
    evidence_id TEXT PRIMARY KEY REFERENCES project_evidence(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    updated_at TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT ''
);

-- Explicit membership for shared projects. Free-text owners still work.
CREATE TABLE IF NOT EXISTS project_members (
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    contact_id TEXT NOT NULL REFERENCES contacts(contact_id) ON DELETE CASCADE,
    joined_at TEXT NOT NULL,
    PRIMARY KEY(project_id, contact_id)
);
CREATE INDEX IF NOT EXISTS members_by_contact ON project_members(contact_id);
