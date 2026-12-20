"""自动升级：补齐配置文件缺省键、初始化/迁移数据库、确保目录存在。

设计约束：
  1. 幂等：重复执行不会产生任何变化；
  2. 只补缺失键，绝不覆盖用户已经填写的值；
  3. 不触碰 `data/repos`、`data/passwords` 等业务数据，只做结构与默认值补齐。

入口：
  - `python cli.py upgrade [--dry-run]` 手动执行；
  - `bootstrap.prepare()` 会调用一次，因此所有 CLI 命令与面板启动前都会自动执行。
"""

from __future__ import annotations

from pathlib import Path

import yaml

from app import settings
from app.settings import default_app_config
from app.storage import config_store, sqlite
from app.storage.config_store import DEFAULT_TASK

# 配置文件结构版本：新增默认键或数据库列时 +1
CURRENT_CONFIG_VERSION = 2


def _missing_paths(default: dict, current: dict, prefix: str = "") -> list[str]:
    """递归找出 current 相对 default 缺失的键路径（点号分隔）。"""
    missing: list[str] = []
    for key, value in default.items():
        path = f"{prefix}{key}"
        if key not in current:
            missing.append(path)
            continue
        if isinstance(value, dict) and isinstance(current.get(key), dict):
            missing.extend(_missing_paths(value, current[key], f"{path}."))
    return missing


def _read_yaml(path: Path) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001 - 解析失败交给任务加载阶段报错，不在升级里中断
        return None
    return data if isinstance(data, dict) else None


def ensure_app_config(dry_run: bool = False) -> list[str]:
    """补齐 app.yaml 缺失键并同步配置版本号。返回缺失键列表。"""
    default = default_app_config()
    default["version"] = CURRENT_CONFIG_VERSION
    raw = _read_yaml(settings.APP_CONFIG_FILE)
    if raw is None:
        if not dry_run:
            config_store.save_app_config(default)
        return ["<新建 app.yaml>"] if not settings.APP_CONFIG_FILE.exists() else []

    missing = _missing_paths(default, raw)
    version = int(raw.get("version") or 0)
    if version < CURRENT_CONFIG_VERSION:
        missing.append("version")
    if missing and not dry_run:
        merged = config_store.deep_merge(default, raw)
        merged["version"] = max(version, CURRENT_CONFIG_VERSION)
        config_store.save_app_config(merged)
    return missing


def ensure_task_configs(dry_run: bool = False) -> dict[str, list[str]]:
    """为每个任务配置补齐缺失键（只补不覆盖）。返回 任务ID -> 缺失键列表。"""
    changed: dict[str, list[str]] = {}
    if not settings.TASKS_DIR.exists():
        return changed
    for path in sorted(settings.TASKS_DIR.glob("*.yaml")):
        raw = _read_yaml(path)
        if raw is None:
            continue
        missing = _missing_paths(DEFAULT_TASK, raw)
        if not missing:
            continue
        changed[path.stem] = missing
        if not dry_run:
            config_store.atomic_write_yaml(path, config_store.deep_merge(DEFAULT_TASK, raw))
    return changed


def ensure_database(dry_run: bool = False) -> dict:
    """初始化 SQLite 表结构，并按需为 DuckDB 日志表补列。"""
    status = {"sqlite": False, "duckdb": False, "error": None}
    if dry_run:
        status["sqlite"] = settings.DB_FILE.exists()
        status["duckdb"] = settings.DUCKDB_FILE.exists()
        return status

    sqlite.init_db()
    status["sqlite"] = True

    from app.observability.sinks import DuckDBSink

    sink = DuckDBSink(settings.DUCKDB_FILE)
    sink.open()
    status["duckdb"] = sink.ready
    status["error"] = sink.error
    sink.close()
    return status


def run(dry_run: bool = False) -> dict:
    """执行一次完整升级，返回摘要（供 CLI 打印与日志记录）。"""
    settings.ensure_dirs()
    app_missing = ensure_app_config(dry_run)
    task_missing = ensure_task_configs(dry_run)
    database = ensure_database(dry_run)
    return {
        "config_version": CURRENT_CONFIG_VERSION,
        "dry_run": dry_run,
        "app_config": app_missing,
        "tasks": task_missing,
        "database": database,
        "changed": bool(app_missing or task_missing),
    }
