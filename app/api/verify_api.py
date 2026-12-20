"""校验接口：check 触发与汇总。"""

from __future__ import annotations

from flask import Blueprint

from app.api.common import audit, body, login_required, ok, services

bp = Blueprint("verify_api", __name__, url_prefix="/api")


@bp.post("/tasks/<task_id>/check")
@login_required
def run_check(task_id: str):
    data = body()
    svc = services()
    task = svc.task_service.get(task_id)
    subset = data.get("read_data_subset")
    if subset is None:
        subset = task["verify"].get("read_data_subset") or None
    run_id = svc.verify_service.start_check(task_id, subset, trigger="manual")
    audit("task.check", task_id, {"run_id": run_id, "read_data_subset": subset})
    return ok({"run_id": run_id, "task_id": task_id, "read_data_subset": subset})


@bp.get("/verify/summary")
@login_required
def summary():
    return ok(services().verify_service.summary())
