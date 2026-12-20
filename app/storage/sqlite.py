"""SQLite 连接、建表与迁移。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from app import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks_index (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    enabled       INTEGER NOT NULL DEFAULT 1,
    repository    TEXT,
    password_file TEXT,
    config_hash   TEXT,
    config_mtime  REAL,
    updated_at    TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id               TEXT NOT NULL,
    kind                  TEXT NOT NULL,
    status                TEXT NOT NULL,
    trigger               TEXT NOT NULL DEFAULT 'manual',
    started_at            TEXT NOT NULL,
    finished_at           TEXT,
    exit_code             INTEGER,
    snapshot_id           TEXT,
    files_new             INTEGER NOT NULL DEFAULT 0,
    files_changed         INTEGER NOT NULL DEFAULT 0,
    files_unmodified      INTEGER NOT NULL DEFAULT 0,
    data_added            INTEGER NOT NULL DEFAULT 0,
    total_bytes_processed INTEGER NOT NULL DEFAULT 0,
    duration_ms           INTEGER,
    error_code            TEXT,
    error_message         TEXT,
    detail                TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_task_started ON runs(task_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
CREATE INDEX IF NOT EXISTS idx_runs_kind ON runs(kind);

CREATE TABLE IF NOT EXISTS snapshots_cache (
    task_id     TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    short_id    TEXT,
    time        TEXT,
    hostname    TEXT,
    tags        TEXT,
    paths       TEXT,
    size_bytes  INTEGER,
    file_count  INTEGER,
    synced_at   TEXT,
    PRIMARY KEY (task_id, snapshot_id)
);

CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS alert_outbox (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    level      TEXT NOT NULL,
    task_id    TEXT,
    run_id     INTEGER,
    subject    TEXT NOT NULL,
    body       TEXT NOT NULL,
    recipients TEXT,
    status     TEXT NOT NULL DEFAULT 'pending',
    attempts   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    sent_at    TEXT,
    error      TEXT
);
CREATE INDEX IF NOT EXISTS idx_alert_status ON alert_outbox(status, created_at);

CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    actor      TEXT,
    action     TEXT NOT NULL,
    target     TEXT,
    detail     TEXT,
    ip         TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at DESC);
"""


def connect() -> sqlite3.Connection:
    settings.DB_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.DB_FILE, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _migrate(conn: sqlite3.Connection) -> None:
    """为历史库补列，保证升级不丢数据。"""
    expected = {
        "runs": {
            "trigger": "TEXT NOT NULL DEFAULT 'manual'",
            "files_changed": "INTEGER NOT NULL DEFAULT 0",
            "files_unmodified": "INTEGER NOT NULL DEFAULT 0",
            "total_bytes_processed": "INTEGER NOT NULL DEFAULT 0",
            "detail": "TEXT",
        },
        "tasks_index": {"config_mtime": "REAL"},
    }
    for table, columns in expected.items():
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, ddl in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
