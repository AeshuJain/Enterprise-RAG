"""
database.py
SQLite-backed metadata store for users, workspaces, documents, access
control and audit history. SQLite is used to keep the project
dependency-light while still modeling a real multi-tenant schema; swapping
in Postgres later only requires changing get_connection() and the
executemany placeholder style, since the SQL here is intentionally portable.
"""
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

import config

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT UNIQUE NOT NULL,
    email           TEXT UNIQUE NOT NULL,
    full_name       TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    is_super_admin  INTEGER NOT NULL DEFAULT 0,
    is_active       INTEGER NOT NULL DEFAULT 1,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    created_at      TEXT NOT NULL,
    last_login_at   TEXT
);

CREATE TABLE IF NOT EXISTS workspaces (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT UNIQUE NOT NULL,
    description TEXT,
    created_by  INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    is_active   INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (created_by) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS workspace_members (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    role         TEXT NOT NULL,
    added_at     TEXT NOT NULL,
    UNIQUE(workspace_id, user_id),
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS documents (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id    INTEGER NOT NULL,
    original_name   TEXT NOT NULL,
    file_type       TEXT NOT NULL,
    sensitivity     TEXT NOT NULL DEFAULT 'Internal',
    is_restricted   INTEGER NOT NULL DEFAULT 0,
    tags            TEXT,
    current_version INTEGER NOT NULL DEFAULT 1,
    uploaded_by     INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    is_deleted      INTEGER NOT NULL DEFAULT 0,
    deleted_at      TEXT,
    deleted_by      INTEGER,
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
    FOREIGN KEY (uploaded_by) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS document_versions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id     INTEGER NOT NULL,
    version_number  INTEGER NOT NULL,
    storage_path    TEXT NOT NULL,
    file_hash       TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    chunk_count     INTEGER NOT NULL DEFAULT 0,
    uploaded_by     INTEGER NOT NULL,
    uploaded_at     TEXT NOT NULL,
    UNIQUE(document_id, version_number),
    FOREIGN KEY (document_id) REFERENCES documents(id),
    FOREIGN KEY (uploaded_by) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS document_access (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id  INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    permission   TEXT NOT NULL DEFAULT 'view',
    granted_by   INTEGER NOT NULL,
    granted_at   TEXT NOT NULL,
    UNIQUE(document_id, user_id),
    FOREIGN KEY (document_id) REFERENCES documents(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL,
    user_id       INTEGER,
    username      TEXT,
    workspace_id  INTEGER,
    action        TEXT NOT NULL,
    resource_type TEXT,
    resource_id   INTEGER,
    details        TEXT,
    status        TEXT NOT NULL DEFAULT 'success'
);

-- Conversation threads (conversational memory for Smart Search)
CREATE TABLE IF NOT EXISTS conversations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    workspace_id  INTEGER NOT NULL,
    title         TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    is_archived   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    role            TEXT NOT NULL,             -- 'user' | 'assistant'
    content         TEXT NOT NULL,
    sources_json    TEXT,                       -- list of {document_id, source_file, page, snippet}
    created_at      TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id)
);

-- Thumbs up/down feedback on assistant answers (Ragas/TruLens-ready export)
CREATE TABLE IF NOT EXISTS feedback (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id   INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    workspace_id INTEGER NOT NULL,
    rating       TEXT NOT NULL,                 -- 'up' | 'down'
    reason       TEXT,                          -- free text or tag e.g. 'hallucination','poor_formatting'
    created_at   TEXT NOT NULL,
    FOREIGN KEY (message_id) REFERENCES messages(id)
);

-- Structured search analytics (separate from audit_log so gap analysis stays cheap to query)
CREATE TABLE IF NOT EXISTS search_queries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    workspace_id INTEGER NOT NULL,
    query_text   TEXT NOT NULL,
    hit_count    INTEGER NOT NULL DEFAULT 0,
    found        INTEGER NOT NULL DEFAULT 1,     -- 0 => "information not found" (a documentation gap)
    mode         TEXT NOT NULL DEFAULT 'search',  -- 'search' | 'compare'
    ts           TEXT NOT NULL
);

-- Cached per-document AI insights, generated on upload
CREATE TABLE IF NOT EXISTS document_summaries (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id       INTEGER NOT NULL,
    version_number    INTEGER NOT NULL,
    executive_summary TEXT,
    key_takeaways_json TEXT,
    action_items_json  TEXT,
    suggested_questions_json TEXT,
    generated_at      TEXT NOT NULL,
    UNIQUE(document_id, version_number),
    FOREIGN KEY (document_id) REFERENCES documents(id)
);

-- Admin-configurable compliance checklists, per workspace
CREATE TABLE IF NOT EXISTS compliance_checklists (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    name         TEXT NOT NULL,
    doc_type     TEXT,                          -- e.g. 'Contract', 'Invoice', free text
    items_json   TEXT NOT NULL,                  -- list of {label, description}
    created_by   INTEGER NOT NULL,
    created_at   TEXT NOT NULL,
    is_active    INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS compliance_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    checklist_id  INTEGER NOT NULL,
    document_id   INTEGER NOT NULL,
    workspace_id  INTEGER NOT NULL,
    run_by        INTEGER NOT NULL,
    run_at        TEXT NOT NULL,
    results_json  TEXT NOT NULL,                  -- list of {item, status, evidence}
    flagged_count INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (checklist_id) REFERENCES compliance_checklists(id),
    FOREIGN KEY (document_id) REFERENCES documents(id)
);

-- Record of generated exports (for the Reports tab / re-download)
CREATE TABLE IF NOT EXISTS exports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    workspace_id INTEGER NOT NULL,
    export_type  TEXT NOT NULL,                   -- 'search_answer' | 'compliance_run'
    format       TEXT NOT NULL,                   -- 'pdf' | 'csv' | 'md'
    file_path    TEXT NOT NULL,
    title        TEXT,
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_docs_workspace ON documents(workspace_id);
CREATE INDEX IF NOT EXISTS idx_members_workspace ON workspace_members(workspace_id);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
CREATE INDEX IF NOT EXISTS idx_audit_workspace ON audit_log(workspace_id);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_search_queries_ws ON search_queries(workspace_id);
CREATE INDEX IF NOT EXISTS idx_search_queries_found ON search_queries(found);
CREATE INDEX IF NOT EXISTS idx_conversations_user_ws ON conversations(user_id, workspace_id);
CREATE INDEX IF NOT EXISTS idx_compliance_runs_doc ON compliance_runs(document_id);
"""


def get_connection() -> sqlite3.Connection:
    """One connection per thread (Streamlit reruns on the same thread per session)."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(str(config.DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        _local.conn = conn
    return conn


@contextmanager
def tx():
    """Context manager giving a cursor and committing/rolling back automatically."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db():
    conn = get_connection()
    conn.executescript(SCHEMA)
    conn.commit()


def now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"
