"""SQLite 数据访问。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from app.storage.sqlite import db
from app.utils import snowflake
from app.utils.timeutil import now_iso

RUN_FIELDS = {
    "status",
    "finished_at",
    "exit_code",
    "snapshot_id",
    "files_new",
    "files_changed",
    "files_unmodified",
    "data_added",
    "total_bytes_processed",
    "duration_ms",
    "error_code",
    "error_message",
    "detail",
}


def _rows(rows) -> list[dict]:
    return [dict(row) for row in rows]


# ---------------------------------------------------------------- 任务索引


def upsert_task_index(
    task_id: str,
    name: str,
    enabled: bool,
    repository: str | None,
    password_file: str | None,
    config_hash: str,
    config_mtime: float,
) -> None:
    with db() as conn:
        conn.execute(
            """
            INSERT INTO tasks_index (id, name, enabled, repository, password_file, config_hash, config_mtime, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,
                enabled=excluded.enabled,
                repository=excluded.repository,
                password_file=excluded.password_file,
                config_hash=excluded.config_hash,
                config_mtime=excluded.config_mtime,
                updated_at=excluded.updated_at
            """,
            (task_id, name, 1 if enabled else 0, repository, password_file, config_hash, config_mtime, now_iso()),
        )


def delete_task_index(task_id: str) -> None:
    with db() as conn:
        conn.execute("DELETE FROM tasks_index WHERE id = ?", (task_id,))


def list_task_index() -> list[dict]:
    with db() as conn:
        return _rows(conn.execute("SELECT * FROM tasks_index ORDER BY id").fetchall())


# ---------------------------------------------------------------- 运行记录


def create_run(task_id: str, kind: str, trigger: str) -> int:
    """新建运行记录：ID 由雪花算法生成（长期数据不使用数据库自增序列）。"""
    run_id = snowflake.next_id()
    with db() as conn:
        conn.execute(
            "INSERT INTO runs (id, task_id, kind, status, trigger, started_at) VALUES (?, ?, ?, 'queued', ?, ?)",
            (run_id, task_id, kind, trigger, now_iso()),
        )
    return run_id


def update_run(run_id: int, **fields: Any) -> None:
    payload = {key: value for key, value in fields.items() if key in RUN_FIELDS}
    if not payload:
        return
    assignments = ", ".join(f"{key} = ?" for key in payload)
    with db() as conn:
        conn.execute(f"UPDATE runs SET {assignments} WHERE id = ?", (*payload.values(), run_id))


def get_run(run_id: int) -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None


def list_runs(
    task_id: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    from_ts: str | None = None,
    to_ts: str | None = None,
) -> list[dict]:
    clauses: list[str] = []
    params: list[Any] = []
    if task_id:
        clauses.append("task_id = ?")
        params.append(task_id)
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if from_ts:
        clauses.append("started_at >= ?")
        params.append(from_ts)
    if to_ts:
        clauses.append("started_at <= ?")
        params.append(to_ts)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db() as conn:
        rows = conn.execute(
            f"SELECT * FROM runs {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        return _rows(rows)


def count_runs(task_id: str | None = None, status: str | None = None) -> int:
    clauses: list[str] = []
    params: list[Any] = []
    if task_id:
        clauses.append("task_id = ?")
        params.append(task_id)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db() as conn:
        row = conn.execute(f"SELECT COUNT(*) AS total FROM runs {where}", params).fetchone()
        return int(row["total"])


def last_run(task_id: str, kind: str | None = None, status: str | None = None) -> dict | None:
    runs = list_runs(task_id=task_id, kind=kind, status=status, limit=1)
    return runs[0] if runs else None


def active_runs() -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM runs WHERE status IN ('queued', 'running') ORDER BY id DESC"
        ).fetchall()
        return _rows(rows)


def mark_interrupted() -> int:
    with db() as conn:
        cursor = conn.execute(
            """UPDATE runs SET status = 'interrupted', finished_at = ?,
                   error_code = 'INTERRUPTED', error_message = '进程重启，运行被中断'
               WHERE status IN ('queued', 'running')""",
            (now_iso(),),
        )
        return cursor.rowcount


# ---------------------------------------------------------------- 快照缓存


def replace_snapshots(task_id: str, snapshots: list[dict]) -> None:
    with db() as conn:
        conn.execute("DELETE FROM snapshots_cache WHERE task_id = ?", (task_id,))
        for item in snapshots:
            conn.execute(
                """INSERT OR REPLACE INTO snapshots_cache
                   (task_id, snapshot_id, short_id, time, hostname, tags, paths, synced_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    item.get("id"),
                    item.get("short_id"),
                    item.get("time"),
                    item.get("hostname"),
                    json.dumps(item.get("tags") or [], ensure_ascii=False),
                    json.dumps(item.get("paths") or [], ensure_ascii=False),
                    now_iso(),
                ),
            )


def list_snapshots(task_id: str, limit: int | None = None, offset: int = 0) -> list[dict]:
    sql = "SELECT * FROM snapshots_cache WHERE task_id = ? ORDER BY time DESC"
    params: list[Any] = [task_id]
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params.extend([int(limit), int(offset)])
    with db() as conn:
        rows = conn.execute(sql, params).fetchall()
    result = []
    for row in _rows(rows):
        row["tags"] = json.loads(row.get("tags") or "[]")
        row["paths"] = json.loads(row.get("paths") or "[]")
        result.append(row)
    return result


def count_snapshots(task_id: str) -> int:
    with db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM snapshots_cache WHERE task_id = ?", (task_id,)
        ).fetchone()
    return int(row["total"]) if row else 0


# ---------------------------------------------------------------- 设置


def get_setting(key: str, default: Any = None) -> Any:
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: Any) -> None:
    with db() as conn:
        conn.execute(
            """INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (key, value, now_iso()),
        )


def all_settings() -> dict:
    with db() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {row["key"]: row["value"] for row in rows}


# ---------------------------------------------------------------- 告警发件箱


def enqueue_alert(
    level: str,
    task_id: str | None,
    run_id: int | None,
    subject: str,
    body: str,
    recipients: list[str],
) -> int:
    alert_id = snowflake.next_id()
    with db() as conn:
        conn.execute(
            """INSERT INTO alert_outbox (id, level, task_id, run_id, subject, body, recipients, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
            (alert_id, level, task_id, run_id, subject, body, ",".join(recipients), now_iso()),
        )
    return alert_id


def recent_alert(task_id: str | None, level: str, minutes: int) -> dict | None:
    threshold = (datetime.now().astimezone() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    with db() as conn:
        if task_id:
            row = conn.execute(
                """SELECT * FROM alert_outbox WHERE task_id = ? AND level = ? AND created_at >= ?
                   ORDER BY id DESC LIMIT 1""",
                (task_id, level, threshold),
            ).fetchone()
        else:
            row = conn.execute(
                """SELECT * FROM alert_outbox WHERE task_id IS NULL AND level = ? AND created_at >= ?
                   ORDER BY id DESC LIMIT 1""",
                (level, threshold),
            ).fetchone()
    return dict(row) if row else None


def mark_alert_sent(alert_id: int) -> None:
    with db() as conn:
        conn.execute(
            "UPDATE alert_outbox SET status = 'sent', sent_at = ?, attempts = attempts + 1 WHERE id = ?",
            (now_iso(), alert_id),
        )


def mark_alert_failed(alert_id: int, error: str, final: bool) -> None:
    with db() as conn:
        conn.execute(
            "UPDATE alert_outbox SET status = ?, error = ?, attempts = attempts + 1 WHERE id = ?",
            ("failed" if final else "retrying", error[:500], alert_id),
        )


def list_alerts(limit: int = 50) -> list[dict]:
    with db() as conn:
        return _rows(
            conn.execute("SELECT * FROM alert_outbox ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        )


# ---------------------------------------------------------------- 审计


def add_audit(
    actor: str, action: str, target: str | None = None, detail: dict | None = None, ip: str | None = None
) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO audit_log (id, actor, action, target, detail, ip, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                snowflake.next_id(),
                actor,
                action,
                target,
                json.dumps(detail or {}, ensure_ascii=False),
                ip,
                now_iso(),
            ),
        )


def list_audit(limit: int = 100, offset: int = 0) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall()
    return _rows(rows)
