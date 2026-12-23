"""restic 命令构建：所有参数显式传入，不使用隐式默认值。

service 层只允许调用这里的函数生成 argv，禁止自行拼命令。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.security.path_guard import platform_supports_fs_snapshot


@dataclass(frozen=True)
class ResticContext:
    """一次 restic 调用所需的全部上下文。"""

    executable: str
    repository: str
    password_file: str
    host: str
    compression: str = "auto"
    use_fs_snapshot: bool = True
    timeout_seconds: int = 21600
    cache_dir: str | None = None
    verbose: int = 2

    def windows_snapshot_enabled(self) -> bool:
        return bool(self.use_fs_snapshot) and platform_supports_fs_snapshot()


def base(ctx: ResticContext) -> list[str]:
    argv = [
        ctx.executable,
        "-r",
        ctx.repository,
        "--password-file",
        ctx.password_file,
    ]
    if ctx.cache_dir:
        argv += ["--cache-dir", ctx.cache_dir]
    return argv


def init_argv(ctx: ResticContext) -> list[str]:
    return base(ctx) + ["--json", "init"]


def cat_config_argv(ctx: ResticContext) -> list[str]:
    return base(ctx) + ["cat", "config"]


def cat_snapshot_argv(ctx: ResticContext, snapshot_id: str) -> list[str]:
    """读取快照元数据（含 paths），用于恢复时计算需要剥离的源路径前缀。"""
    return base(ctx) + ["cat", "snapshot", snapshot_id]


def backup_argv(
    ctx: ResticContext,
    paths: list[str],
    tags: list[str],
    excludes: list[str],
    *,
    one_file_system: bool = False,
    exclude_caches: bool = False,
    exclude_larger: str | None = None,
    exclude_if_present: list[str] | None = None,
    read_concurrency: int = 0,
    skip_if_unchanged: bool = False,
) -> list[str]:
    argv = base(ctx) + ["--json", "backup", *paths]
    if ctx.windows_snapshot_enabled():
        argv.append("--use-fs-snapshot")
    argv += ["--host", ctx.host]
    for tag in tags:
        argv += ["--tag", tag]
    for pattern in excludes:
        argv += ["--exclude", pattern]
    if one_file_system:
        argv.append("--one-file-system")
    if exclude_caches:
        argv.append("--exclude-caches")
    if exclude_larger:
        argv += ["--exclude-larger-than", exclude_larger]
    for name in exclude_if_present or []:
        argv += ["--exclude-if-present", name]
    if read_concurrency and read_concurrency > 0:
        argv += ["--read-concurrency", str(int(read_concurrency))]
    if skip_if_unchanged:
        argv.append("--skip-if-unchanged")
    argv += ["--compression", ctx.compression, f"--verbose={ctx.verbose}"]
    return argv


def snapshots_argv(ctx: ResticContext) -> list[str]:
    return base(ctx) + ["--json", "snapshots", "--host", ctx.host]


def stats_argv(ctx: ResticContext, mode: str = "restore-size") -> list[str]:
    return base(ctx) + ["--json", "stats", "--mode", mode]


def forget_argv(
    ctx: ResticContext,
    *,
    keep_last: int = 0,
    keep_hourly: int = 0,
    keep_daily: int = 7,
    keep_weekly: int = 0,
    keep_monthly: int = 0,
    keep_yearly: int = 0,
    keep_within: str | None = None,
    keep_tag_full: bool = True,
) -> list[str]:
    argv = base(ctx) + ["--json", "forget"]
    rules = (
        ("--keep-last", keep_last),
        ("--keep-hourly", keep_hourly),
        ("--keep-daily", keep_daily),
        ("--keep-weekly", keep_weekly),
        ("--keep-monthly", keep_monthly),
        ("--keep-yearly", keep_yearly),
    )
    for flag, value in rules:
        if int(value) > 0:
            argv += [flag, str(int(value))]
    if keep_within:
        argv += ["--keep-within", keep_within]
    if keep_tag_full:
        argv += ["--keep-tag", "full"]
    return argv


def prune_argv(ctx: ResticContext) -> list[str]:
    return base(ctx) + ["prune"]


def check_argv(ctx: ResticContext, read_data_subset: str | None = None) -> list[str]:
    argv = base(ctx) + ["--json", "check"]
    if read_data_subset:
        argv += ["--read-data-subset", read_data_subset]
    return argv


def restore_argv(
    ctx: ResticContext,
    snapshot_id: str,
    target_dir: str,
    include_paths: list[str] | None = None,
) -> list[str]:
    argv = base(ctx) + ["restore", snapshot_id, "--target", target_dir, "--verify"]
    for path in include_paths or []:
        argv += ["--include", path]
    return argv


def ls_argv(ctx: ResticContext, snapshot_id: str, path: str | None = None) -> list[str]:
    argv = base(ctx) + ["--json", "ls", snapshot_id]
    if path:
        argv.append(path)
    return argv


def unlock_argv(ctx: ResticContext, remove_all: bool = True) -> list[str]:
    argv = base(ctx) + ["unlock"]
    if remove_all:
        argv.append("--remove-all")
    return argv


def diff_argv(ctx: ResticContext, from_id: str, to_id: str) -> list[str]:
    return base(ctx) + ["--json", "diff", from_id, to_id]
