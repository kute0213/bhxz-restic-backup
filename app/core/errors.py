"""restic 退出码与错误语义映射。"""

from __future__ import annotations

DISK_FULL_PATTERNS = (
    "no space left on device",
    "there is not enough space",
    "not enough free space",
    "disk quota exceeded",
    "errno 28",
    "error 112",
)

AUTH_PATTERNS = ("wrong password", "invalid password", "password is incorrect")

LOCK_PATTERNS = ("repository is already locked", "unable to create lock", "repository is locked")

REPO_MISSING_PATTERNS = (
    "unable to open config file",
    "is there a repository at the following location",
    "repository does not exist",
)

VSS_PATTERNS = ("failed to create snapshot", "volume shadow copy", "vss", "could not create snapshot")

SOURCE_MISSING_PATTERNS = ("no such file or directory", "the system cannot find the path specified")

PERMISSION_PATTERNS = ("permission denied", "access is denied")

EXIT_CODE_MAP = {
    1: "RESTIC_FAIL",
    3: "PARTIAL",
    10: "REPO_MISSING",
    11: "REPO_LOCKED",
    12: "REPO_AUTH",
}

HINTS = {
    "DISK_FULL": "请清理备份盘空间：降低保留数量、手动 prune，或迁移统一备份位置到更大的磁盘。",
    "REPO_AUTH": "仓库密码文件与仓库不匹配。请确认 password_file 内容；密码文件丢失只能从离线副本恢复。",
    "REPO_MISSING": "仓库不存在或路径错误。执行 restic init 初始化后再备份。",
    "REPO_LOCKED": "仓库存在残留锁。清理与整理会自动尝试解锁，仍失败时确认没有进程在运行后，在面板点「解锁仓库」。",
    "VSS_FAIL": "VSS 快照创建失败：确认面板以管理员身份运行、卷影复制服务已启动，且源路径为本地卷。",
    "SOURCE_MISSING": "源路径不存在或不可访问，请检查任务配置。",
    "PERMISSION_DENIED": "权限不足：运行账户需要读取源目录、读写仓库与密码文件。",
    "TIMEOUT": "命令超时，已终止进程树。请检查是否卡在 VSS 或磁盘 IO，必要时调大任务超时。",
    "RESTIC_FAIL": "见日志中的 restic 原始输出。",
    "PARTIAL": "快照已生成，但部分文件读取失败，请检查日志中的具体文件与原因。",
}


class ResticError(RuntimeError):
    def __init__(self, code: str, message: str, exit_code: int | None = None, hint: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.hint = hint or HINTS.get(code, "")


def _match(text: str, patterns: tuple[str, ...]) -> bool:
    lowered = (text or "").lower()
    return any(pattern in lowered for pattern in patterns)


def is_disk_full(text: str) -> bool:
    return _match(text, DISK_FULL_PATTERNS)


def classify(exit_code: int | None, stderr: str, stdout: str = "") -> ResticError:
    text = f"{stderr}\n{stdout}"
    if exit_code == 0:
        return ResticError("OK", "成功", 0)
    if is_disk_full(text):
        return ResticError("DISK_FULL", "备份磁盘空间不足", exit_code)
    if _match(text, AUTH_PATTERNS) or exit_code == 12:
        return ResticError("REPO_AUTH", "仓库密码错误", exit_code)
    if _match(text, LOCK_PATTERNS) or exit_code == 11:
        return ResticError("REPO_LOCKED", "仓库被锁定", exit_code)
    if _match(text, REPO_MISSING_PATTERNS) or exit_code == 10:
        return ResticError("REPO_MISSING", "仓库不存在", exit_code)
    if _match(text, VSS_PATTERNS):
        return ResticError("VSS_FAIL", "VSS 快照创建失败", exit_code)
    if _match(text, SOURCE_MISSING_PATTERNS):
        return ResticError("SOURCE_MISSING", "源路径不存在", exit_code)
    if _match(text, PERMISSION_PATTERNS):
        return ResticError("PERMISSION_DENIED", "权限不足", exit_code)
    if exit_code == 3:
        return ResticError("PARTIAL", "部分文件读取失败（快照已生成）", exit_code)
    return ResticError(EXIT_CODE_MAP.get(int(exit_code or 1), "RESTIC_FAIL"), (stderr or "").strip()[:800], exit_code)


def summarize_stderr(stderr: str, limit: int = 600) -> str:
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    text = " | ".join(lines[-6:])
    return text[:limit]
