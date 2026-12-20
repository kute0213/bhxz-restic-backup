"""动作类命令：备份、校验、清理、恢复演练与恢复。"""

from __future__ import annotations

from app.cli.helpers import require_task, wait_run
from app.cli.registry import Args, CliError, Command
from app.core import repository


def _wait_or_report(ctx, args: Args, run_id: int) -> None:
    if args.flag("no-wait"):
        ctx.out.ok(f"已提交，运行 #{run_id}（用 runs show {run_id} 查看，runs wait {run_id} 等待）")
        return
    run = wait_run(ctx, run_id, timeout=args.int("timeout", 6 * 3600) or 6 * 3600)
    if ctx.out.json_mode:
        ctx.out.emit(run)
    else:
        ctx.out.kv(
            {
                "运行": f"#{run.get('id')}",
                "状态": run.get("status"),
                "快照": run.get("snapshot_id") or "-",
                "错误": f"{run.get('error_code') or ''} {run.get('error_message') or ''}".strip() or "-",
            }
        )
    if run.get("status") not in ("success", "partial"):
        ctx.out.warn("运行未完全成功，请用 runs show 查看详情")


def _full_flag(args: Args) -> bool | None:
    if args.flag("full"):
        return True
    if args.flag("incremental"):
        return False
    return None


def cmd_backup(ctx, argv: list[str]) -> None:
    args = Args(
        argv,
        flags=("full", "incremental", "no-wait"),
        allowed=("timeout",),
    )
    if not args.positionals:
        raise CliError("缺少任务 ID", "用 backup all 备份全部任务")
    task_id = args.positionals[0]
    if task_id == "all":
        tasks = ctx.services.task_service.list_tasks()
        if not tasks:
            raise CliError("没有可备份的任务")
        run_ids = []
        for task in tasks:
            if not task["enabled"] and not ctx.yes:
                ctx.out.warn(f"跳过已禁用任务 {task['id']}（加 --yes 可强制执行）")
                continue
            run_ids.append(ctx.services.backup_service.start(task["id"], trigger="cli", full=_full_flag(args)))
        ctx.out.ok(f"已提交 {len(run_ids)} 个备份任务")
        for run_id in run_ids:
            _wait_or_report(ctx, args, run_id)
        return
    require_task(ctx, task_id)
    run_id = ctx.services.backup_service.start(task_id, trigger="cli", full=_full_flag(args))
    ctx.out.note(f"已提交备份：{task_id} → 运行 #{run_id}")
    _wait_or_report(ctx, args, run_id)


def cmd_forget(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=("no-prune", "no-wait"), allowed=("rule", "timeout"), aliases={"-r": "rule"})
    task_id = args.positional(0, "任务 ID")
    require_task(ctx, task_id)
    run_id = ctx.services.retention_service.start(
        task_id,
        trigger="cli",
        prune=not args.flag("no-prune"),
        rule_id=args.get("rule") or None,
    )
    ctx.out.note(f"已提交保留清理：{task_id} → 运行 #{run_id}")
    _wait_or_report(ctx, args, run_id)


def cmd_check(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=("no-wait",), allowed=("subset", "timeout"))
    task_id = args.positional(0, "任务 ID")
    require_task(ctx, task_id)
    run_id = ctx.services.verify_service.start_check(task_id, args.get("subset"), trigger="cli")
    ctx.out.note(f"已提交仓库校验：{task_id} → 运行 #{run_id}")
    _wait_or_report(ctx, args, run_id)


def cmd_restore_test(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=("no-wait",), allowed=("path", "timeout"))
    task_id = args.positional(0, "任务 ID")
    require_task(ctx, task_id)
    paths = args.all("path") or None
    run_id = ctx.services.verify_service.start_restore_test(task_id, paths, trigger="cli")
    ctx.out.note(f"已提交恢复演练：{task_id} → 运行 #{run_id}")
    _wait_or_report(ctx, args, run_id)


def cmd_restore(ctx, argv: list[str]) -> None:
    args = Args(
        argv,
        flags=("keep-structure", "cleanup", "no-wait"),
        allowed=("target", "overwrite", "include", "timeout"),
        aliases={"-t": "target"},
    )
    task_id = args.positional(0, "任务 ID")
    snapshot = args.positionals[1] if len(args.positionals) > 1 else "latest"
    require_task(ctx, task_id)
    overwrite = args.get("overwrite") or "always"
    if overwrite not in ("always", "never"):
        raise CliError("--overwrite 只能是 always 或 never")
    result = ctx.services.restore_service.start(
        task_id,
        snapshot,
        target_dir=args.get("target") or None,
        include_paths=args.all("include") or None,
        overwrite=overwrite,
        cleanup_after=args.flag("cleanup"),
        strip_components=not args.flag("keep-structure"),
        trigger="cli",
    )
    ctx.out.note(
        f"已提交恢复：{task_id} @ {snapshot} → {result['target_dir']}"
        f"（{'保留原结构' if args.flag('keep-structure') else '拍平目录'}）"
    )
    _wait_or_report(ctx, args, result["run_id"])


def cmd_unlock(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    result = repository.unlock(ctx.services.restic_context(task))
    if result.exit_code == 0:
        ctx.out.ok("仓库锁已解除")
    else:
        ctx.out.error(f"解锁失败（退出码 {result.exit_code}）", (result.stderr or "")[:300])


def cmd_cancel(ctx, argv: list[str]) -> None:
    args = Args(argv)
    raw = args.positional(0, "运行 ID")
    if not raw.lstrip("#").isdigit():
        raise CliError("运行 ID 必须是数字")
    run_id = int(raw.lstrip("#"))
    if ctx.services.cancel(run_id):
        ctx.out.ok(f"已发送取消信号：运行 #{run_id}")
    else:
        raise CliError(f"运行 #{run_id} 不在当前进程中或已结束", "用 runs list 查看活动运行")


def register(registry) -> None:
    def add(name, summary, usage, handler, **kwargs):
        registry.add(Command(name=name, summary=summary, usage=usage, handler=handler, group="执行", **kwargs))

    add(
        "backup",
        "立即备份（默认按任务配置的增量/全量）",
        "backup <任务ID|all> [--full|--incremental] [--no-wait] [--timeout 秒]",
        cmd_backup,
        aliases=("bk",),
        examples=("backup 393039196553322496", "backup all --full"),
    )
    add(
        "forget",
        "执行保留策略（可指定某条策略）",
        "forget <任务ID> [--rule 策略ID] [--no-prune] [--no-wait]",
        cmd_forget,
    )
    add(
        "check",
        "执行 restic check（可抽样读校验）",
        "check <任务ID> [--subset 5%] [--no-wait]",
        cmd_check,
    )
    add(
        "restore-test",
        "恢复演练：恢复到临时目录并校验关键文件",
        "restore-test <任务ID> [--path 文件] [--no-wait]",
        cmd_restore_test,
    )
    add(
        "restore",
        "把快照恢复到指定目录（默认拍平源路径前缀）",
        "restore <任务ID> [快照ID|latest] [--target 目录] [--keep-structure] [--overwrite always|never] [--cleanup] [--no-wait]",
        cmd_restore,
        examples=("restore 393039196553322496 latest --target D:/restore-test",),
    )
    add("unlock", "解除 restic 仓库残留锁", "unlock <任务ID>", cmd_unlock)
    add("cancel", "取消当前进程内正在运行的任务", "cancel <运行ID>", cmd_cancel, aliases=("stop",))
