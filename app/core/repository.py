"""仓库级操作：探测、初始化、快照列表、统计、解锁。"""

from __future__ import annotations

from app.core import command, parser, runner
from app.core.command import ResticContext


def repo_exists(ctx: ResticContext) -> bool:
    result = runner.run(command.cat_config_argv(ctx), timeout_seconds=120)
    return result.exit_code == 0


def init_repo(ctx: ResticContext) -> runner.CommandResult:
    return runner.run(command.init_argv(ctx), timeout_seconds=600)


def snapshots(ctx: ResticContext) -> list[dict]:
    result = runner.run(command.snapshots_argv(ctx), timeout_seconds=600)
    if result.exit_code != 0:
        return []
    data = parser.extract_json_array(result.stdout)
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def stats(ctx: ResticContext, mode: str = "restore-size") -> dict:
    result = runner.run(command.stats_argv(ctx, mode), timeout_seconds=1800)
    if result.exit_code != 0:
        return {}
    data = parser.extract_json_array(result.stdout)
    return data if isinstance(data, dict) else {}


def ls(ctx: ResticContext, snapshot_id: str, path: str | None = None) -> list[dict]:
    result = runner.run(command.ls_argv(ctx, snapshot_id, path), timeout_seconds=1800)
    if result.exit_code != 0:
        return []
    entries = parser.parse_json_lines(result.lines)
    return [entry for entry in entries if entry.get("struct_type") in (None, "node")]


def unlock(ctx: ResticContext) -> runner.CommandResult:
    return runner.run(command.unlock_argv(ctx), timeout_seconds=300)


def diff(ctx: ResticContext, from_id: str, to_id: str) -> dict:
    result = runner.run(command.diff_argv(ctx, from_id, to_id), timeout_seconds=3600)
    if result.exit_code != 0:
        return {}
    data = parser.extract_json_array(result.stdout)
    return data if isinstance(data, dict) else {}
