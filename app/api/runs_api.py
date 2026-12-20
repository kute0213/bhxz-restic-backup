"""运行记录接口。"""

from __future__ import annotations

from flask import Blueprint, request

from app.api.common import ApiError, audit, login_required, ok, pagination, services
from app.api.serialize import run_dict
from app.storage import dao

bp = Blueprint("runs_api", __name__, url_prefix="/api/runs")


@bp.get("")
@login_required
def list_runs():
    page, page_size = pagination()
    filters = {
        "task_id": request.args.get("task_id") or None,
        "kind": request.args.get("kind") or None,
        "status": request.args.get("status") or None,
        "from_ts": request.args.get("from") or None,
        "to_ts": request.args.get("to") or None,
    }
    rows = dao.list_runs(limit=page_size, offset=(page - 1) * page_size, **filters)
    svc = services()
    total = dao.count_runs(task_id=filters["task_id"], status=filters["status"])
    return ok([run_dict(row, svc) for row in rows], {"page": page, "page_size": page_size, "total": total})


@bp.get("/active")
@login_required
def active_runs():
    svc = services()
    return ok([run_dict(row, svc) for row in dao.active_runs()])


@bp.get("/<int:run_id>")
@login_required
def get_run(run_id: int):
    run = dao.get_run(run_id)
    if not run:
        raise ApiError("NOT_FOUND", "运行记录不存在", 404)
    return ok(run_dict(run, services()))


@bp.post("/<int:run_id>/cancel")
@login_required
def cancel_run(run_id: int):
    run = dao.get_run(run_id)
    if not run:
        raise ApiError("NOT_FOUND", "运行记录不存在", 404)
    if run["status"] not in ("queued", "running"):
        raise ApiError("CONFLICT", "该运行已结束，无法取消", 409)
    canceled = services().cancel(run_id)
    audit("run.cancel", str(run_id))
    return ok({"canceled": canceled})
