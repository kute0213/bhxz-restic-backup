"""恢复接口：恢复到指定/临时目录，恢复演练。"""

from __future__ import annotations

from flask import Blueprint

from app.api.common import ApiError, audit, body, login_required, ok, services
from app.api.serialize import run_dict
from app.storage import dao

bp = Blueprint("restore_api", __name__, url_prefix="/api/tasks")


@bp.post("/<task_id>/restore")
@login_required
def restore(task_id: str):
    data = body()
    if data.get("confirm_task_id") != task_id:
        raise ApiError("FORBIDDEN", "恢复需要 confirm_task_id 与任务 id 一致", 403)
    snapshot_id = str(data.get("snapshot_id") or "").strip()
    if not snapshot_id:
        raise ApiError("BAD_REQUEST", "必须指定 snapshot_id（可用 latest）", 400, "snapshot_id")
    include_paths = data.get("include_paths") or []
    if not isinstance(include_paths, list):
        raise ApiError("BAD_REQUEST", "include_paths 必须是数组", 400, "include_paths")

    svc = services()
    result = svc.restore_service.start(
        task_id,
        snapshot_id,
        target_dir=(str(data.get("target_dir")).strip() if data.get("target_dir") else None),
        include_paths=[str(item) for item in include_paths],
        overwrite=str(data.get("overwrite") or "always"),
        cleanup_after=bool(data.get("cleanup_after")),
        strip_components=bool(data.get("strip_components", True)),
    )
    audit(
        "task.restore",
        task_id,
        {
            "snapshot": snapshot_id,
            "target": result["target_dir"],
            "strip_components": bool(data.get("strip_components", True)),
        },
    )
    return ok(result)


@bp.post("/<task_id>/restore-test")
@login_required
def restore_test(task_id: str):
    svc = services()
    run_id = svc.verify_service.start_restore_test(task_id, trigger="manual")
    audit("task.restore_test", task_id, {"run_id": run_id})
    return ok({"run_id": run_id, "task_id": task_id})


@bp.get("/<task_id>/restore/<int:run_id>")
@login_required
def restore_status(task_id: str, run_id: int):
    run = dao.get_run(run_id)
    if not run or run["task_id"] != task_id:
        raise ApiError("NOT_FOUND", "恢复记录不存在", 404)
    return ok(run_dict(run, services()))
