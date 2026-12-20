"""日志接口：查询、导出、尾随。"""

from __future__ import annotations

from flask import Blueprint, request, send_from_directory

from app.api.common import ApiError, login_required, ok, pagination, services
from app import settings
from app.utils.timeutil import now_iso

bp = Blueprint("logs_api", __name__, url_prefix="/api/logs")


def _filters() -> dict:
    return {
        "level": request.args.get("level") or None,
        "task_id": request.args.get("task_id") or None,
        "run_id": int(request.args["run_id"]) if request.args.get("run_id", "").isdigit() else None,
        "event": request.args.get("event") or None,
        "keyword": request.args.get("q") or None,
        "from_ts": request.args.get("from") or None,
        "to_ts": request.args.get("to") or None,
    }


@bp.get("")
@login_required
def query_logs():
    page, page_size = pagination(100)
    filters = _filters()
    store = services().log_store
    rows = store.query(limit=page_size, offset=(page - 1) * page_size, **filters)
    total = store.count(**filters)
    return ok(rows, {"page": page, "page_size": page_size, "total": total})


@bp.get("/tail")
@login_required
def tail_logs():
    run_id = request.args.get("run_id")
    filters = {"run_id": int(run_id) if run_id and run_id.isdigit() else None}
    rows = services().log_store.query(limit=200, **filters)
    return ok(list(reversed(rows)))


@bp.get("/export")
@login_required
def export_logs():
    store = services().log_store
    name = f"logs-{now_iso().replace(':', '').replace('+', '_')}.csv"
    path = settings.EXPORTS_DIR / name
    count = store.export_csv(path, **_filters())
    return ok({"file": name, "rows": count, "url": f"/api/logs/download/{name}"})


@bp.get("/download/<path:name>")
@login_required
def download(name: str):
    target = (settings.EXPORTS_DIR / name).resolve()
    if not str(target).startswith(str(settings.EXPORTS_DIR.resolve())) or not target.exists():
        raise ApiError("NOT_FOUND", "文件不存在", 404)
    return send_from_directory(str(settings.EXPORTS_DIR), name, as_attachment=True)
