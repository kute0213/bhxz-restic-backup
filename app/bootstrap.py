"""启动自检：目录、restic 可用性、管理员权限、残留状态修复。"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import sys
import time

from app import settings
from app import upgrade
from app.core import runner
from app.storage import config_store, sqlite, dao


def prepare() -> dict:
    """初始化目录、自动升级配置/数据库、默认管理员密码与残留状态修复。"""
    settings.ensure_dirs()
    upgrade_summary = upgrade.run()
    config = config_store.ensure_app_config()
    sqlite.init_db()
    from app.security import auth

    auth.ensure_admin_password()
    repaired = dao.mark_interrupted()
    return {"app_config": config, "interrupted_runs": repaired, "upgrade": upgrade_summary}


def is_admin() -> bool:
    if os.name == "nt":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def restic_info(executable: str) -> dict:
    path = shutil.which(executable) if not os.path.isabs(executable) else executable
    info = {
        "executable": executable,
        "resolved_path": path or "",
        "version": "",
        "ok": False,
        "error": None,
    }
    if not path or not os.path.exists(path):
        info["error"] = "未找到 restic，可执行文件不在 PATH 中"
        return info
    try:
        info["version"] = runner.check_restic_version(path)
        info["ok"] = True
    except Exception as exc:  # noqa: BLE001
        info["error"] = str(exc)
    return info


def environment(executable: str) -> dict:
    usage = shutil.disk_usage(str(settings.DATA_DIR))
    return {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "is_admin": is_admin(),
        "restic": restic_info(executable),
        "data_dir": str(settings.DATA_DIR),
        "free_bytes": int(usage.free),
        "total_bytes": int(usage.total),
    }


def cleanup_temp(hours: int = 24) -> int:
    """清理超过指定小时数的临时目录（不碰 locks）。"""
    root = settings.TEMP_DIR
    removed = 0
    if not root.exists():
        return removed
    threshold = time.time() - hours * 3600
    for entry in root.iterdir():
        if entry.name == "locks" or not entry.is_dir():
            continue
        try:
            if entry.stat().st_mtime < threshold:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed
