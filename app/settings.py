"""应用级常量、目录布局与默认配置。"""

from __future__ import annotations

import os
import socket
from pathlib import Path

APP_NAME = "restic-backup"
VERSION = "0.8.0"

ADMIN_USERNAME = os.environ.get("RB_ADMIN_USERNAME", "admin")
DEFAULT_ADMIN_PASSWORD = os.environ.get("RB_ADMIN_PASSWORD", "admin1324")
SESSION_TIMEOUT_HOURS = 8
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_SECONDS = 300

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("RB_DATA_DIR", BASE_DIR / "data")).resolve()

CONFIG_DIR = DATA_DIR / "config"
TASKS_DIR = CONFIG_DIR / "tasks"
APP_CONFIG_FILE = CONFIG_DIR / "app.yaml"

DB_DIR = DATA_DIR / "db"
DB_FILE = DB_DIR / "app.db"

LOG_DIR = DATA_DIR / "logs"
DUCKDB_FILE = LOG_DIR / "app.duckdb"
LOG_FILE = LOG_DIR / "app.log"
# 控制台日志默认开启（NSSM/MCSM 可收集），可用 RB_LOG_CONSOLE=0 关闭
LOG_TO_CONSOLE = os.environ.get("RB_LOG_CONSOLE", "1").strip().lower() not in ("0", "false", "no", "off")

PASSWORDS_DIR = DATA_DIR / "passwords"
TEMP_DIR = DATA_DIR / "temp"
EXPORTS_DIR = DATA_DIR / "exports"
CACHE_DIR = DATA_DIR / "cache"
LOCKS_DIR = TEMP_DIR / "locks"
SECRET_KEY_FILE = CACHE_DIR / "secret.key"
RESTIC_CACHE_DIR = CACHE_DIR / "restic"
DEFAULT_BACKUP_ROOT = DATA_DIR / "repos"

# 目录必须全部位于 data/ 之下，避免程序向源目录写入
_ALL_DIRS = (
    DATA_DIR,
    CONFIG_DIR,
    TASKS_DIR,
    DB_DIR,
    LOG_DIR,
    PASSWORDS_DIR,
    TEMP_DIR,
    EXPORTS_DIR,
    CACHE_DIR,
    LOCKS_DIR,
    RESTIC_CACHE_DIR,
    DEFAULT_BACKUP_ROOT,
)


def ensure_dirs() -> None:
    for path in _ALL_DIRS:
        path.mkdir(parents=True, exist_ok=True)


def default_app_config() -> dict:
    return {
        "version": 2,
        "app": {
            "hostname": socket.gethostname(),
            "timezone": "Asia/Shanghai",
            "max_concurrent_tasks": int(os.environ.get("RB_MAX_CONCURRENT", "2")),
            "vss_max_concurrent_tasks": int(os.environ.get("RB_VSS_MAX_CONCURRENT", "1")),
            "queue_timeout_minutes": int(os.environ.get("RB_QUEUE_TIMEOUT_MINUTES", "15")),
            "task_timeout_minutes": 360,
            "admin_username": ADMIN_USERNAME,
            "session_timeout_hours": SESSION_TIMEOUT_HOURS,
        },
        "paths": {
            "backup_root": str(DEFAULT_BACKUP_ROOT),
            "passwords_root": str(PASSWORDS_DIR),
            "temp_root": str(TEMP_DIR),
            "export_root": str(EXPORTS_DIR),
        },
        "restic": {
            "executable": "restic",
            "default_compression": "auto",
            "default_read_mode": "vss",
            "use_fs_snapshot": True,
        },
        "defaults": {
            "retention": {
                "keep_daily": 7,
                "keep_weekly": 4,
                "keep_monthly": 6,
                "keep_tag_full": True,
            },
            "auto_prune": True,
            "verify": {
                "check_cron": "0 5 * * 6",
                "restore_test_cron": "0 6 1 * *",
                "restore_test_cron_enabled": True,
                "read_data_subset": "5%",
            },
            "exclude_patterns": [
                "*.tmp",
                "*/pagefile.sys",
                "*/System Volume Information",
                "*/$RECYCLE.BIN",
            ],
        },
        "alerts": {
            "enabled": True,
            "min_level": "error",
            "on_success": False,
            "cooldown_minutes": 30,
            "max_attempts": 3,
            "disk_free_warn_percent": 15,
            "disk_free_fail_percent": 5,
        },
        "logging": {
            "level": "INFO",
            "retention_days": 180,
            "duckdb_file": str(DUCKDB_FILE),
        },
    }
