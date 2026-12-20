"""可观测性模块：统一日志级别、时间、格式、落点与查询。

外部只应使用这里的入口：
    from app.observability import configure, get_logger, shutdown
"""

from app.observability.context import LogContext
from app.observability.formatters import JsonFormatter, TextFormatter
from app.observability.levels import LogLevel
from app.observability.logger import Logger, get_logger
from app.observability.manager import (
    LoggingManager,
    configure,
    enable_console,
    get_manager,
    set_console_hook,
    shutdown,
)
from app.observability.record import TIME_FORMAT, LogRecord, format_ts, now
from app.observability.sinks import ConsoleSink, DuckDBSink, FileSink, Sink

__all__ = [
    "ConsoleSink",
    "DuckDBSink",
    "FileSink",
    "JsonFormatter",
    "LogContext",
    "LogLevel",
    "LogRecord",
    "Logger",
    "LoggingManager",
    "Sink",
    "TIME_FORMAT",
    "TextFormatter",
    "configure",
    "enable_console",
    "format_ts",
    "get_logger",
    "get_manager",
    "now",
    "set_console_hook",
    "shutdown",
]
