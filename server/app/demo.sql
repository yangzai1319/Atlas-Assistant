PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS members(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL,
    device_hash TEXT UNIQUE NOT NULL, created_at INTEGER NOT NULL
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
CREATE UNIQUE INDEX IF NOT EXISTS active_rule ON rules(project_id) WHERE status='active';
CREATE TABLE IF NOT EXISTS activations(rule_id TEXT REFERENCES rules, actor TEXT REFERENCES members, activated_at REAL);
