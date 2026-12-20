"""任务接口：CRUD、启停、立即备份、清理、仓库操作。"""

from __future__ import annotations

from flask import Blueprint, request

from app.api.common import ApiError, audit, body, login_required, ok, pagination, services
from app.api.serialize import task_dict
from app.core import repository
from app.storage import dao

bp = Blueprint("tasks_api", __name__, url_prefix="/api/tasks")


@bp.get("")
@login_required
def list_tasks():
    svc = services()
    all_tasks = svc.task_service.list_tasks()
    total = len(all_tasks)
    page, page_size = pagination(default_size=20)
    paged = bool(request.args.get("page") or request.args.get("page_size"))
    selected = all_tasks[(page - 1) * page_size : page * page_size] if paged else all_tasks
    items = [task_dict(task, svc) for task in selected]
    return ok(
        items,
        {
            "total": total,
            "page": page,
            "page_size": page_size,
            "config_errors": svc.task_service.errors,
        },
    )


@bp.post("")
@login_required
def create_task():
    svc = services()
    task = svc.task_service.save(body())
    audit("task.create", task["id"], {"repository": task["repository_effective"]})
    return ok(task_dict(task, svc), status=201)


@bp.post("/validate")
@login_required
def validate_task():
    data = body()
    task = services().task_service.validate(data, data.get("id"))
    return ok(
        {
            "repository_effective": task["repository_effective"],
            "password_file_effective": task["password_file_effective"],
            "repository_mode": task["repository_mode"],
        }
    )


@bp.get("/<task_id>")
@login_required
def get_task(task_id: str):
    svc = services()
    return ok(task_dict(svc.task_service.get(task_id), svc))


@bp.put("/<task_id>")
@login_required
def update_task(task_id: str):
    svc = services()
    task = svc.task_service.save(body(), task_id)
    audit("task.update", task_id)
    return ok(task_dict(task, svc))


@bp.patch("/<task_id>/enabled")
@login_required
def toggle_task(task_id: str):
    svc = services()
    enabled = bool(body().get("enabled"))
    task = svc.task_service.set_enabled(task_id, enabled)
    audit("task.enabled" if enabled else "task.disabled", task_id)
    return ok(task_dict(task, svc))


@bp.delete("/<task_id>")
@login_required
def delete_task(task_id: str):
    if request.args.get("confirm") != task_id:
        raise ApiError("FORBIDDEN", "删除任务需要 confirm 参数与任务 id 一致", 403)
    services().task_service.delete(task_id)
    audit("task.delete", task_id)
    return ok({"deleted": task_id})


@bp.post("/<task_id>/backup")
@login_required
def run_backup(task_id: str):
    svc = services()
    run_id = svc.backup_service.start(task_id, trigger="manual", full=None)
    audit("task.backup", task_id, {"run_id": run_id})
    return ok({"run_id": run_id, "task_id": task_id})


@bp.post("/<task_id>/full-backup")
@login_required
def run_full_backup(task_id: str):
    svc = services()
    run_id = svc.backup_service.start(task_id, trigger="manual", full=True)
    audit("task.full_backup", task_id, {"run_id": run_id})
    return ok({"run_id": run_id, "task_id": task_id})


@bp.post("/<task_id>/forget")
@login_required
def run_forget(task_id: str):
    svc = services()
    data = body()
    prune = data.get("prune")
    if prune is not None:
        prune = bool(prune)
    rule_id = str(data.get("rule_id") or "").strip() or None
    run_id = svc.retention_service.start(task_id, trigger="manual", prune=prune, rule_id=rule_id)
    audit("task.forget", task_id, {"run_id": run_id, "prune": prune, "rule_id": rule_id})
    return ok({"run_id": run_id, "task_id": task_id})


@bp.post("/<task_id>/repo/init")
@login_required
def init_repo(task_id: str):
    svc = services()
    task = svc.task_service.get(task_id)
    ctx = svc.restic_context(task)
    if repository.repo_exists(ctx):
        raise ApiError("CONFLICT", "仓库已存在，无需初始化", 409)
    result = repository.init_repo(ctx)
    if result.exit_code != 0:
        from app.core import errors

        raise ApiError("RESTIC_FAIL", errors.summarize_stderr(result.stderr) or "初始化失败", 500)
    audit("repo.init", task_id, {"repository": ctx.repository})
    return ok({"repository": ctx.repository, "initialized": True})


@bp.post("/<task_id>/repo/unlock")
@login_required
def unlock_repo(task_id: str):
    if (body().get("confirm_task_id") or request.args.get("confirm")) != task_id:
        raise ApiError("FORBIDDEN", "解锁仓库需要二次确认任务 id", 403)
    svc = services()
    task = svc.task_service.get(task_id)
    ctx = svc.restic_context(task)
    result = repository.unlock(ctx)
    if result.exit_code != 0:
        from app.core import errors

        raise ApiError("RESTIC_FAIL", errors.summarize_stderr(result.stderr) or "解锁失败", 500)
    audit("repo.unlock", task_id)
    return ok({"unlocked": True})


@bp.delete("/<task_id>/repo")
@login_required
def delete_repo(task_id: str):
    import shutil

    data = body()
    if data.get("confirm_task_id") != task_id:
        raise ApiError("FORBIDDEN", "删除仓库需要 confirm_task_id 与任务 id 一致", 403)
    svc = services()
    task = svc.task_service.get(task_id)
    target = task["repository_effective"]
    if not svc.app_config["paths"]["backup_root"].rstrip("/\\") in target.rstrip("/\\") and task["repository_mode"] == "default":
        raise ApiError("FORBIDDEN", "仓库路径异常，拒绝删除", 403)
    shutil.rmtree(target, ignore_errors=True)
    dao.add_audit("admin", "repo.delete", task_id, {"repository": target})
    return ok({"deleted": target})
