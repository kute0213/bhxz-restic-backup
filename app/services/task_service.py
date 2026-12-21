"""任务配置服务：校验、路径解析、原子保存与热重载。

任务模型（v0.5.0）：
  - `schedules`：任务执行计划列表，每项独立配置动作（备份/全量/校验/演练/清理）、cron、模式与参数，可自由增删；
  - `retention.rules`：保留策略列表，每条策略自带保留规则，并可绑定多个定时任务（cron 列表）；
  - 告警不再写在任务里，统一由设置页的全局告警配置控制。
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from typing import TYPE_CHECKING, Any

from app.security import path_guard
from app.storage import config_store, dao
from app.utils import cronutil, snowflake

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
PLAN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SUBSET_PATTERN = re.compile(r"^(\d+(\.\d+)?%|\d+/\d+|\d+(\.\d+)?[kKmMgGtT])$")
SIZE_PATTERN = re.compile(r"^\d+(\.\d+)?[kKmMgGtT](i?[bB])?$")
DURATION_PATTERN = re.compile(r"^\d+[hdwmy]$")
COMPRESSION_MODES = ("auto", "max", "off")
BACKUP_MODES = ("incremental", "full")
READ_MODES = ("vss", "normal")
ACTIONS = ("backup", "check", "restore_test", "forget")
ACTION_NAMES = {
    "backup": "备份",
    "full_backup": "全量备份",
    "check": "仓库校验",
    "restore_test": "恢复演练",
    "forget": "保留清理",
}


class TaskError(ValueError):
    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field


def _as_str(value: Any, field: str, *, max_len: int = 200, allow_empty: bool = False) -> str:
    text = "" if value is None else str(value).strip()
    if not text and not allow_empty:
        raise TaskError(f"{field} 不能为空", field)
    if len(text) > max_len:
        raise TaskError(f"{field} 长度不能超过 {max_len}", field)
    if "\n" in text or "\r" in text:
        raise TaskError(f"{field} 不能包含换行", field)
    return text


def _as_int(value: Any, field: str, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise TaskError(f"{field} 必须是整数", field) from None
    if number < minimum or number > maximum:
        raise TaskError(f"{field} 必须在 {minimum}~{maximum} 之间", field)
    return number


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _str_list(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise TaskError(f"{field} 必须是数组", field)
    result: list[str] = []
    for item in value:
        text = _as_str(item, field, max_len=500)
        if text not in result:
            result.append(text)
    return result


def _validate_cron(cron: str, timezone: str, field: str) -> None:
    try:
        cronutil.validate(cron, timezone)
    except ValueError as exc:
        raise TaskError(str(exc), field) from None
    interval = cronutil.min_interval_seconds(cron, timezone)
    if interval is not None and interval < 300:
        raise TaskError("计划间隔不能小于 5 分钟", field)


class TaskService:
    def __init__(self, services: "Services") -> None:
        self.services = services
        self._tasks: dict[str, dict] = {}
        self._errors: list[str] = []
        self._signature: tuple[float, float] | None = None
        self._loaded = False
        self._lock = threading.RLock()

    # ------------------------------------------------------------ 读取

    def ensure_loaded(self) -> None:
        if not self._loaded:
            self.reload(force=True)

    def reload(self, force: bool = False) -> dict:
        with self._lock:
            signature = config_store.signature()
            if not force and self._loaded and signature == self._signature:
                return {"ok": True, "changed": False, "added": [], "updated": [], "removed": [], "errors": []}

            raw_tasks, parse_errors = config_store.load_tasks_raw()
            tasks: dict[str, dict] = {}
            errors: list[str] = list(parse_errors)
            for task_id, raw in raw_tasks.items():
                try:
                    tasks[task_id] = self._normalize(raw, task_id, tasks)
                except (TaskError, path_guard.PathError, ValueError) as exc:
                    errors.append(f"{task_id}: {exc}")

            if errors:
                self.services.log_store.error(
                    "config",
                    "config.reload_failed",
                    "配置重载失败，保留旧配置：" + "；".join(errors[:5]),
                )
                return {
                    "ok": False,
                    "changed": False,
                    "added": [],
                    "updated": [],
                    "removed": [],
                    "errors": errors,
                }

            old_ids = set(self._tasks)
            new_ids = set(tasks)
            added = sorted(new_ids - old_ids)
            removed = sorted(old_ids - new_ids)
            updated = sorted(
                task_id
                for task_id in new_ids & old_ids
                if _fingerprint(tasks[task_id]) != _fingerprint(self._tasks[task_id])
            )

            self._tasks = tasks
            self._errors = []
            self._signature = signature
            self._loaded = True

            for task_id, task in tasks.items():
                dao.upsert_task_index(
                    task_id,
                    task["name"],
                    task["enabled"],
                    task["repository_effective"],
                    task["password_file_effective"],
                    _fingerprint(task),
                    task.get("config_mtime") or 0.0,
                )
            for task_id in removed:
                dao.delete_task_index(task_id)

            if added or removed or updated:
                self.services.log_store.info(
                    "config",
                    "config.reloaded",
                    f"配置已重载：新增 {len(added)}，更新 {len(updated)}，移除 {len(removed)}",
                )
            return {
                "ok": True,
                "changed": bool(added or removed or updated),
                "added": added,
                "updated": updated,
                "removed": removed,
                "errors": [],
            }

    def list_tasks(self) -> list[dict]:
        self.ensure_loaded()
        with self._lock:
            return [dict(task) for _, task in sorted(self._tasks.items())]

    def get(self, task_id: str) -> dict:
        self.ensure_loaded()
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                raise TaskError(f"任务不存在：{task_id}", "id")
            return dict(task)

    def exists(self, task_id: str) -> bool:
        self.ensure_loaded()
        with self._lock:
            return task_id in self._tasks

    @property
    def errors(self) -> list[str]:
        return list(self._errors)

    def next_task_id(self) -> str:
        return snowflake.next_task_id()

    # ------------------------------------------------------------ 校验

    def _normalize(self, raw: dict, task_id: str, others: dict[str, dict]) -> dict:
        app_config = self.services.app_config
        paths_cfg = app_config["paths"]
        backup_root = str(paths_cfg["backup_root"])
        passwords_root = str(paths_cfg["passwords_root"])
        timezone = str(app_config["app"]["timezone"])

        resolved_id = _as_str(raw.get("id") or task_id or self.next_task_id(), "id", max_len=40)
        if not ID_PATTERN.match(resolved_id):
            raise TaskError("id 只能是小写字母、数字与短横线，长度 2~40", "id")
        if task_id and resolved_id != task_id:
            raise TaskError("id 必须与文件名一致，创建后不可修改", "id")

        name = _as_str(raw.get("name"), "name", max_len=80)
        description = str(raw.get("description") or "").strip()[:500]
        enabled = _as_bool(raw.get("enabled"), True)

        sources_raw = raw.get("source_paths") or []
        if not isinstance(sources_raw, list) or not sources_raw:
            raise TaskError("至少需要一个源路径", "source_paths")
        sources: list[str] = []
        for index, item in enumerate(sources_raw):
            text = _as_str(item, f"source_paths[{index}]", max_len=500)
            try:
                path_guard.validate_source_path(text)
            except path_guard.PathError as exc:
                raise TaskError(str(exc), f"source_paths[{index}]") from None
            if any(path_guard.is_same(text, existing) for existing in sources):
                raise TaskError(f"源路径重复：{text}", f"source_paths[{index}]")
            sources.append(text)

        repository_raw = raw.get("repository")
        repository = str(repository_raw).strip() if repository_raw not in (None, "") else None
        if repository and not path_guard.is_absolute(repository):
            raise TaskError("自定义仓库路径必须是绝对路径", "repository")

        password_raw = raw.get("password_file")
        password_file = str(password_raw).strip() if password_raw not in (None, "") else None
        if password_file and not path_guard.is_absolute(password_file):
            raise TaskError("密码文件必须是绝对路径", "password_file")

        excludes = _str_list(raw.get("exclude_patterns"), "exclude_patterns")
        tags = [tag for tag in _str_list(raw.get("tags"), "tags") if tag.lower() != "full"]
        for tag in tags:
            if re.search(r"\s", tag):
                raise TaskError(f"标签不能包含空格：{tag}", "tags")

        host_raw = raw.get("host")
        host = str(host_raw).strip() if host_raw not in (None, "") else None
        if host:
            host = _as_str(host, "host", max_len=120)
            if re.search(r"\s", host):
                raise TaskError("主机标识不能包含空白字符", "host")

        queue_timeout_raw = raw.get("queue_timeout_minutes")
        queue_timeout = (
            None
            if queue_timeout_raw in (None, "")
            else _as_int(queue_timeout_raw, "queue_timeout_minutes", 1, 1440)
        )

        backup_raw = raw.get("backup") or {}
        mode = str(backup_raw.get("mode") or "incremental").strip().lower()
        if mode not in BACKUP_MODES:
            raise TaskError("backup.mode 只能是 incremental 或 full", "backup.mode")
        read_mode_raw = str(backup_raw.get("read_mode") or "").strip().lower()
        if read_mode_raw and read_mode_raw not in READ_MODES:
            raise TaskError("backup.read_mode 只能是 vss 或 normal", "backup.read_mode")
        read_mode = read_mode_raw or None
        compression = str(backup_raw.get("compression") or "auto").strip().lower()
        if compression not in COMPRESSION_MODES:
            raise TaskError("backup.compression 只能是 auto / max / off", "backup.compression")
        exclude_larger = str(backup_raw.get("exclude_larger") or "").strip() or None
        if exclude_larger and not SIZE_PATTERN.match(exclude_larger):
            raise TaskError("backup.exclude_larger 格式应形如 50M、2G、512K", "backup.exclude_larger")
        exclude_if_present = _str_list(backup_raw.get("exclude_if_present"), "backup.exclude_if_present")
        for marker in exclude_if_present:
            if "/" in marker or "\\" in marker:
                raise TaskError(
                    f"backup.exclude_if_present 只能是文件名：{marker}", "backup.exclude_if_present"
                )
        backup = {
            "mode": mode,
            "read_mode": read_mode,
            "compression": compression,
            "one_file_system": _as_bool(backup_raw.get("one_file_system"), False),
            "exclude_caches": _as_bool(backup_raw.get("exclude_caches"), False),
            "exclude_larger": exclude_larger,
            "exclude_if_present": exclude_if_present,
            "read_concurrency": _as_int(
                backup_raw.get("read_concurrency", 0), "backup.read_concurrency", 0, 64
            ),
            "skip_if_unchanged": _as_bool(backup_raw.get("skip_if_unchanged"), False),
        }

        schedules = self._normalize_schedules(raw, timezone)
        retention = self._normalize_retention(raw, timezone)

        # ---- 路径解析：留空则落到统一备份位置 / 密码目录 ----
        if repository:
            repository_effective = repository
        else:
            repository_effective = _join(backup_root, resolved_id)
        if password_file:
            password_file_effective = password_file
        else:
            password_file_effective = _join(passwords_root, f"{resolved_id}.key")

        try:
            path_guard.validate_repository(repository_effective, sources)
        except path_guard.PathError as exc:
            raise TaskError(f"{exc}；请修改统一备份位置或改用自定义目录", "repository") from None
        if path_guard.is_drive_root(password_file_effective):
            raise TaskError("密码文件不能指向盘符根目录", "password_file")

        for other_id, other in others.items():
            if other_id == resolved_id:
                continue
            if path_guard.is_same(repository_effective, other["repository_effective"]):
                raise TaskError(
                    f"仓库路径与其他任务重复：{other_id} -> {repository_effective}", "repository"
                )

        try:
            mtime = config_store.task_path(resolved_id).stat().st_mtime
        except OSError:
            mtime = time.time()

        return {
            "id": resolved_id,
            "name": name,
            "description": description,
            "enabled": enabled,
            "host": host,
            "queue_timeout_minutes": queue_timeout,
            "repository": repository,
            "repository_effective": repository_effective,
            "repository_mode": "custom" if repository else "default",
            "password_file": password_file,
            "password_file_effective": password_file_effective,
            "source_paths": sources,
            "exclude_patterns": excludes,
            "tags": tags,
            "backup": backup,
            "schedules": schedules,
            "retention": retention,
            "config_mtime": mtime,
        }

    # ------------------------------------------------------------ 计划列表

    def _normalize_schedules(self, raw: dict, timezone: str) -> list[dict]:
        items = raw.get("schedules")
        if not isinstance(items, list) or not items:
            items = _legacy_schedules(raw)

        schedules: list[dict] = []
        used: set[str] = set()
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise TaskError(f"schedules[{index}] 必须是对象", f"schedules[{index}]")
            field = f"schedules[{index}]"
            action = str(item.get("action") or "backup").strip().lower()
            # 兼容旧配置：全量/增量不再是独立动作，统一按任务的 backup.mode 执行
            if action in ("full_backup", "incremental", "full"):
                action = "backup"
            if action not in ACTIONS:
                raise TaskError(f"动作只能是 {' / '.join(ACTIONS)}", f"{field}.action")
            cron = _as_str(item.get("cron"), f"{field}.cron", max_len=120)
            tz = str(item.get("timezone") or timezone).strip() or timezone
            _validate_cron(cron, tz, f"{field}.cron")

            plan_id = str(item.get("id") or "").strip()
            if not PLAN_ID_PATTERN.match(plan_id) or plan_id in used:
                plan_id = snowflake.next_str()
            used.add(plan_id)

            subset = str(item.get("read_data_subset") or "").strip() or None
            if subset and not SUBSET_PATTERN.match(subset):
                raise TaskError("抽样比例格式应为 5% 或 1/3 或 256M", f"{field}.read_data_subset")

            schedules.append(
                {
                    "id": plan_id,
                    "name": str(item.get("name") or "").strip()[:80]
                    or f"{ACTION_NAMES[action]} {index + 1}",
                    "enabled": _as_bool(item.get("enabled"), True),
                    "action": action,
                    "cron": cron,
                    "timezone": tz,
                    "read_data_subset": subset,
                    "prune": _as_bool(item.get("prune"), True),
                    "verify_paths": _str_list(item.get("verify_paths"), f"{field}.verify_paths"),
                }
            )
        return schedules

    # ------------------------------------------------------------ 保留策略

    def _normalize_retention(self, raw: dict, timezone: str) -> dict:
        retention_raw = raw.get("retention") or {}
        rules_raw = retention_raw.get("rules")
        if not isinstance(rules_raw, list) or not rules_raw:
            rules_raw = [retention_raw] if retention_raw and "rules" not in retention_raw else []

        rules: list[dict] = []
        used: set[str] = set()
        for index, item in enumerate(rules_raw):
            if not isinstance(item, dict):
                raise TaskError(f"retention.rules[{index}] 必须是对象", f"retention.rules[{index}]")
            field = f"retention.rules[{index}]"
            keep_within = str(item.get("keep_within") or "").strip() or None
            if keep_within and not DURATION_PATTERN.match(keep_within):
                raise TaskError("keep_within 格式应形如 30d、12h、2y", f"{field}.keep_within")
            keep = {
                "keep_last": _as_int(item.get("keep_last", 0), f"{field}.keep_last", 0, 3650),
                "keep_hourly": _as_int(item.get("keep_hourly", 0), f"{field}.keep_hourly", 0, 8760),
                "keep_daily": _as_int(item.get("keep_daily", 0), f"{field}.keep_daily", 0, 3650),
                "keep_weekly": _as_int(item.get("keep_weekly", 0), f"{field}.keep_weekly", 0, 3650),
                "keep_monthly": _as_int(item.get("keep_monthly", 0), f"{field}.keep_monthly", 0, 3650),
                "keep_yearly": _as_int(item.get("keep_yearly", 0), f"{field}.keep_yearly", 0, 100),
            }
            if not any(keep.values()) and not keep_within:
                raise TaskError(
                    "保留策略至少需要一条规则（keep_last/hourly/daily/weekly/monthly/yearly 或 keep_within）",
                    f"{field}.keep_daily",
                )

            schedule_items = item.get("schedules") or []
            if not isinstance(schedule_items, list):
                raise TaskError(f"{field}.schedules 必须是数组", f"{field}.schedules")
            bound: list[dict] = []
            for sub_index, sub in enumerate(schedule_items):
                sub_field = f"{field}.schedules[{sub_index}]"
                if isinstance(sub, str):
                    sub = {"cron": sub}
                if not isinstance(sub, dict):
                    raise TaskError(f"{sub_field} 必须是对象或 cron 字符串", sub_field)
                cron = _as_str(sub.get("cron"), f"{sub_field}.cron", max_len=120)
                tz = str(sub.get("timezone") or timezone).strip() or timezone
                _validate_cron(cron, tz, f"{sub_field}.cron")
                bound.append({"cron": cron, "timezone": tz})

            rule_id = str(item.get("id") or "").strip()
            if not PLAN_ID_PATTERN.match(rule_id) or rule_id in used:
                rule_id = snowflake.next_str()
            used.add(rule_id)

            rules.append(
                {
                    "id": rule_id,
                    "name": str(item.get("name") or "").strip()[:80] or f"保留策略 {index + 1}",
                    "enabled": _as_bool(item.get("enabled"), True),
                    **keep,
                    "keep_within": keep_within,
                    "keep_tag_full": _as_bool(item.get("keep_tag_full"), True),
                    "auto_prune": _as_bool(item.get("auto_prune"), True),
                    "run_after_backup": _as_bool(item.get("run_after_backup"), True),
                    "schedules": bound,
                }
            )
        return {"rules": rules}

    def validate(self, payload: dict, task_id: str | None = None) -> dict:
        self.ensure_loaded()
        with self._lock:
            others = dict(self._tasks)
            if task_id:
                others.pop(task_id, None)
            normalized_id = task_id or str(payload.get("id") or "").strip()
            return self._normalize({**payload, "id": normalized_id}, normalized_id, others)

    # ------------------------------------------------------------ 写入

    def save(self, payload: dict, task_id: str | None = None) -> dict:
        task = self.validate(payload, task_id)
        try:
            created = path_guard.ensure_password_file(task["password_file_effective"])
        except OSError as exc:
            raise TaskError(f"无法创建密码文件：{exc}", "password_file") from None

        config_store.write_task(task["id"], _to_file_dict(task))
        self.reload(force=True)
        self.services.scheduler_service.sync()

        actor = "admin"
        dao.add_audit(
            actor,
            "task.create" if task_id is None else "task.update",
            task["id"],
            {"repository": task["repository_effective"], "password_file_created": created},
        )
        self.services.log_store.info(
            "config",
            "task.saved",
            f"任务已保存：{task['id']}（仓库 {task['repository_effective']}）",
            task_id=task["id"],
        )
        return self.get(task["id"])

    def set_enabled(self, task_id: str, enabled: bool) -> dict:
        current = self.get(task_id)
        payload = _to_file_dict(current)
        payload["enabled"] = bool(enabled)
        return self.save(payload, task_id)

    def delete(self, task_id: str) -> None:
        self.get(task_id)
        config_store.delete_task_file(task_id)
        dao.delete_task_index(task_id)
        self.reload(force=True)
        self.services.scheduler_service.sync()
        dao.add_audit("admin", "task.delete", task_id, {})
        self.services.log_store.warn("config", "task.deleted", f"任务已删除：{task_id}", task_id=task_id)

    # ------------------------------------------------------------ 其他

    def default_paths(self) -> dict:
        app_config = self.services.app_config
        return {
            "backup_root": app_config["paths"]["backup_root"],
            "passwords_root": app_config["paths"]["passwords_root"],
            "temp_root": app_config["paths"]["temp_root"],
        }

    def suggest_repository(self, task_id: str) -> str:
        return _join(self.services.app_config["paths"]["backup_root"], task_id or "<task-id>")


def _legacy_schedules(raw: dict) -> list[dict]:
    """把 v0.4.x 的 schedule/full_backup/verify 字段翻译成计划列表。"""
    plans: list[dict] = []
    schedule = raw.get("schedule") or {}
    backup = raw.get("backup") or {}
    if isinstance(schedule, dict) and schedule.get("cron"):
        plans.append(
            {
                "name": "默认备份计划",
                "action": "backup",
                "cron": schedule["cron"],
                "timezone": schedule.get("timezone"),
                "mode": backup.get("mode") or "incremental",
            }
        )
    full = raw.get("full_backup") or {}
    if isinstance(full, dict) and full.get("enabled") and full.get("cron"):
        plans.append(
            {
                "name": "全量基线计划",
                "action": "full_backup",
                "cron": full["cron"],
                "timezone": schedule.get("timezone") if isinstance(schedule, dict) else None,
                "mode": "full",
            }
        )
    verify = raw.get("verify") or {}
    if isinstance(verify, dict):
        if verify.get("check_enabled", True) and verify.get("check_cron"):
            plans.append(
                {
                    "name": "仓库校验计划",
                    "action": "check",
                    "cron": verify["check_cron"],
                    "timezone": schedule.get("timezone") if isinstance(schedule, dict) else None,
                    "read_data_subset": verify.get("read_data_subset"),
                }
            )
        if verify.get("restore_test_cron_enabled") and verify.get("restore_test_cron"):
            plans.append(
                {
                    "name": "恢复演练计划",
                    "action": "restore_test",
                    "cron": verify["restore_test_cron"],
                    "timezone": schedule.get("timezone") if isinstance(schedule, dict) else None,
                    "verify_paths": verify.get("verify_paths") or [],
                }
            )
    return plans


def _join(base: str, child: str) -> str:
    separator = "\\" if re.match(r"^[A-Za-z]:[\\/]", base) or "\\" in base else "/"
    return f"{base.rstrip('/\\')}{separator}{child}"


def _fingerprint(task: dict) -> str:
    keys = ("name", "enabled", "repository", "password_file", "source_paths", "exclude_patterns", "tags")
    payload = "|".join(str(task.get(key)) for key in keys)
    payload += str(task.get("host")) + str(task.get("backup"))
    payload += str(task.get("schedules")) + str(task.get("retention"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _to_file_dict(task: dict) -> dict:
    return {
        "id": task["id"],
        "name": task["name"],
        "description": task.get("description") or "",
        "enabled": bool(task["enabled"]),
        "repository": task.get("repository"),
        "password_file": task.get("password_file"),
        "source_paths": list(task["source_paths"]),
        "exclude_patterns": list(task["exclude_patterns"]),
        "tags": list(task["tags"]),
        "host": task.get("host"),
        "queue_timeout_minutes": task.get("queue_timeout_minutes"),
        "backup": dict(task.get("backup") or {}),
        "schedules": [dict(item) for item in task.get("schedules") or []],
        "retention": {"rules": [dict(item) for item in (task.get("retention") or {}).get("rules") or []]},
    }
