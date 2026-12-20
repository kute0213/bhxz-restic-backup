"""日志格式化：控制台文本、文件 JSON，全部基于 LogRecord。"""

from __future__ import annotations

import json

from app.observability.record import LogRecord, format_ts


class TextFormatter:
    """单行文本：`[2026-12-21 00:39:49] [INFO] [config] [config.reloaded] 配置已重载`。"""

    def format(self, record: LogRecord) -> str:
        head = f"[{format_ts(record.ts)}] [{record.level.label}] [{record.module}] [{record.event}]"
        if record.run_id:
            head += f" [run#{record.run_id}]"
        return f"{head} {record.message}"

    def format_many(self, records: list[LogRecord]) -> str:
        return "\n".join(self.format(record) for record in records) + "\n"


class JsonFormatter:
    """单行 JSON，便于日志采集与检索。"""

    def format(self, record: LogRecord) -> str:
        payload = record.to_dict()
        payload["ts"] = format_ts(record.ts)
        return json.dumps(payload, ensure_ascii=False, default=str)

    def format_many(self, records: list[LogRecord]) -> str:
        return "\n".join(self.format(record) for record in records) + "\n"
