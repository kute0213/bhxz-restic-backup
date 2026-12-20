"""运行记录命令：列表、详情、活动运行与等待。"""

from __future__ import annotations

from app.cli.helpers import TERMINAL, print_run, wait_run
from app.cli.output import fmt_bytes, fmt_duration, fmt_time
from app.cli.registry import Args, CliError, Command
from app.storage import dao


def cmd_list(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("task", "kind", "status", "page", "size", "limit"), aliases={"-t": "task"})
    size = max(1, args.int("size", args.int("limit", 20) or 20) or 20)
    page = max(1, args.int("page", 1) or 1)
    rows = dao.list_runs(
        task_id=args.get("task") or None,
        kind=args.get("kind") or None,
        status=args.get("status") or None,
        limit=size,
        offset=(page - 1) * size,
    )
    ctx.out.data({"page": page, "size": size, "rows": rows})
    ctx.out.table(
        ["运行", "任务", "类型", "触发", "状态", "开始", "耗时", "新增", "错误"],
        [
            [
                f"#{row['id']}",
                row.get("task_id"),
                row.get("kind"),
                row.get("trigger") or "-",
                row.get("status"),
                fmt_time(row.get("started_at")),
                fmt_duration(row.get("duration_ms")),
                fmt_bytes(row.get("data_added")),
                row.get("error_code") or "-",
            ]
            for row in rows
        ],
    )


def cmd_show(ctx, argv: list[str]) -> None:
    args = Args(argv)
    raw = args.positional(0, "运行 ID")
    if not raw.lstrip("#").isdigit():
        raise CliError("运行 ID 必须是数字")
    run_id = int(raw.lstrip("#"))
    run = dao.get_run(run_id)
    if run is None:
        raise CliError(f"运行不存在：#{run_id}")
    if ctx.out.json_mode:
        ctx.out.emit(run)
        return
    print_run(ctx, run)
    if run.get("detail"):
        ctx.out.section("明细")
        ctx.out.line(run["detail"])


def cmd_active(ctx, _argv: list[str]) -> None:
    rows = dao.list_runs(limit=200)
    active = [row for row in rows if row.get("status") not in TERMINAL]
    ctx.out.data(active)
    ctx.out.table(
        ["运行", "任务", "类型", "状态", "开始", "耗时"],
        [
            [
                f"#{row['id']}",
                row.get("task_id"),
                row.get("kind"),
                row.get("status"),
                fmt_time(row.get("started_at")),
                fmt_duration(row.get("duration_ms")),
            ]
            for row in active
        ],
    )


def cmd_wait(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("timeout",))
    raw = args.positional(0, "运行 ID")
    if not raw.lstrip("#").isdigit():
        raise CliError("运行 ID 必须是数字")
    run_id = int(raw.lstrip("#"))
    run = wait_run(ctx, run_id, timeout=args.int("timeout", 6 * 3600) or 6 * 3600)
    if ctx.out.json_mode:
        ctx.out.emit(run)
        return
    print_run(ctx, run)


def register(registry) -> None:
    def add(name, summary, usage, handler, **kwargs):
        registry.add(Command(name=name, summary=summary, usage=usage, handler=handler, group="运行", **kwargs))

    add(
        "runs list",
        "查看运行记录（可按任务/类型/状态过滤）",
        "runs list [--task 任务ID] [--kind backup|check|forget|restore] [--status failed] [--page 1] [--size 20]",
        cmd_list,
        aliases=("runs ls",),
    )
    add("runs show", "查看某次运行详情", "runs show <运行ID>", cmd_show, aliases=("runs info",))
    add("runs active", "查看当前排队与运行中的任务", "runs active", cmd_active)
    add("runs wait", "等待运行结束", "runs wait <运行ID> [--timeout 秒]", cmd_wait)
