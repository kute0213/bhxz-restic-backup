"""日志记录：唯一的字段结构与时间格式来源。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.observability.levels import LogLevel

# 面板与导出统一使用的时间格式（本地时间，无时区后缀）
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def now() -> datetime:
    """日志时间统一取本地时间，全系统只在这里产生时间戳。"""
    return datetime.now()


def format_ts(value: datetime | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime(TIME_FORMAT)
    return str(value).replace("T", " ")[:19]


@dataclass(frozen=True)
class LogRecord:
    """一条日志：级别、时间、模块、事件、正文与上下文全部显式。"""

    ts: datetime
    level: LogLevel
    module: str
    event: str
    message: str
    task_id: str | None = None
    run_id: int | None = None
    extra: dict[str, Any] | None = None

    def to_row(self) -> tuple:
        """DuckDB 行：与 app/storage 中的 logs 表列顺序一致。"""
        return (
            self.ts,
            self.level.label,
            self.module,
            self.task_id,
            self.run_id,
            self.event,
            self.message,
            json.dumps(self.extra, ensure_ascii=False, default=str) if self.extra else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": format_ts(self.ts),
            "level": self.level.label,
            "module": self.module,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "event": self.event,
            "message": self.message,
            "extra": self.extra,
        }
