"""保留策略：forget 与 prune。"""

from __future__ import annotations

from app.core import command, parser, runner
from app.core.command import ResticContext


def run_forget(
    ctx: ResticContext,
    policy: dict,
    timeout_seconds: int | None = None,
) -> tuple[runner.CommandResult, list[dict]]:
    argv = command.forget_argv(
        ctx,
        keep_last=int(policy.get("keep_last") or 0),
        keep_hourly=int(policy.get("keep_hourly") or 0),
        keep_daily=int(policy.get("keep_daily") or 0),
        keep_weekly=int(policy.get("keep_weekly") or 0),
        keep_monthly=int(policy.get("keep_monthly") or 0),
        keep_yearly=int(policy.get("keep_yearly") or 0),
        keep_within=policy.get("keep_within") or None,
        keep_tag_full=bool(policy.get("keep_tag_full", True)),
    )
    result = runner.run(argv, timeout_seconds=timeout_seconds or 3600)
    removed = parser.parse_forget_output(result.stdout) if result.exit_code == 0 else []
    return result, removed


def run_prune(ctx: ResticContext, timeout_seconds: int | None = None) -> runner.CommandResult:
    return runner.run(command.prune_argv(ctx), timeout_seconds=timeout_seconds or ctx.timeout_seconds)
