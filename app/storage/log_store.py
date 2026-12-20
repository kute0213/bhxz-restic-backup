"""日志存储门面：业务代码继续使用 `services.log_store`，实际全部委托给
`app.observability`（统一级别、时间、格式、队列与落点）。

本文件只保留两种职责：
  1. 把旧签名（module/event/message/task_id/run_id/extra）翻译成新日志记录；
  2. 把查询/导出/清理转发给 DuckDB 落点。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app import settings
from app.observability import LogLevel, configure, get_logger, get_manager, shutdown
from app.observability.sinks import DuckDBSink

FILTER_KEYS = ("level", "task_id", "run_id", "event", "keyword", "from_ts", "to_ts", "before_ts")


class LogStore:
    def __init__(self, path: Path | str | None = None, retention_days: int = 180, level: str = "INFO") -> None:
        self.path = Path(path or settings.DUCKDB_FILE)
        self.retention_days = retention_days
        self.min_level = LogLevel.parse(level).label

    # ------------------------------------------------------------ 生命周期

    def start(self, console: bool | None = None) -> None:
        """启动日志管理器。

        console=False 用于交互式控制台：只写文件与 DuckDB，避免异步日志插进提示符。
        """
        manager = configure(
            min_level=self.min_level,
            db_path=self.path,
            console=settings.LOG_TO_CONSOLE if console is None else console,
            log_file=self.path.with_name(settings.LOG_FILE.name),
        )
        manager.start()

    def stop(self) -> None:
        shutdown()

    def enable_console(self) -> bool:
        """确保控制台落点存在（CLI 命令输出即日志，必须能看到）。"""
        from app.observability import enable_console

        return enable_console()

    def flush(self, timeout: float = 2.0) -> None:
        get_manager().flush(timeout)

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
        get_logger(module, task_id=task_id, run_id=run_id).log(level, event, message, extra=extra)

    def info(self, module: str, event: str, message: str, **kwargs: Any) -> None:
        self.log("INFO", module, event, message, **kwargs)

    def warn(self, module: str, event: str, message: str, **kwargs: Any) -> None:
        self.log("WARN", module, event, message, **kwargs)

    def error(self, module: str, event: str, message: str, **kwargs: Any) -> None:
        self.log("ERROR", module, event, message, **kwargs)

    # ------------------------------------------------------------ 状态

    @property
    def dropped(self) -> int:
        return get_manager().dropped

    @property
    def db_error(self) -> str | None:
        """DuckDB 落点最近一次错误（供面板提示“为什么没有日志”）。"""
        return get_manager().error

    @property
    def ready(self) -> bool:
        sink = self._sink()
        return bool(sink and sink.ready)

    def _sink(self) -> DuckDBSink | None:
        return get_manager().duckdb

    # ------------------------------------------------------------ 查询

    @staticmethod
    def _filters(filters: dict) -> dict:
        return {key: value for key, value in filters.items() if key in FILTER_KEYS and value not in (None, "")}

    def query(self, limit: int = 100, offset: int = 0, **filters: Any) -> list[dict]:
        sink = self._sink()
        if sink is None:
            return []
        return sink.query(self._filters(filters), limit=limit, offset=offset)

    def count(self, **filters: Any) -> int:
        sink = self._sink()
        if sink is None:
            return 0
        return sink.count(self._filters(filters))

    def export_csv(self, path: Path, **filters: Any) -> int:
        sink = self._sink()
        if sink is None:
            return 0
        return sink.export_csv(path, self._filters(filters))

    def purge_old(self) -> int:
        sink = self._sink()
        if sink is None:
            return 0
        return sink.purge(self.retention_days)

    # ------------------------------------------------------------ 兼容旧调用

    def tail(self, run_id: int | None = None, limit: int = 200) -> list[dict]:
        rows = self.query(run_id=run_id, limit=limit)
        return list(reversed(rows))


def normalize_ts(value: str | None) -> datetime | None:
    """把面板/接口传入的时间统一解析为本地 naive datetime。

    支持 `2026-12-20`、`2026-12-20T20:00`、`2026-12-20T20:00:00+08:00`。
    解析失败返回 None，由调用方决定是否报错。
    """
    text = str(value or "").strip()
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed
