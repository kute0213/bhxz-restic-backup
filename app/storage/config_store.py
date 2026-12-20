"""配置文件读写：app.yaml 与 tasks/*.yaml。

只负责 I/O 与默认值合并，不做业务校验（业务校验在 task_service）。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import yaml

from app import settings
from app.settings import default_app_config

DEFAULT_TASK = {
    "description": "",
    "enabled": True,
    "repository": None,
    "password_file": None,
    "exclude_patterns": [],
    "tags": [],
    "host": None,
    "backup": {
        "mode": "incremental",
        "compression": "auto",
        "one_file_system": False,
        "exclude_caches": False,
        "exclude_larger": None,
        "exclude_if_present": [],
        "read_concurrency": 0,
        "skip_if_unchanged": False,
    },
    "schedule": {"cron": "0 3 * * *"},
    "full_backup": {"enabled": False, "cron": "0 4 * * 0"},
    "retention": {
        "keep_last": 0,
        "keep_hourly": 0,
        "keep_daily": 7,
        "keep_weekly": 4,
        "keep_monthly": 6,
        "keep_yearly": 0,
        "keep_within": None,
        "keep_tag_full": True,
        "auto_prune": True,
    },
    "verify": {
        "check_enabled": True,
        "check_cron": "0 5 * * 6",
        "restore_test_cron": "0 6 1 * *",
        "restore_test_cron_enabled": False,
        "read_data_subset": None,
        "verify_paths": [],
    },
    "notify": {"enabled": True, "min_level": "error", "on_success": False, "extra_recipients": []},
}


def deep_merge(base: dict, override: dict) -> dict:
    """override 覆盖 base，嵌套字典逐层合并，列表整体替换。"""
    result = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def atomic_write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".yaml", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            yaml.safe_dump(data, handle, allow_unicode=True, sort_keys=False, default_flow_style=False)
        os.replace(temp_name, path)
    except Exception:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
        raise


# ---------------------------------------------------------------- 应用配置


def load_app_config() -> dict:
    if settings.APP_CONFIG_FILE.exists():
        with open(settings.APP_CONFIG_FILE, "r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        return deep_merge(default_app_config(), data)
    return default_app_config()


def save_app_config(data: dict) -> None:
    atomic_write_yaml(settings.APP_CONFIG_FILE, data)


def ensure_app_config() -> dict:
    if not settings.APP_CONFIG_FILE.exists():
        config = default_app_config()
        save_app_config(config)
        return config
    return load_app_config()


def app_config_mtime() -> float:
    try:
        return settings.APP_CONFIG_FILE.stat().st_mtime
    except OSError:
        return 0.0


# ---------------------------------------------------------------- 任务配置


def task_path(task_id: str) -> Path:
    return settings.TASKS_DIR / f"{task_id}.yaml"


def load_tasks_raw() -> tuple[dict[str, dict], list[str]]:
    """返回 (id -> 原始配置, 解析错误列表)。"""
    tasks: dict[str, dict] = {}
    errors: list[str] = []
    if not settings.TASKS_DIR.exists():
        return tasks, errors
    for file in sorted(settings.TASKS_DIR.glob("*.yaml")):
        try:
            with open(file, "r", encoding="utf-8") as handle:
                data = yaml.safe_load(handle) or {}
            if not isinstance(data, dict):
                raise ValueError("配置内容必须是对象")
            data.setdefault("id", file.stem)
            tasks[file.stem] = data
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{file.name}: {exc}")
    return tasks, errors


def read_task(task_id: str) -> dict | None:
    path = task_path(task_id)
    if not path.exists():
        return None
    with open(path, "r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    data.setdefault("id", task_id)
    return data


def write_task(task_id: str, data: dict) -> None:
    atomic_write_yaml(task_path(task_id), data)


def delete_task_file(task_id: str) -> bool:
    path = task_path(task_id)
    if path.exists():
        path.unlink()
        return True
    return False


def tasks_mtime() -> float:
    try:
        latest = settings.TASKS_DIR.stat().st_mtime
    except OSError:
        return 0.0
    if settings.TASKS_DIR.exists():
        for file in settings.TASKS_DIR.glob("*.yaml"):
            latest = max(latest, file.stat().st_mtime)
    return latest


def signature() -> tuple[float, float]:
    return (app_config_mtime(), tasks_mtime())
