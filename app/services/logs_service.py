"""日志查询服务：过滤参数校验、分页、级别统计与导出。

接口层只做路由，所有日志语义（级别合法值、时间解析、分页上限）都在这里。
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from app import settings
from app.observability import LogLevel
from app.storage.log_store import normalize_ts

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services

DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 500
LEVELS = LogLevel.names()


class LogsError(ValueError):
    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field


class LogsService:
    def __init__(self, services: "Services") -> None:
        self.services = services

    # ------------------------------------------------------------ 参数

    @staticmethod
    def _text(args: Any, key: str, *, max_len: int = 200) -> str | None:
        value = str(args.get(key) or "").strip()
        if not value:
            return None
        return value[:max_len]

    def filters(self, args: Any) -> dict:
        level = str(args.get("level") or "").strip().upper()
        if level and level not in LEVELS:
            raise LogsError(f"级别只能是 {' / '.join(LEVELS)}", "level")

        run_raw = str(args.get("run_id") or "").strip()
        if run_raw and not run_raw.isdigit():
            raise LogsError("运行 ID 必须是数字", "run_id")

        from_raw = args.get("from") or args.get("from_ts")
        to_raw = args.get("to") or args.get("to_ts")
        before_raw = args.get("before") or args.get("before_ts")
        from_ts = normalize_ts(from_raw)
        to_ts = normalize_ts(to_raw)
        before_ts = normalize_ts(before_raw)
        if from_raw and from_ts is None:
            raise LogsError("开始时间格式不正确（例：2026-12-20T20:00）", "from")
        if to_raw and to_ts is None:
            raise LogsError("结束时间格式不正确（例：2026-12-20T21:00）", "to")
        if before_raw and before_ts is None:
            raise LogsError("before 时间格式不正确（例：2026-12-20T20:00）", "before")
        if from_ts and to_ts and from_ts > to_ts:
            raise LogsError("开始时间不能晚于结束时间", "from")

        return {
            "level": level or None,
            "task_id": self._text(args, "task_id", max_len=40),
            "run_id": int(run_raw) if run_raw else None,
            "event": self._text(args, "event"),
            "keyword": self._text(args, "q", max_len=200),
            "from_ts": from_ts,
            "to_ts": to_ts,
            "before_ts": before_ts,
        }

    @staticmethod
    def _paging(args: Any) -> tuple[int, int]:
        def _int(key: str, default: int) -> int:
            raw = str(args.get(key) or "").strip()
            return int(raw) if raw.isdigit() else default

        page = max(1, _int("page", 1))
        size = min(MAX_PAGE_SIZE, max(1, _int("page_size", DEFAULT_PAGE_SIZE)))
        return page, size

    # ------------------------------------------------------------ 查询

    def facets(self, filters: dict) -> dict[str, int]:
        store = self.services.log_store
        base = {key: value for key, value in filters.items() if key != "level"}
        return {level: store.count(level=level, **base) for level in LEVELS}

    def list(self, args: Any) -> dict:
        filters = self.filters(args)
        page, page_size = self._paging(args)
        store = self.services.log_store
        rows = store.query(limit=page_size, offset=(page - 1) * page_size, **filters)
        total = store.count(**filters)
        return {
            "rows": rows,
            "page": page,
            "page_size": page_size,
            "total": total,
            "facets": self.facets(filters),
            "db_error": store.db_error,
            "dropped": store.dropped,
        }

    def tail(self, args: Any, limit: int = 200) -> list[dict]:
        filters = self.filters(args)
        return list(reversed(self.services.log_store.query(limit=limit, **filters)))

    def older(self, args: Any, limit: int = DEFAULT_PAGE_SIZE) -> dict:
        """向上分段加载：返回早于 `before` 的一页日志（时间倒序）。"""
        filters = self.filters(args)
        if filters.get("before_ts") is None:
            raise LogsError("向上加载需要 before 时间参数", "before")
        size = min(MAX_PAGE_SIZE, max(1, int(limit)))
        rows = self.services.log_store.query(limit=size, **filters)
        return {"rows": rows, "has_more": len(rows) >= size}

    def export(self, args: Any) -> dict:
        filters = self.filters(args)
        name = f"logs-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
        path = settings.EXPORTS_DIR / name
        rows = self.services.log_store.export_csv(path, **filters)
        if not path.exists():
            raise LogsError("导出失败，请检查 data/exports 目录权限")
        return {"file": name, "rows": rows, "url": f"/api/logs/download/{name}"}
