PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    suffix TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','processing','completed','failed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    units_done INTEGER NOT NULL DEFAULT 0,
    units_total INTEGER NOT NULL DEFAULT 0,
    source_text TEXT,
    result TEXT,
    issues TEXT NOT NULL DEFAULT '[]',
    engine TEXT,
    error TEXT,
    duration_ms INTEGER,
    revision INTEGER NOT NULL DEFAULT 0,
    vector TEXT,
    identity TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    action TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_queue ON documents(status,created_at,id);
CREATE INDEX IF NOT EXISTS documents_fingerprint ON documents(sha256);
CREATE INDEX IF NOT EXISTS documents_identity ON documents(identity);
CREATE INDEX IF NOT EXISTS events_history ON events(document_id,id);
CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(document_id UNINDEXED,name,source_text,result);
