PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS members(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL,
    device_hash TEXT UNIQUE NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS student_passwords(
    member_id TEXT PRIMARY KEY REFERENCES members, salt BLOB NOT NULL, verifier BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS assistant_preferences(
    member_id TEXT PRIMARY KEY REFERENCES members,
    style TEXT NOT NULL CHECK(style IN ('adaptive','brief','explain','actions')),
    review INTEGER NOT NULL CHECK(review IN (0,1)),
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions(
    hash TEXT PRIMARY KEY, member_id TEXT NOT NULL REFERENCES members, expires INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_teacher ON members(role) WHERE role='teacher';
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL);
INSERT OR IGNORE INTO projects VALUES ('research','课题组科研训练');
CREATE TABLE IF NOT EXISTS membership(
    member_id TEXT REFERENCES members, project_id TEXT REFERENCES projects,
    PRIMARY KEY(member_id,project_id)
);
CREATE TABLE IF NOT EXISTS invites(hash TEXT PRIMARY KEY, role TEXT, projects TEXT, expires INTEGER);
CREATE TABLE IF NOT EXISTS tasks(
    id TEXT PRIMARY KEY, request_id TEXT, owner_id TEXT REFERENCES members,
    project_id TEXT REFERENCES projects, lane_id TEXT, domain TEXT, prompt TEXT,
    status TEXT, result TEXT DEFAULT '', progress TEXT DEFAULT '[]',
    reply TEXT DEFAULT '', created_at TEXT, UNIQUE(owner_id,request_id)
);
CREATE INDEX IF NOT EXISTS queue ON tasks(status);
CREATE INDEX IF NOT EXISTS by_lane ON tasks(lane_id);
CREATE TABLE IF NOT EXISTS shares(
    id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, source_id TEXT REFERENCES tasks, text TEXT
);
CREATE TABLE IF NOT EXISTS rules(
    id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, source_id TEXT REFERENCES tasks,
    text TEXT, status TEXT, version INTEGER, UNIQUE(project_id,version)
);
-- Each independent instruction has its own revision chain. Old databases had
-- one active version for the entire project, now retained as a single chain.
DROP INDEX IF EXISTS active_rule;
CREATE TABLE IF NOT EXISTS rule_families(
    rule_id TEXT PRIMARY KEY REFERENCES rules(id) ON DELETE CASCADE, family TEXT NOT NULL
);
INSERT OR IGNORE INTO rule_families SELECT id,'legacy:'||project_id FROM rules;
CREATE INDEX IF NOT EXISTS rule_project_status ON rules(project_id,status);
CREATE TABLE IF NOT EXISTS activations(rule_id TEXT REFERENCES rules, actor TEXT REFERENCES members, activated_at REAL);
-- Optional task data stays separate so existing task records and releases remain usable.
CREATE TABLE IF NOT EXISTS task_links(
    task_id TEXT PRIMARY KEY REFERENCES tasks, parent_id TEXT REFERENCES tasks,
    report_id TEXT, rule_version INTEGER, source_ids TEXT NOT NULL DEFAULT '[]',
    unavailable INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS task_parent ON task_links(parent_id);
CREATE TABLE IF NOT EXISTS invite_handles(
    id INTEGER PRIMARY KEY AUTOINCREMENT, invite_hash TEXT UNIQUE NOT NULL REFERENCES invites(hash) ON DELETE CASCADE
);
INSERT OR IGNORE INTO invite_handles(invite_hash) SELECT hash FROM invites WHERE role='student';
CREATE TABLE IF NOT EXISTS task_routes(
    task_id TEXT PRIMARY KEY REFERENCES tasks(id),
    domains TEXT NOT NULL, direct INTEGER NOT NULL DEFAULT 0, private INTEGER NOT NULL DEFAULT 0,
    briefing TEXT NOT NULL DEFAULT '', remarks TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS task_evidence(
    task_id TEXT REFERENCES tasks(id), ref TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
    excerpt TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY(task_id,ref)
);
CREATE INDEX IF NOT EXISTS evidence_ref ON task_evidence(ref);
CREATE TABLE IF NOT EXISTS task_inputs(
    task_id TEXT PRIMARY KEY REFERENCES tasks(id), ref TEXT NOT NULL, version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS learning(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), owner_id TEXT REFERENCES members(id),
    source_type TEXT NOT NULL, source_id TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
    status TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL,
    rule_id TEXT REFERENCES rules(id), UNIQUE(source_type,source_id,kind)
);
CREATE INDEX IF NOT EXISTS learning_scope ON learning(project_id,owner_id,status);
CREATE TABLE IF NOT EXISTS learning_history(
    memory_id TEXT NOT NULL REFERENCES learning(id), revision INTEGER NOT NULL, body TEXT NOT NULL,
    status TEXT NOT NULL, changed_at TEXT NOT NULL, actor_id TEXT REFERENCES members(id),
    PRIMARY KEY(memory_id,revision)
);
CREATE TABLE IF NOT EXISTS learning_inbox(
    kind TEXT NOT NULL, source_id TEXT NOT NULL, PRIMARY KEY(kind,source_id)
);
CREATE TABLE IF NOT EXISTS preference_history(
    member_id TEXT NOT NULL REFERENCES members(id), version INTEGER NOT NULL, style TEXT NOT NULL,
    review INTEGER NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(member_id,version)
);
INSERT OR IGNORE INTO preference_history
    SELECT member_id,version,style,review,datetime('now') FROM assistant_preferences;
CREATE TRIGGER IF NOT EXISTS preference_created AFTER INSERT ON assistant_preferences BEGIN
    INSERT OR REPLACE INTO preference_history VALUES(new.member_id,new.version,new.style,new.review,datetime('now'));
END;
CREATE TRIGGER IF NOT EXISTS preference_changed AFTER UPDATE ON assistant_preferences BEGIN
    INSERT OR REPLACE INTO preference_history VALUES(new.member_id,new.version,new.style,new.review,datetime('now'));
END;
CREATE TRIGGER IF NOT EXISTS reply_learn AFTER UPDATE OF reply ON tasks
WHEN new.reply<>old.reply AND new.project_id IS NOT NULL BEGIN
    INSERT OR IGNORE INTO learning_inbox VALUES('reply',new.id);
END;

CREATE TABLE IF NOT EXISTS task_steers(
    owner_id TEXT NOT NULL REFERENCES members(id), request_id TEXT NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(id), prompt TEXT NOT NULL,
    status TEXT NOT NULL, PRIMARY KEY(owner_id,request_id)
);
CREATE INDEX IF NOT EXISTS steers_by_task ON task_steers(task_id);

-- Native thread history can carry prior evidence into a turn without parent_id.
CREATE TABLE IF NOT EXISTS task_threads(
    task_id TEXT PRIMARY KEY REFERENCES tasks(id), scope TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS thread_scope ON task_threads(scope);
CREATE TRIGGER IF NOT EXISTS retire_thread_history AFTER UPDATE OF unavailable ON task_links
WHEN NEW.unavailable=1 AND OLD.unavailable=0 BEGIN
    UPDATE task_links SET unavailable=1 WHERE unavailable=0 AND task_id IN (
        SELECT b.task_id FROM task_threads a JOIN task_threads b ON a.scope=b.scope
        WHERE a.task_id=NEW.task_id AND b.rowid>a.rowid
    );
END;
