"""保留策略：forget 与 prune。"""

from __future__ import annotations

from app.core import command, parser, runner
from app.core.command import ResticContext


def run_forget(
    ctx: ResticContext,
    keep_daily: int,
    keep_weekly: int,
    keep_monthly: int,
    keep_tag_full: bool,
    timeout_seconds: int | None = None,
) -> tuple[runner.CommandResult, list[dict]]:
    argv = command.forget_argv(ctx, keep_daily, keep_weekly, keep_monthly, keep_tag_full)
    result = runner.run(argv, timeout_seconds=timeout_seconds or 3600)
    removed = parser.parse_forget_output(result.stdout) if result.exit_code == 0 else []
    return result, removed


def run_prune(ctx: ResticContext, timeout_seconds: int | None = None) -> runner.CommandResult:
    return runner.run(command.prune_argv(ctx), timeout_seconds=timeout_seconds or ctx.timeout_seconds)
