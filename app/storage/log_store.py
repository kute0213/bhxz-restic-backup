"""DuckDB 结构化日志：单写线程 + 批量入库，查询统一走同一连接。"""

from __future__ import annotations

import csv
import json
import queue
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app import settings

try:  # 允许在未安装 duckdb 的环境里给出明确错误
    import duckdb
except Exception:  # pragma: no cover
    duckdb = None  # type: ignore[assignment]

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


class LogStore:
    def __init__(self, path: Path | str | None = None, retention_days: int = 180, level: str = "INFO") -> None:
        self.path = Path(path or settings.DUCKDB_FILE)
        self.retention_days = retention_days
        self.min_level = level.upper()
        self._queue: queue.Queue = queue.Queue(maxsize=20000)
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._conn = None
        self.dropped = 0

    # ------------------------------------------------------------ 生命周期

    def start(self) -> None:
        if duckdb is None:
            raise RuntimeError("缺少 duckdb 依赖，请执行 pip install -r requirements.txt")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(str(self.path))
        with self._lock:
            self._conn.execute(SCHEMA)
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_ts ON logs(ts)")
        self._thread = threading.Thread(target=self._writer_loop, name="log-writer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    # ------------------------------------------------------------ 写入

    def log(
        self,
        level: str,
        module: str,
        event: str,
        message: str,
        task_id: str | None = None,
        run_id: int | None = None,
        extra: dict | None = None,
    ) -> None:
        row = (
            datetime.now(),
            level.upper(),
            module,
            task_id,
            run_id,
            event,
            message,
            json.dumps(extra, ensure_ascii=False, default=str) if extra else None,
        )
        try:
            self._queue.put_nowait(row)
        except queue.Full:
            self.dropped += 1

    def info(self, module: str, event: str, message: str, **kwargs: Any) -> None:
        self.log("INFO", module, event, message, **kwargs)

    def warn(self, module: str, event: str, message: str, **kwargs: Any) -> None:
        self.log("WARN", module, event, message, **kwargs)

    def error(self, module: str, event: str, message: str, **kwargs: Any) -> None:
        self.log("ERROR", module, event, message, **kwargs)

    def _writer_loop(self) -> None:
        batch: list[tuple] = []
        while not self._stop.is_set() or not self._queue.empty():
            try:
                batch.append(self._queue.get(timeout=0.4))
            except queue.Empty:
                pass
            while len(batch) < 500:
                try:
                    batch.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            if batch:
                self._write_batch(batch)
                batch = []
        if batch:
            self._write_batch(batch)

    def _write_batch(self, rows: list[tuple]) -> None:
        if self._conn is None:
            return
        with self._lock:
            try:
                self._conn.executemany(f"INSERT INTO logs ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            except Exception:
                # 日志写入失败不能影响主流程，丢弃并计数
                self.dropped += len(rows)

    def flush(self, timeout: float = 2.0) -> None:
        """等待队列排空，供测试与进程退出前调用。"""
        deadline = datetime.now().timestamp() + timeout
        while self._queue.qsize() > 0 and datetime.now().timestamp() < deadline:
            threading.Event().wait(0.05)

    # ------------------------------------------------------------ 查询

    def _build_where(
        self,
        level: str | None,
        task_id: str | None,
        run_id: int | None,
        event: str | None,
        keyword: str | None,
        from_ts: str | None,
        to_ts: str | None,
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if level:
            clauses.append("level = ?")
            params.append(level.upper())
        if task_id:
            clauses.append("task_id = ?")
            params.append(task_id)
        if run_id:
            clauses.append("run_id = ?")
            params.append(run_id)
        if event:
            clauses.append("event = ?")
            params.append(event)
        if keyword:
            clauses.append("(message ILIKE ? OR event ILIKE ?)")
            params.extend([f"%{keyword}%", f"%{keyword}%"])
        if from_ts:
            clauses.append("ts >= ?")
            params.append(from_ts)
        if to_ts:
            clauses.append("ts <= ?")
            params.append(to_ts)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where, params

    def query(
        self,
        level: str | None = None,
        task_id: str | None = None,
        run_id: int | None = None,
        event: str | None = None,
        keyword: str | None = None,
        from_ts: str | None = None,
        to_ts: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        if self._conn is None:
            return []
        where, params = self._build_where(level, task_id, run_id, event, keyword, from_ts, to_ts)
        sql = f"SELECT {COLUMNS} FROM logs {where} ORDER BY ts DESC LIMIT ? OFFSET ?"
        with self._lock:
            try:
                rows = self._conn.execute(sql, (*params, int(limit), int(offset))).fetchall()
            except Exception:
                return []
        result = []
        for row in rows:
            item = dict(zip(COLUMNS.split(", "), row))
            item["ts"] = item["ts"].isoformat(timespec="seconds") if item["ts"] else None
            if item.get("extra"):
                try:
                    item["extra"] = json.loads(item["extra"])
                except Exception:
                    pass
            result.append(item)
        return result

    def count(
        self,
        level: str | None = None,
        task_id: str | None = None,
        run_id: int | None = None,
        event: str | None = None,
        keyword: str | None = None,
        from_ts: str | None = None,
        to_ts: str | None = None,
    ) -> int:
        if self._conn is None:
            return 0
        where, params = self._build_where(level, task_id, run_id, event, keyword, from_ts, to_ts)
        with self._lock:
            try:
                row = self._conn.execute(f"SELECT COUNT(*) FROM logs {where}", params).fetchone()
            except Exception:
                return 0
        return int(row[0]) if row else 0

    def export_csv(self, path: Path, **filters: Any) -> int:
        rows = self.query(limit=100000, **filters)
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

    def purge_old(self) -> int:
        if self._conn is None:
            return 0
        threshold = datetime.now() - timedelta(days=self.retention_days)
        with self._lock:
            try:
                self._conn.execute("DELETE FROM logs WHERE ts < ?", (threshold,))
            except Exception:
                return 0
        return 1
