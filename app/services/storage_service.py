"""统一备份位置：设置、影响预览与迁移。"""

from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING

from app.security import path_guard
from app.services.task_service import TaskError, _to_file_dict
from app.storage import config_store, dao

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services


class StorageService:
    def __init__(self, services: "Services") -> None:
        self.services = services

    @property
    def root(self) -> str:
        return str(self.services.app_config["paths"]["backup_root"])

    def summary(self) -> dict:
        tasks = self.services.task_service.list_tasks()
        default_count = sum(1 for task in tasks if task["repository_mode"] == "default")
        root = self.root
        usage = _disk_usage(root)
        return {
            "backup_root": root,
            "writable": _writable(root),
            "free_bytes": usage[0],
            "total_bytes": usage[1],
            "task_count_default": default_count,
            "task_count_custom": len(tasks) - default_count,
        }

    def preview(self, new_root: str) -> dict:
        root = self._validate_new_root(new_root)
        tasks = self.services.task_service.list_tasks()
        affected = []
        unaffected = []
        required = 0
        for task in tasks:
            if task["repository_mode"] == "default":
                old = task["repository_effective"]
                new = _join(root, task["id"])
                size = _dir_size(old)
                required += size
                affected.append({"id": task["id"], "old": old, "new": new, "size_bytes": size})
            else:
                unaffected.append(task["id"])
        free_bytes, _total = _disk_usage(root)
        blocking: list[str] = []
        if path_guard.is_same(root, self.root):
            blocking.append("新位置与当前位置相同")
        return {
            "old_root": self.root,
            "new_root": root,
            "affected": affected,
            "unaffected_custom": unaffected,
            "required_free_bytes": required,
            "target_free_bytes": free_bytes,
            "blocking_errors": blocking,
        }

    def update(self, new_root: str, apply_mode: str = "new_only", dry_run: bool = True) -> dict:
        if apply_mode not in ("new_only", "follow"):
            raise TaskError("apply_mode 只能是 new_only 或 follow", "apply_mode")
        preview = self.preview(new_root)
        if dry_run:
            return preview
        if preview["blocking_errors"]:
            raise TaskError("；".join(preview["blocking_errors"]), "backup_root")

        if apply_mode == "new_only":
            for item in preview["affected"]:
                task = self.services.task_service.get(item["id"])
                payload = _to_file_dict(task)
                payload["repository"] = item["old"]
                self.services.task_service.save(payload, item["id"])
            self._write_root(preview["new_root"])
            result = {"migrated": [], "failed": [], "mode": apply_mode}
        else:
            required = preview["required_free_bytes"]
            if preview["target_free_bytes"] < required * 1.05 and required > 0:
                raise TaskError(
                    f"目标盘剩余 {preview['target_free_bytes']} 字节，不足迁移所需的 {required} 字节", "backup_root"
                )
            moved: list[tuple[str, str]] = []
            failed: list[dict] = []
            for item in preview["affected"]:
                try:
                    if os.path.isdir(item["old"]):
                        os.makedirs(os.path.dirname(item["new"]), exist_ok=True)
                        if os.path.exists(item["new"]) and os.listdir(item["new"]):
                            raise OSError(f"目标已存在且非空：{item['new']}")
                        shutil.move(item["old"], item["new"])
                        moved.append((item["old"], item["new"]))
                except OSError as exc:
                    failed.append({"id": item["id"], "error": str(exc)})
            if failed:
                for old, new in moved:
                    try:
                        shutil.move(new, old)
                    except OSError:
                        continue
                raise TaskError(
                    "迁移失败，已回滚：" + "；".join(f"{item['id']}: {item['error']}" for item in failed[:3]),
                    "backup_root",
                )
            self._write_root(preview["new_root"])
            result = {"migrated": [item["id"] for item in preview["affected"]], "failed": [], "mode": apply_mode}

        self.services.reload_all(force=True)
        dao.add_audit(
            "admin",
            "storage.update",
            "backup_root",
            {"old": preview["old_root"], "new": preview["new_root"], "mode": apply_mode},
        )
        self.services.log_store.warn(
            "storage",
            "storage.root_changed",
            f"统一备份位置已变更：{preview['old_root']} → {preview['new_root']}（{apply_mode}）",
        )
        result.update({"old_root": preview["old_root"], "new_root": preview["new_root"]})
        return result

    # ------------------------------------------------------------ 内部

    def _validate_new_root(self, new_root: str) -> str:
        root = str(new_root or "").strip()
        if not root:
            raise TaskError("统一备份位置不能为空", "backup_root")
        all_sources = [source for task in self.services.task_service.list_tasks() for source in task["source_paths"]]
        try:
            path_guard.validate_backup_root(root, all_sources)
        except path_guard.PathError as exc:
            raise TaskError(str(exc), "backup_root") from None
        return root.rstrip("/\\")

    def _write_root(self, new_root: str) -> None:
        config = config_store.load_app_config()
        config.setdefault("paths", {})["backup_root"] = new_root
        config_store.save_app_config(config)
        try:
            os.makedirs(new_root, exist_ok=True)
        except OSError as exc:
            raise TaskError(f"无法创建备份位置：{exc}", "backup_root") from None


def _join(base: str, child: str) -> str:
    separator = "\\" if os.name == "nt" or "\\" in base else "/"
    return f"{base.rstrip('/\\')}{separator}{child}"


def _disk_usage(path: str) -> tuple[int, int]:
    probe = path
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        usage = shutil.disk_usage(probe)
        return int(usage.free), int(usage.total)
    except OSError:
        return 0, 0


def _writable(path: str) -> bool:
    probe = path
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return os.access(probe, os.W_OK) if probe else False


def _dir_size(path: str, limit: int = 300000) -> int:
    if not os.path.isdir(path):
        return 0
    total = 0
    count = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
            count += 1
            if count >= limit:
                return total
    return total
