"""路径防护：绝对路径校验、源目录重叠检测、密码文件保护。

所有比较都先归一化（大小写、分隔符、符号链接），避免 Junction/相对路径绕过。
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import re
import secrets
import subprocess
import sys
from pathlib import Path

_WIN_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


class PathError(ValueError):
    """路径不合法。"""


def is_absolute(path: str) -> bool:
    if not path or not str(path).strip():
        return False
    text = str(path).strip()
    return bool(_WIN_DRIVE.match(text)) or os.path.isabs(text)


def _flavor(path: str):
    return ntpath if _WIN_DRIVE.match(str(path)) else posixpath


def normalize(path: str) -> str:
    text = str(path).strip().strip('"')
    flavor = _flavor(text)
    text = flavor.normpath(flavor.abspath(text))
    text = flavor.normcase(text)
    try:
        real = os.path.realpath(text)
        if real:
            text = flavor.normcase(real)
    except OSError:
        pass
    return text


def _separator(path: str) -> str:
    return "\\" if _WIN_DRIVE.match(path) or "\\" in path else "/"


def is_same(a: str, b: str) -> bool:
    return normalize(a) == normalize(b)


def is_subpath(child: str, parent: str) -> bool:
    c, p = normalize(child), normalize(parent)
    if c == p:
        return True
    sep = _separator(p)
    return c.startswith(p.rstrip("\\/") + sep)


def paths_overlap(a: str, b: str) -> bool:
    return is_subpath(a, b) or is_subpath(b, a)


def is_drive_root(path: str) -> bool:
    text = str(path).strip()
    if re.fullmatch(r"[A-Za-z]:[\\/]?", text):
        return True
    normalized = posixpath.normpath(text)
    return normalized == "/" or posixpath.dirname(normalized) == normalized and normalized.endswith("/")


def validate_source_path(path: str) -> str:
    if not is_absolute(path):
        raise PathError(f"源路径必须是绝对路径：{path}")
    if not os.path.exists(path):
        raise PathError(f"源路径不存在：{path}")
    return str(path)


def validate_repository(repo: str, sources: list[str]) -> str:
    if not is_absolute(repo):
        raise PathError(f"仓库路径必须是绝对路径：{repo}")
    if is_drive_root(repo):
        raise PathError(f"仓库路径不能是盘符根目录：{repo}")
    for source in sources:
        if paths_overlap(repo, source):
            raise PathError(f"仓库路径不能与源目录重叠：{repo} 与 {source}")
    return str(repo)


def validate_restore_target(target: str, sources: list[str], repos: list[str]) -> str:
    if not is_absolute(target):
        raise PathError(f"恢复目标必须是绝对路径：{target}")
    if is_drive_root(target):
        raise PathError("恢复目标不能是盘符根目录，请指定具体子目录")
    for source in sources:
        if paths_overlap(target, source):
            raise PathError(f"恢复目标不能与源目录重叠：{target} 与 {source}")
    for repo in repos:
        if paths_overlap(target, repo):
            raise PathError(f"恢复目标不能位于备份仓库内：{target}")
    return str(target)


def validate_backup_root(root: str, sources: list[str]) -> str:
    if not is_absolute(root):
        raise PathError(f"统一备份位置必须是绝对路径：{root}")
    if is_drive_root(root):
        raise PathError(f"统一备份位置不能是盘符根目录：{root}")
    for source in sources:
        if paths_overlap(root, source):
            raise PathError(f"统一备份位置不能与源目录重叠：{root} 与 {source}")
    return str(root)


def ensure_dir(path: str) -> str:
    Path(path).mkdir(parents=True, exist_ok=True)
    return str(path)


def protect_file(path: str) -> None:
    """收紧密码文件权限，仅允许当前账户读取。"""
    try:
        if os.name == "nt":
            user = os.environ.get("USERNAME", "")
            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:R"],
                check=False,
                capture_output=True,
            )
        else:
            os.chmod(path, 0o600)
    except OSError:
        pass


def ensure_password_file(path: str) -> bool:
    """密码文件不存在则生成 32 字节随机口令，返回是否新建。"""
    target = Path(path)
    if target.exists():
        protect_file(str(target))
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, token.encode("utf-8"))
    finally:
        os.close(fd)
    protect_file(str(target))
    return True


def platform_supports_fs_snapshot() -> bool:
    return sys.platform.startswith("win")
