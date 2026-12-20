"""命令实现共用的小工具：任务取用、确认、等待运行结束、结果展示。"""

from __future__ import annotations

import sys
import time

from app.cli.output import fmt_bytes, fmt_duration, fmt_time
from app.cli.registry import CliError
from app.storage import dao

TERMINAL = ("success", "failed", "partial", "canceled", "interrupted")


def require_task(ctx, task_id: str) -> dict:
    if not task_id:
        raise CliError("缺少任务 ID", "先执行 tasks list 查看可用任务")
    try:
        return ctx.services.task_service.get(task_id)
    except Exception as exc:  # noqa: BLE001
        raise CliError(f"任务不存在：{task_id}", "执行 tasks list 查看任务列表") from exc


def payload_of(task: dict) -> dict:
    """把运行态任务转换回可保存的配置（复用 task_service 的落盘结构）。"""
    from app.services.task_service import _to_file_dict

    return _to_file_dict(task)


def confirm(ctx, message: str) -> bool:
    if ctx.yes:
        return True
    if not sys.stdin.isatty():
        raise CliError("非交互环境需要显式确认", "在命令后追加 --yes")
    answer = input(f"{message} [y/N] ").strip().lower()
    return answer in ("y", "yes")


def parse_bool(value: str) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on", "y")


def wait_run(ctx, run_id: int, timeout: int = 6 * 3600, quiet: bool = False) -> dict:
    """阻塞等待运行结束；非 quiet 时输出状态变化。"""
    deadline = time.time() + max(1, timeout)
    last = None
    while time.time() < deadline:
        run = dao.get_run(run_id)
        if run is None:
            raise CliError(f"运行不存在：#{run_id}")
        if not quiet and run["status"] != last:
            last = run["status"]
            ctx.out.note(f"#{run_id} {run['kind']} -> {run['status']}")
        if run["status"] in TERMINAL:
            return run
        time.sleep(1)
    return dao.get_run(run_id) or {}


def print_run(ctx, run: dict) -> None:
    if not run:
        ctx.out.warn("运行记录不存在")
        return
    items = {
        "运行": f"#{run.get('id')}",
        "任务": run.get("task_id"),
        "类型": run.get("kind"),
        "触发": run.get("trigger"),
        "状态": run.get("status"),
        "开始": fmt_time(run.get("started_at")),
        "结束": fmt_time(run.get("finished_at")),
        "耗时": fmt_duration(run.get("duration_ms")),
        "退出码": run.get("exit_code"),
        "快照": run.get("snapshot_id") or "-",
        "新增数据": fmt_bytes(run.get("data_added")),
        "新增/变化/未变文件": f"{run.get('files_new') or 0}/{run.get('files_changed') or 0}/{run.get('files_unmodified') or 0}",
    }
    if run.get("error_code"):
        items["错误"] = f"{run['error_code']} {run.get('error_message') or ''}"
    ctx.out.kv(items)


def wait_option(ctx, args, run_id: int) -> dict | None:
    """按 --wait/--no-wait 决定是否阻塞；返回运行记录或 None。"""
    if args.flag("no-wait"):
        return None
    return wait_run(ctx, run_id)
