"""仓库与快照命令：查看快照、浏览文件、对比差异、统计与初始化。"""

from __future__ import annotations

import shutil

from app.cli.helpers import confirm, require_task
from app.cli.output import fmt_bytes, fmt_time
from app.cli.registry import Args, CliError, Command
from app.core import repository
from app.storage import dao


def _refresh(ctx, task: dict) -> int:
    ctx_restic = ctx.services.restic_context(task)
    if not repository.repo_exists(ctx_restic):
        raise CliError("仓库不存在，请先执行 repo init", f"仓库：{task['repository_effective']}")
    items = repository.snapshots(ctx_restic)
    dao.replace_snapshots(
        task["id"],
        [
            {
                "id": item.get("id"),
                "short_id": item.get("short_id"),
                "time": item.get("time"),
                "hostname": item.get("hostname"),
                "tags": item.get("tags") or [],
                "paths": item.get("paths") or [],
            }
            for item in items
        ],
    )
    return len(items)


def cmd_snapshots(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=("refresh",), allowed=("page", "size"))
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    if args.flag("refresh"):
        count = _refresh(ctx, task)
        ctx.out.note(f"已从仓库刷新 {count} 个快照")
    page = max(1, args.int("page", 1) or 1)
    size = max(1, args.int("size", 30) or 30)
    total = dao.count_snapshots(task_id)
    rows = dao.list_snapshots(task_id, limit=size, offset=(page - 1) * size)
    ctx.out.data({"total": total, "rows": rows})
    ctx.out.table(
        ["时间", "快照 ID", "短 ID", "标签", "路径数"],
        [
            [
                fmt_time(item.get("time")),
                item.get("snapshot_id"),
                item.get("short_id") or "-",
                ", ".join(item.get("tags") or []) or "-",
                len(item.get("paths") or []),
            ]
            for item in rows
        ],
    )
    ctx.out.note(f"共 {total} 个快照，第 {page} 页，每页 {size}")


def _find_snapshot(ctx, task: dict, snapshot: str) -> dict:
    for row in dao.list_snapshots(task["id"]):
        if row.get("snapshot_id") == snapshot or row.get("short_id") == snapshot:
            return row
    if not dao.list_snapshots(task["id"]):
        _refresh(ctx, task)
        for row in dao.list_snapshots(task["id"]):
            if row.get("snapshot_id") == snapshot or row.get("short_id") == snapshot:
                return row
    raise CliError(f"快照不存在：{snapshot}", "执行 snapshots list <任务ID> --refresh 刷新缓存")


def cmd_snapshot_show(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    snapshot = args.positional(1, "快照 ID")
    task = require_task(ctx, task_id)
    row = _find_snapshot(ctx, task, snapshot)
    if ctx.out.json_mode:
        ctx.out.emit(row)
        return
    ctx.out.kv(
        {
            "快照": row.get("snapshot_id"),
            "短 ID": row.get("short_id"),
            "时间": fmt_time(row.get("time")),
            "主机": row.get("hostname") or "-",
            "标签": ", ".join(row.get("tags") or []) or "-",
            "路径": "\n        ".join(row.get("paths") or []),
        }
    )


def cmd_snapshot_files(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("path", "limit"), aliases={"-p": "path"})
    task_id = args.positional(0, "任务 ID")
    snapshot = args.positional(1, "快照 ID")
    task = require_task(ctx, task_id)
    ctx_restic = ctx.services.restic_context(task)
    entries = repository.ls(ctx_restic, snapshot, args.get("path") or None)
    nodes = [item for item in entries if item.get("struct_type") in (None, "node")]
    limit = args.int("limit", 500) or 500
    ctx.out.data(nodes[:limit])
    ctx.out.table(
        ["类型", "大小", "修改时间", "路径"],
        [
            [
                item.get("type") or "-",
                fmt_bytes(item.get("size")),
                fmt_time(item.get("mtime")),
                item.get("path") or item.get("name"),
            ]
            for item in nodes[:limit]
        ],
    )
    if len(nodes) > limit:
        ctx.out.note(f"仅显示前 {limit} 条，共 {len(nodes)} 条；可用 --limit 调整")


def cmd_snapshot_diff(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    left = args.positional(1, "起始快照")
    right = args.positional(2, "目标快照")
    task = require_task(ctx, task_id)
    diff = repository.diff(ctx.services.restic_context(task), left, right)
    if ctx.out.json_mode:
        ctx.out.emit(diff)
        return
    for key in ("new", "removed", "changed"):
        ctx.out.section(key)
        items = diff.get(key) or []
        for item in items[:200]:
            ctx.out.line(f"  {item.get('path') if isinstance(item, dict) else item}")
        if not items:
            ctx.out.line("  （无）")
        if len(items) > 200:
            ctx.out.note(f"仅显示前 200 条，共 {len(items)} 条")


def cmd_repo_stats(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("mode",))
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    stats = repository.stats(ctx.services.restic_context(task), args.get("mode") or "restore-size")
    if ctx.out.json_mode:
        ctx.out.emit(stats)
        return
    ctx.out.kv(
        {
            "仓库": task["repository_effective"],
            "总文件数": stats.get("total_file_count"),
            "原始大小": fmt_bytes(stats.get("total_size")),
            "去重后大小": fmt_bytes(stats.get("total_uncompressed_size")),
            "实际存储": fmt_bytes(stats.get("total_blob_size")),
            "快照数": stats.get("total_snapshots") or stats.get("snapshots_count"),
        }
    )


def cmd_repo_init(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    ctx_restic = ctx.services.restic_context(task)
    if repository.repo_exists(ctx_restic):
        ctx.out.warn(f"仓库已存在：{task['repository_effective']}")
        return
    result = repository.init_repo(ctx_restic)
    if result.exit_code == 0:
        ctx.out.ok(f"仓库已初始化：{task['repository_effective']}")
    else:
        ctx.out.error(f"初始化失败（退出码 {result.exit_code}）", (result.stderr or "")[:300])


def cmd_repo_info(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    exists = repository.repo_exists(ctx.services.restic_context(task))
    ctx.out.kv(
        {
            "任务": task["id"],
            "仓库": task["repository_effective"],
            "模式": task["repository_mode"],
            "已初始化": "是" if exists else "否",
            "密码文件": task["password_file_effective"],
            "快照缓存": f"{dao.count_snapshots(task['id'])} 个",
        }
    )


def cmd_repo_delete(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    path = task["repository_effective"]
    if not repository.repo_exists(ctx.services.restic_context(task)):
        ctx.out.warn(f"仓库目录不存在：{path}")
        return
    if not confirm(ctx, f"确认永久删除仓库目录 {path}？此操作不可恢复"):
        ctx.out.warn("已取消")
        return
    try:
        shutil.rmtree(path)
    except OSError as exc:
        raise CliError(f"删除失败：{exc}") from exc
    ctx.out.ok(f"仓库已删除：{path}（任务配置仍保留，可重新初始化）")


def register(registry) -> None:
    def add(name, summary, usage, handler, **kwargs):
        registry.add(Command(name=name, summary=summary, usage=usage, handler=handler, group="仓库", **kwargs))

    add(
        "snapshots list",
        "列出快照（可先从仓库刷新缓存）",
        "snapshots list <任务ID> [--refresh] [--page 1] [--size 30]",
        cmd_snapshots,
        aliases=("snapshots ls",),
    )
    add("snapshots show", "查看快照详情", "snapshots show <任务ID> <快照ID>", cmd_snapshot_show)
    add(
        "snapshots files",
        "浏览快照内文件",
        "snapshots files <任务ID> <快照ID> [--path 子路径] [--limit 500]",
        cmd_snapshot_files,
    )
    add(
        "snapshots diff",
        "对比两个快照的文件差异",
        "snapshots diff <任务ID> <起始快照> <目标快照>",
        cmd_snapshot_diff,
    )
    add("repo stats", "查看仓库统计信息", "repo stats <任务ID> [--mode restore-size]", cmd_repo_stats)
    add("repo init", "初始化仓库", "repo init <任务ID>", cmd_repo_init)
    add("repo info", "查看仓库路径与初始化状态", "repo info <任务ID>", cmd_repo_info)
    add("repo delete", "永久删除仓库目录（危险）", "repo delete <任务ID> --yes", cmd_repo_delete)
