"""日志接口：只做路由与响应封装，语义在 LogsService。"""

from __future__ import annotations

from flask import Blueprint, request, send_from_directory

from app import settings
from app.api.common import ApiError, login_required, ok, services
from app.services.logs_service import LogsError

bp = Blueprint("logs_api", __name__, url_prefix="/api/logs")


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


@bp.get("/tail")
@login_required
def tail_logs():
    try:
        rows = services().logs_service.tail(request.args)
    except LogsError as exc:
        raise _fail(exc) from None
    return ok(rows, {"total": len(rows)})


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
