"""接口序列化：任务、运行记录、快照。"""

from __future__ import annotations

import json
import os

from app.storage import dao


def repo_exists(path: str) -> bool:
    try:
        return os.path.exists(os.path.join(path, "config"))
    except OSError:
        return False


def task_dict(task: dict, services, with_next: bool = True) -> dict:
    data = {
        "id": task["id"],
        "name": task["name"],
        "description": task.get("description", ""),
        "enabled": task["enabled"],
        "repository": task.get("repository"),
        "repository_effective": task["repository_effective"],
        "repository_mode": task["repository_mode"],
        "password_file": task.get("password_file"),
        "password_file_effective": task["password_file_effective"],
        "repo_exists": repo_exists(task["repository_effective"]),
        "source_paths": task["source_paths"],
        "exclude_patterns": task["exclude_patterns"],
        "tags": task["tags"],
        "host": task.get("host"),
        "host_effective": services.restic_context(task).host,
        "queue_timeout_minutes": task.get("queue_timeout_minutes"),
        "queue_timeout_effective": services.backup_service.queue_timeout_seconds(task) // 60,
        "backup": task.get("backup") or {},
        "schedules": task.get("schedules") or [],
        "retention": task.get("retention") or {"rules": []},
    }
    if with_next:
        data["next_runs"] = services.scheduler_service.next_runs(task["id"])
        last = dao.last_run(task["id"])
        data["last_run"] = run_dict(last, services) if last else None
    return data


def run_dict(run: dict | None, services) -> dict | None:
    if not run:
        return None
    data = dict(run)
    detail = data.get("detail")
    if isinstance(detail, str) and detail:
        try:
            data["detail"] = json.loads(detail)
        except json.JSONDecodeError:
            data["detail"] = None
    progress = services.progress_for(run["id"]) if hasattr(services, "progress_for") else None
    data["progress"] = progress or {
        "phase": run.get("status"),
        "percent_done": 1.0 if run.get("status") == "success" else 0.0,
    }
    return data


def snapshot_dict(row: dict) -> dict:
    return {
        "id": row.get("id") or row.get("snapshot_id"),
        "short_id": row.get("short_id"),
        "time": row.get("time"),
        "hostname": row.get("hostname"),
        "tags": row.get("tags") or [],
        "paths": row.get("paths") or [],
    }
