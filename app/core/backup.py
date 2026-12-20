"""备份执行：构建命令、流式解析进度与汇总。"""

from __future__ import annotations

import threading

from app.core import command, parser, runner
from app.core.command import ResticContext


def run_backup(
    ctx: ResticContext,
    paths: list[str],
    tags: list[str],
    excludes: list[str],
    options: dict | None = None,
    on_progress=None,
    timeout_seconds: int | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[runner.CommandResult, parser.BackupParser]:
    options = options or {}
    argv = command.backup_argv(
        ctx,
        paths,
        tags,
        excludes,
        one_file_system=bool(options.get("one_file_system")),
        exclude_caches=bool(options.get("exclude_caches")),
        exclude_larger=options.get("exclude_larger") or None,
        exclude_if_present=list(options.get("exclude_if_present") or []),
        read_concurrency=int(options.get("read_concurrency") or 0),
        skip_if_unchanged=bool(options.get("skip_if_unchanged")),
    )
    parsed = parser.BackupParser()

    def handle_line(line: str) -> None:
        parsed.feed(line)
        if on_progress is not None:
            on_progress(parsed)

    result = runner.run(
        argv,
        timeout_seconds=timeout_seconds or ctx.timeout_seconds,
        on_stdout_line=handle_line,
        cancel_event=cancel_event,
    )
    return result, parsed
