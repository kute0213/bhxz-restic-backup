"""日志上下文：模块/任务/运行 ID 的继承与派生。

使用不可变 Context，Logger.bind() 返回新实例，避免跨线程污染。
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class LogContext:
    module: str = "app"
    task_id: str | None = None
    run_id: int | None = None

    def bind(self, **changes) -> "LogContext":
        allowed = {key: value for key, value in changes.items() if key in self.__dataclass_fields__}
        if not allowed:
            return self
        return replace(self, **allowed)
