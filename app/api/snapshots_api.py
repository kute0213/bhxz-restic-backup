"""快照接口：列表、刷新、详情、浏览、差异。"""

from __future__ import annotations

from flask import Blueprint, request

from app.api.common import ApiError, login_required, ok, pagination, services
from app.api.serialize import snapshot_dict
from app.core import repository
from app.storage import dao

bp = Blueprint("snapshots_api", __name__, url_prefix="/api/tasks")


@bp.get("/<task_id>/snapshots")
@login_required
def list_snapshots(task_id: str):
    svc = services()
    svc.task_service.get(task_id)
    page, page_size = pagination(default_size=50)
    paged = bool(request.args.get("page") or request.args.get("page_size"))
    total = dao.count_snapshots(task_id)
    rows = dao.list_snapshots(
        task_id, limit=page_size if paged else None, offset=(page - 1) * page_size
    )
    return ok(
        [snapshot_dict(row) for row in rows],
        {"total": total if paged else len(rows), "page": page, "page_size": page_size},
    )


@bp.post("/<task_id>/snapshots/refresh")
@login_required
def refresh_snapshots(task_id: str):
    svc = services()
    task = svc.task_service.get(task_id)
    ctx = svc.restic_context(task)
    if not repository.repo_exists(ctx):
        raise ApiError("CONFLICT", "仓库不存在，请先初始化", 409)
    snapshots = repository.snapshots(ctx)
    dao.replace_snapshots(
        task_id,
        [
            {
                "id": item.get("id"),
                "short_id": item.get("short_id"),
                "time": item.get("time"),
                "hostname": item.get("hostname"),
                "tags": item.get("tags") or [],
                "paths": item.get("paths") or [],
            }
            for item in snapshots
        ],
    )
    return ok([snapshot_dict(row) for row in dao.list_snapshots(task_id)])


@bp.get("/<task_id>/snapshots/<snapshot_id>")
@login_required
def get_snapshot(task_id: str, snapshot_id: str):
    svc = services()
    svc.task_service.get(task_id)
    for row in dao.list_snapshots(task_id):
        if row["snapshot_id"] == snapshot_id or (row.get("short_id") or "") == snapshot_id:
            return ok(snapshot_dict(row))
    raise ApiError("NOT_FOUND", "快照不存在，请先刷新列表", 404)


@bp.get("/<task_id>/snapshots/<snapshot_id>/ls")
@login_required
def ls_snapshot(task_id: str, snapshot_id: str):
    svc = services()
    task = svc.task_service.get(task_id)
    ctx = svc.restic_context(task)
    entries = repository.ls(ctx, snapshot_id, request.args.get("path") or None)
    items = [
        {
            "path": entry.get("path"),
            "name": entry.get("name"),
            "type": entry.get("type"),
            "size": entry.get("size"),
            "mtime": entry.get("mtime"),
        }
        for entry in entries
        if entry.get("struct_type") in (None, "node")
    ]
    return ok(items, {"total": len(items)})


@bp.get("/<task_id>/diff")
@login_required
def diff_snapshots(task_id: str):
    from_id = request.args.get("from")
    to_id = request.args.get("to")
    if not from_id or not to_id:
        raise ApiError("BAD_REQUEST", "需要 from 与 to 两个快照 id", 400)
    svc = services()
    task = svc.task_service.get(task_id)
    ctx = svc.restic_context(task)
    return ok(repository.diff(ctx, from_id, to_id))
