"""恢复：restic restore 到显式目标目录。"""

from __future__ import annotations

import threading

from app.core import command, runner
from app.core.command import ResticContext


def run_restore(
    ctx: ResticContext,
    snapshot_id: str,
    target_dir: str,
    include_paths: list[str] | None = None,
    timeout_seconds: int | None = None,
    cancel_event: threading.Event | None = None,
) -> runner.CommandResult:
    argv = command.restore_argv(ctx, snapshot_id, target_dir, include_paths)
    return runner.run(
        argv,
        timeout_seconds=timeout_seconds or ctx.timeout_seconds,
        cancel_event=cancel_event,
    )
