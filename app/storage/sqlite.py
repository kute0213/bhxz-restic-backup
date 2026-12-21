"""SQLite 连接、建表与迁移。"""

from __future__ import annotations

import re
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
    id                    INTEGER PRIMARY KEY,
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
    id         INTEGER PRIMARY KEY,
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
    id         INTEGER PRIMARY KEY,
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

    rebuilt = False
    for table in ("runs", "alert_outbox", "audit_log"):
        rebuilt = _drop_autoincrement(conn, table) or rebuilt
    if rebuilt:
        # 重建表会连带删除索引，按最新结构补齐
        conn.executescript(SCHEMA)


def _drop_autoincrement(conn: sqlite3.Connection, table: str) -> bool:
    """把历史自增主键表重建为显式主键表（ID 由雪花算法赋值）。

    只改主键生成方式，原有行原样保留（旧的小整数 ID 继续有效），
    因此日志、运行记录、审计之间的历史引用不会断。
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    if row is None or "AUTOINCREMENT" not in (row["sql"] or "").upper():
        return False

    columns = [item["name"] for item in conn.execute(f"PRAGMA table_info({table})")]
    if not columns:
        return False
    temp = f"{table}__snowflake"
    ddl = re.sub(r"\bAUTOINCREMENT\b", "", row["sql"], flags=re.IGNORECASE)
    ddl = re.sub(
        rf"^(\s*CREATE TABLE\s+(IF NOT EXISTS\s+)?)['\"`]?{table}['\"`]?",
        rf"\1{temp}",
        ddl,
        count=1,
        flags=re.IGNORECASE,
    )
    column_list = ", ".join(columns)
    conn.execute(f"DROP TABLE IF EXISTS {temp}")
    conn.execute(ddl)
    conn.execute(f"INSERT INTO {temp} ({column_list}) SELECT {column_list} FROM {table}")
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {temp} RENAME TO {table}")
    return True
