"""仓库校验：restic check。"""

from __future__ import annotations

from app.core import command, parser, runner
from app.core.command import ResticContext


def run_check(
    ctx: ResticContext,
    read_data_subset: str | None = None,
    timeout_seconds: int | None = None,
) -> tuple[runner.CommandResult, dict]:
    argv = command.check_argv(ctx, read_data_subset)
    result = runner.run(argv, timeout_seconds=timeout_seconds or ctx.timeout_seconds)
    info = parser.parse_check_output(result.stdout)
    return result, info
