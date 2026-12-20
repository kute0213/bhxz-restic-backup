"""日志级别：统一解析、比较与显示。

所有模块只允许通过 `LogLevel.parse()` 处理外来级别字符串，避免各处自行
`upper()` / 别名判断导致级别不一致。
"""

from __future__ import annotations

from enum import IntEnum


class LogLevel(IntEnum):
    DEBUG = 10
    INFO = 20
    WARN = 30
    ERROR = 40

    @classmethod
    def parse(cls, value: object) -> "LogLevel":
        if isinstance(value, LogLevel):
            return value
        text = str(value or "").strip().upper()
        text = _ALIASES.get(text, text)
        try:
            return cls[text]
        except KeyError:
            return cls.INFO

    @classmethod
    def names(cls) -> tuple[str, ...]:
        return tuple(level.name for level in cls)

    @property
    def label(self) -> str:
        return self.name


# 常见别名统一归并，避免 WARNING / ERR 之类混入数据库
_ALIASES = {
    "WARNING": "WARN",
    "ERR": "ERROR",
    "CRITICAL": "ERROR",
    "FATAL": "ERROR",
    "TRACE": "DEBUG",
}
