"""系统接口：环境信息、健康检查、磁盘、热重载、审计。"""

from __future__ import annotations

import os
import shutil

from flask import Blueprint

from app import bootstrap, settings
from app.api.common import login_required, ok, pagination, services
from app.api.serialize import run_dict
from app.storage import dao

bp = Blueprint("system_api", __name__, url_prefix="/api/system")


@bp.get("/info")
@login_required
def info():
    svc = services()
    if not svc.environment:
        svc.environment = bootstrap.environment(svc.app_config["restic"].get("executable", "restic"))
    tasks = svc.task_service.list_tasks()
    env = dict(svc.environment)
    env.update(
        {
            "task_count": len(tasks),
            "enabled_count": sum(1 for task in tasks if task["enabled"]),
            "running_count": len(dao.active_runs()),
            "failed_24h": len([run for run in dao.list_runs(status="failed", limit=200)]),
            "scheduler": svc.scheduler_service.state(),
            "config_errors": svc.task_service.errors,
            "log_dropped": svc.log_store.dropped,
        }
    )
    usage = shutil.disk_usage(str(settings.DATA_DIR))
    env["data_usage"] = {"free_bytes": usage.free, "total_bytes": usage.total}
    return ok(env)


@bp.get("/health")
@login_required
def health():
    svc = services()
    items = []
    for task in svc.task_service.list_tasks():
        repo = task["repository_effective"]
        exists = os.path.exists(os.path.join(repo, "config"))
        free_bytes, total_bytes = _disk(repo)
        percent = (free_bytes / total_bytes * 100) if total_bytes else None
        last = dao.last_run(task["id"])
        items.append(
            {
                "task_id": task["id"],
                "name": task["name"],
                "enabled": task["enabled"],
                "repository": repo,
                "repo_ready": exists,
                "disk_free_percent": round(percent, 1) if percent is not None else None,
                "disk_free_bytes": free_bytes,
                "last_run": run_dict(last, svc) if last else None,
            }
        )
    return ok({"tasks": items, "scheduler": svc.scheduler_service.state()})


@bp.get("/disk")
@login_required
def disk():
    svc = services()
    result = []
    seen: set[str] = set()
    for task in svc.task_service.list_tasks():
        repo = task["repository_effective"]
        free_bytes, total_bytes = _disk(repo)
        key = os.path.splitdrive(repo)[0] or repo
        if key in seen:
            continue
        seen.add(key)
        result.append(
            {
                "path": repo,
                "free_bytes": free_bytes,
                "total_bytes": total_bytes,
                "free_percent": round(free_bytes / total_bytes * 100, 1) if total_bytes else None,
            }
        )
    return ok(result)


@bp.post("/reload")
@login_required
def reload_configs():
    result = services().reload_all(force=True)
    return ok(result)


@bp.get("/scheduler")
@login_required
def scheduler_state():
    svc = services()
    return ok(
        {
            "state": svc.scheduler_service.state(),
            "next_runs": svc.scheduler_service.all_next_runs(),
        }
    )


@bp.get("/audit")
@login_required
def audit_logs():
    page, page_size = pagination(100)
    rows = dao.list_audit(limit=page_size, offset=(page - 1) * page_size)
    return ok(rows, {"page": page, "page_size": page_size})


def _disk(path: str) -> tuple[int, int]:
    probe = path
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        usage = shutil.disk_usage(probe)
        return int(usage.free), int(usage.total)
    except OSError:
        return 0, 0
