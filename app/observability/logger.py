"""Logger 门面：业务代码只用它写日志。

用法：
    logger = get_logger("backup").bind(task_id=task_id, run_id=run_id)
    logger.info("backup.start", "开始备份", extra={"sources": [...]})
    logger.warn("backup.busy", "任务已在运行")
"""

from __future__ import annotations

from typing import Any

from app.observability.context import LogContext
from app.observability.levels import LogLevel
from app.observability.manager import get_manager
from app.observability.record import LogRecord, now


class Logger:
    __slots__ = ("_context",)

    def __init__(self, module: str = "app", task_id: str | None = None, run_id: int | None = None) -> None:
        self._context = LogContext(module=module, task_id=task_id, run_id=run_id)

    # ------------------------------------------------------------ 派生

    def bind(self, module: str | None = None, task_id: str | None = None, run_id: int | None = None) -> "Logger":
        context = self._context.bind(module=module or self._context.module, task_id=task_id, run_id=run_id)
        logger = Logger()
        logger._context = context
        return logger

    def child(self, module: str) -> "Logger":
        return self.bind(module=f"{self._context.module}.{module}")

    @property
    def module(self) -> str:
        return self._context.module

    # ------------------------------------------------------------ 级别方法

    def debug(self, event: str, message: str, **kwargs: Any) -> None:
        self.log(LogLevel.DEBUG, event, message, **kwargs)

    def info(self, event: str, message: str, **kwargs: Any) -> None:
        self.log(LogLevel.INFO, event, message, **kwargs)

    def warn(self, event: str, message: str, **kwargs: Any) -> None:
        self.log(LogLevel.WARN, event, message, **kwargs)

    def error(self, event: str, message: str, **kwargs: Any) -> None:
        self.log(LogLevel.ERROR, event, message, **kwargs)

    def exception(self, event: str, message: str, **kwargs: Any) -> None:
        self.log(LogLevel.ERROR, event, message, **kwargs)

    def log(self, level: LogLevel | str, event: str, message: str, **kwargs: Any) -> None:
        record = LogRecord(
            ts=now(),
            level=LogLevel.parse(level),
            module=self._context.module,
            event=str(event),
            message=str(message),
            task_id=kwargs.pop("task_id", self._context.task_id),
            run_id=kwargs.pop("run_id", self._context.run_id),
            extra=kwargs.pop("extra", None) or (kwargs or None),
        )
        get_manager().emit(record)


def get_logger(module: str = "app", task_id: str | None = None, run_id: int | None = None) -> Logger:
    return Logger(module=module, task_id=task_id, run_id=run_id)
