"""日志接口：查询、向上分段加载、SSE 实时推送与导出。

语义在 LogsService，本文件只做路由、事件流编码与响应封装。
"""

from __future__ import annotations

import json
import queue

from flask import Blueprint, Response, request, send_from_directory, stream_with_context

from app import settings
from app.api.common import ApiError, login_required, ok, services
from app.observability.manager import get_manager
from app.observability.record import format_ts
from app.services.logs_service import LogsError

bp = Blueprint("logs_api", __name__, url_prefix="/api/logs")

HEARTBEAT_SECONDS = 15


def _fail(exc: LogsError) -> ApiError:
    return ApiError("VALIDATION_FAILED", exc.message, 422, exc.field)


@bp.get("")
@login_required
def query_logs():
    try:
        result = services().logs_service.list(request.args)
    except LogsError as exc:
        raise _fail(exc) from None
    return ok(
        result["rows"],
        {
            "page": result["page"],
            "page_size": result["page_size"],
            "total": result["total"],
            "facets": result["facets"],
            "db_error": result["db_error"],
            "dropped": result["dropped"],
        },
    )


@bp.get("/older")
@login_required
def older_logs():
    """滚动到顶部时向上加载更早的日志（before=当前第一条时间）。"""
    try:
        size = int(request.args.get("page_size") or 100)
    except (TypeError, ValueError):
        size = 100
    try:
        result = services().logs_service.older(request.args, limit=size)
    except LogsError as exc:
        raise _fail(exc) from None
    return ok(result["rows"], {"has_more": result["has_more"]})


@bp.get("/tail")
@login_required
def tail_logs():
    try:
        rows = services().logs_service.tail(request.args)
    except LogsError as exc:
        raise _fail(exc) from None
    return ok(rows, {"total": len(rows)})


@bp.get("/stream")
@login_required
def stream_logs():
    """SSE：首帧下发最近 100 条，随后逐条推送新日志。"""
    svc = services()
    try:
        filters = svc.logs_service.filters(request.args)
    except LogsError as exc:
        raise _fail(exc) from None

    store = svc.log_store
    manager = get_manager()

    def generate():
        backlog = list(reversed(store.query(limit=100, **filters)))
        payload = {
            "rows": backlog,
            "total": store.count(**filters),
            "facets": svc.logs_service.facets(filters),
            "db_error": store.db_error,
        }
        yield f"event: backlog\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

        subscriber = manager.subscribe()
        try:
            while True:
                try:
                    row = subscriber.get(timeout=HEARTBEAT_SECONDS)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                if not _matches(row, filters):
                    continue
                yield f"event: log\ndata: {json.dumps(row, ensure_ascii=False)}\n\n"
        except GeneratorExit:
            return
        finally:
            manager.unsubscribe(subscriber)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _matches(row: dict, filters: dict) -> bool:
    """实时日志在服务端按同一套过滤条件筛选，减少前端无效渲染。"""
    if filters.get("level") and str(row.get("level") or "").upper() != filters["level"]:
        return False
    if filters.get("task_id") and row.get("task_id") != filters["task_id"]:
        return False
    if filters.get("run_id"):
        try:
            if int(row.get("run_id") or 0) != int(filters["run_id"]):
                return False
        except (TypeError, ValueError):
            return False
    if filters.get("event") and row.get("event") != filters["event"]:
        return False
    keyword = (filters.get("keyword") or "").lower()
    if keyword:
        message = str(row.get("message") or "").lower()
        event = str(row.get("event") or "").lower()
        if keyword not in message and keyword not in event:
            return False
    ts = str(row.get("ts") or "")
    if filters.get("from_ts") and ts < format_ts(filters["from_ts"]):
        return False
    if filters.get("to_ts") and ts > format_ts(filters["to_ts"]):
        return False
    return True


@bp.get("/export")
@login_required
def export_logs():
    try:
        result = services().logs_service.export(request.args)
    except LogsError as exc:
        raise _fail(exc) from None
    return ok(result)


@bp.get("/download/<path:name>")
@login_required
def download(name: str):
    target = (settings.EXPORTS_DIR / name).resolve()
    if not str(target).startswith(str(settings.EXPORTS_DIR.resolve())) or not target.exists():
        raise ApiError("NOT_FOUND", "文件不存在", 404)
    return send_from_directory(str(settings.EXPORTS_DIR), name, as_attachment=True)
