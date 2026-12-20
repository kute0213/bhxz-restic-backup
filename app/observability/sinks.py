"""日志落点（Sink）：控制台、文本文件、DuckDB。

Sink 之间互不感知，全部由 LoggingManager 统一分发；新增落点只需实现 write()。
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from threading import RLock
from typing import Any, Iterable

from app.observability.formatters import JsonFormatter, TextFormatter
from app.observability.record import LogRecord, format_ts

SCHEMA = """
CREATE TABLE IF NOT EXISTS logs (
    ts      TIMESTAMP NOT NULL,
    level   VARCHAR   NOT NULL,
    module  VARCHAR   NOT NULL,
    task_id VARCHAR,
    run_id  BIGINT,
    event   VARCHAR   NOT NULL,
    message TEXT      NOT NULL,
    extra   VARCHAR
);
"""

COLUMNS = "ts, level, module, task_id, run_id, event, message, extra"
COLUMN_LIST = COLUMNS.split(", ")


class Sink:
    """日志落点基类。"""

    name = "sink"

    def open(self) -> None:
        return None

    def write(self, records: list[LogRecord]) -> None:
        raise NotImplementedError

    def close(self) -> None:
        return None


class ConsoleSink(Sink):
    """标准输出：交给 NSSM / MCSM 之类守护进程收集。

    支持安装写入钩子：交互式控制台可在日志前后重绘提示符，避免日志覆盖输入行。
    """

    name = "console"

    def __init__(self, stream=None) -> None:
        self._stream = stream
        self._formatter = TextFormatter()
        self.hook = None

    def set_hook(self, hook) -> None:
        self.hook = hook

    def write(self, records: list[LogRecord]) -> None:
        # extra.console=False 的记录只进文件与数据库，不再重复打印到控制台
        visible = [record for record in records if not (record.extra or {}).get("console") is False]
        if not visible:
            return
        text = self._formatter.format_many(visible)
        if self.hook is not None:
            try:
                self.hook(text)
                return
            except Exception:  # noqa: BLE001 - 钩子异常时退回直接写入
                pass
        stream = self._stream or sys.stdout
        try:
            stream.write(text)
            stream.flush()
        except Exception:  # noqa: BLE001 - 控制台不可用不能中断业务
            pass


class FileSink(Sink):
    """文本文件落点：超过上限自动轮转，只保留一份历史。"""

    name = "file"

    def __init__(self, path: Path | str, max_bytes: int = 2 * 1024 * 1024) -> None:
        self.path = Path(path)
        self.max_bytes = max_bytes
        self._formatter = TextFormatter()
        self._lock = RLock()

    def open(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def write(self, records: list[LogRecord]) -> None:
        text = self._formatter.format_many(records)
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._rotate_if_needed()
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(text)
            except OSError:
                pass

    def _rotate_if_needed(self) -> None:
        try:
            if self.path.exists() and self.path.stat().st_size >= self.max_bytes:
                backup = self.path.with_suffix(self.path.suffix + ".1")
                if backup.exists():
                    backup.unlink()
                self.path.rename(backup)
        except OSError:
            pass


class DuckDBSink(Sink):
    """DuckDB 落点：唯一的结构化存储，同时承担面板查询与导出。"""

    name = "duckdb"

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = RLock()
        self._conn = None
        self.error: str | None = None
        self.dropped = 0

    # ------------------------------------------------------------ 生命周期

    def open(self) -> None:
        try:
            import duckdb
        except Exception as exc:  # pragma: no cover - 缺依赖时降级
            self.error = f"缺少 duckdb 依赖：{exc}"
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                self._conn = duckdb.connect(str(self.path))
                self._conn.execute(SCHEMA)
                self._ensure_columns()
                try:
                    self._conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_ts ON logs(ts)")
                except Exception:  # noqa: BLE001 - 旧版本不支持索引时不影响写入
                    pass
        except Exception as exc:  # noqa: BLE001 - 数据库不可用时要降级而不是崩溃
            self.error = f"DuckDB 不可用：{exc}"
            self._conn = None

    def _ensure_columns(self) -> None:
        """兼容历史库结构：缺列就补列，避免旧表导致日志永远写不进去。"""
        if self._conn is None:
            return
        existing = {row[1] for row in self._conn.execute("PRAGMA table_info('logs')").fetchall()}
        for name, ddl in (
            ("level", "VARCHAR DEFAULT 'INFO'"),
            ("module", "VARCHAR DEFAULT 'app'"),
            ("task_id", "VARCHAR"),
            ("run_id", "BIGINT"),
            ("event", "VARCHAR DEFAULT 'unknown'"),
            ("message", "TEXT DEFAULT ''"),
            ("extra", "VARCHAR"),
        ):
            if name not in existing:
                self._conn.execute(f"ALTER TABLE logs ADD COLUMN {name} {ddl}")

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:  # noqa: BLE001
                    pass
                self._conn = None

    @property
    def ready(self) -> bool:
        return self._conn is not None

    # ------------------------------------------------------------ 写入

    def write(self, records: list[LogRecord]) -> None:
        if self._conn is None:
            self.dropped += len(records)
            return
        rows = [record.to_row() for record in records]
        with self._lock:
            try:
                self._conn.executemany(
                    f"INSERT INTO logs ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows
                )
            except Exception as exc:  # noqa: BLE001
                self.error = f"日志写入失败：{exc}"
                self.dropped += len(rows)

    # ------------------------------------------------------------ 查询

    def _where(self, filters: dict) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if filters.get("level"):
            clauses.append("level = ?")
            params.append(str(filters["level"]).upper())
        for key in ("task_id", "event"):
            if filters.get(key):
                clauses.append(f"{key} = ?")
                params.append(filters[key])
        if filters.get("run_id"):
            clauses.append("run_id = ?")
            params.append(int(filters["run_id"]))
        if filters.get("keyword"):
            clauses.append("(message ILIKE ? OR event ILIKE ?)")
            params.extend([f"%{filters['keyword']}%", f"%{filters['keyword']}%"])
        if filters.get("from_ts"):
            clauses.append("ts >= ?")
            params.append(filters["from_ts"])
        if filters.get("to_ts"):
            clauses.append("ts <= ?")
            params.append(filters["to_ts"])
        if filters.get("before_ts"):
            clauses.append("ts < ?")
            params.append(filters["before_ts"])
        return (f"WHERE {' AND '.join(clauses)}" if clauses else ""), params

    def query(self, filters: dict | None = None, limit: int = 100, offset: int = 0) -> list[dict]:
        if self._conn is None:
            return []
        filters = filters or {}
        where, params = self._where(filters)
        sql = f"SELECT {COLUMNS} FROM logs {where} ORDER BY ts DESC LIMIT ? OFFSET ?"
        with self._lock:
            try:
                rows = self._conn.execute(sql, (*params, int(limit), int(offset))).fetchall()
            except Exception as exc:  # noqa: BLE001 - 查询失败要把原因带回面板
                self.error = f"日志查询失败：{exc}"
                return []
        return [self._row_to_dict(row) for row in rows]

    def count(self, filters: dict | None = None) -> int:
        if self._conn is None:
            return 0
        where, params = self._where(filters or {})
        with self._lock:
            try:
                row = self._conn.execute(f"SELECT COUNT(*) FROM logs {where}", params).fetchone()
            except Exception as exc:  # noqa: BLE001
                self.error = f"日志统计失败：{exc}"
                return 0
        return int(row[0]) if row else 0

    def purge(self, retention_days: int) -> int:
        if self._conn is None:
            return 0
        threshold = datetime.now() - timedelta(days=max(1, int(retention_days)))
        with self._lock:
            try:
                row = self._conn.execute("SELECT COUNT(*) FROM logs WHERE ts < ?", (threshold,)).fetchone()
                self._conn.execute("DELETE FROM logs WHERE ts < ?", (threshold,))
            except Exception as exc:  # noqa: BLE001
                self.error = f"日志清理失败：{exc}"
                return 0
        return int(row[0]) if row else 0

    def export_csv(self, path: Path, filters: dict | None = None) -> int:
        rows = self.query(filters, limit=100000)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(["时间", "级别", "模块", "任务", "运行", "事件", "内容", "附加"])
            for row in rows:
                writer.writerow(
                    [
                        row.get("ts"),
                        row.get("level"),
                        row.get("module"),
                        row.get("task_id") or "",
                        row.get("run_id") or "",
                        row.get("event"),
                        row.get("message"),
                        json.dumps(row.get("extra"), ensure_ascii=False) if row.get("extra") else "",
                    ]
                )
        return len(rows)

    @staticmethod
    def _row_to_dict(row: Iterable) -> dict:
        item = dict(zip(COLUMN_LIST, row))
        item["ts"] = format_ts(item.get("ts"))
        if item.get("extra"):
            try:
                item["extra"] = json.loads(item["extra"])
            except Exception:  # noqa: BLE001
                pass
        return item
