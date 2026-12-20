"""恢复编排：显式目标校验、临时目录默认、可选拍平目录、可选校验后清理。"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from typing import TYPE_CHECKING

from app.core import errors
from app.core import repository
from app.core import restore as core_restore
from app.core.errors import ResticError
from app.security import path_guard
from app.services.task_service import TaskError
from app.storage import dao
from app.utils.proclock import LockBusy, TaskLock
from app.utils.timeutil import now_iso

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services


class RestoreService:
    def __init__(self, services: "Services") -> None:
        self.services = services

    def start(
        self,
        task_id: str,
        snapshot_id: str,
        target_dir: str | None = None,
        include_paths: list[str] | None = None,
        overwrite: str = "always",
        cleanup_after: bool = False,
        trigger: str = "manual",
        strip_components: bool = True,
    ) -> dict:
        task = self.services.task_service.get(task_id)
        snapshot = (snapshot_id or "latest").strip()
        if overwrite not in ("always", "never"):
            raise TaskError("overwrite 只能是 always 或 never", "overwrite")

        created_temp = False
        if target_dir:
            sources = [source for item in self.services.task_service.list_tasks() for source in item["source_paths"]]
            repos = [item["repository_effective"] for item in self.services.task_service.list_tasks()]
            target = path_guard.validate_restore_target(target_dir, sources, repos)
        else:
            target = os.path.join(
                str(self.services.app_config["paths"]["temp_root"]), f"restore-{uuid.uuid4().hex[:10]}"
            )
            created_temp = True

        if overwrite == "never" and os.path.isdir(target) and os.listdir(target):
            raise TaskError("目标目录非空，已按 overwrite=never 拒绝恢复", "target_dir")

        run_id = dao.create_run(task_id, "restore", trigger)
        cancel_event = threading.Event()
        self.services.cancel_events[run_id] = cancel_event
        self.services.executor.submit(
            self._execute,
            task_id,
            run_id,
            snapshot,
            target,
            include_paths or [],
            cleanup_after and created_temp,
            bool(strip_components),
            overwrite,
            cancel_event,
        )
        return {"run_id": run_id, "target_dir": target, "created_temp": created_temp}

    def _execute(
        self,
        task_id: str,
        run_id: int,
        snapshot_id: str,
        target: str,
        include_paths: list[str],
        cleanup_after: bool,
        strip_components: bool,
        overwrite: str,
        cancel_event: threading.Event,
    ) -> None:
        log = self.services.log_store
        started = time.time()
        temp_root = str(self.services.app_config["paths"]["temp_root"])
        staging = (
            os.path.join(temp_root, f"restore-stage-{uuid.uuid4().hex[:10]}") if strip_components else None
        )
        task = None
        try:
            task = self.services.task_service.get(task_id)
            ctx = self.services.restic_context(task)
            with TaskLock(task_id, wait=600):
                dao.update_run(run_id, status="running", started_at=now_iso())
                if not repository.repo_exists(ctx):
                    raise ResticError("REPO_MISSING", "仓库不存在，无法恢复")
                log.info(
                    "restore",
                    "restore.start",
                    f"开始恢复：{task_id} 快照 {snapshot_id} → {target}"
                    + ("（恢复到暂存目录后拍平）" if staging else ""),
                    task_id=task_id,
                    run_id=run_id,
                )
                restore_root = staging or target
                os.makedirs(restore_root, exist_ok=True)
                result = core_restore.run_restore(
                    ctx, snapshot_id, restore_root, include_paths, cancel_event=cancel_event
                )
                if result.canceled:
                    raise ResticError("CANCELED", "恢复被手动取消")
                if result.timed_out:
                    raise ResticError("TIMEOUT", "恢复超时")
                if result.exit_code != 0:
                    raise errors.classify(result.exit_code, result.stderr, result.stdout)

                source_roots: list[str] = []
                if staging:
                    snapshot_paths = repository.snapshot_paths(ctx, snapshot_id) or task["source_paths"]
                    source_roots = snapshot_paths
                    os.makedirs(target, exist_ok=True)
                    _flatten(staging, target, source_roots, overwrite)

                file_count = _count_files(target)
                dao.update_run(
                    run_id,
                    status="success",
                    finished_at=now_iso(),
                    exit_code=0,
                    duration_ms=result.duration_ms,
                    detail=json.dumps(
                        {
                            "snapshot_id": snapshot_id,
                            "target_dir": target,
                            "include_paths": include_paths,
                            "file_count": file_count,
                            "cleaned": cleanup_after,
                            "strip_components": bool(staging),
                            "source_roots": source_roots,
                        },
                        ensure_ascii=False,
                    ),
                )
                log.info(
                    "restore",
                    "restore.done",
                    f"恢复完成：{task_id} → {target}，共 {file_count} 个文件"
                    + ("（已剥离源路径前缀）" if staging else ""),
                    task_id=task_id,
                    run_id=run_id,
                )
                if cleanup_after:
                    _safe_rmtree(target, temp_root)
        except LockBusy as exc:
            self._fail(run_id, "BUSY", str(exc), started, task, task_id)
        except ResticError as exc:
            self._fail(run_id, exc.code, f"{exc.message}｜{exc.hint}" if exc.hint else exc.message, started, task, task_id)
        except Exception as exc:  # noqa: BLE001
            log.error(
                "restore", "restore.exception", f"恢复异常：{type(exc).__name__}: {exc}", task_id=task_id, run_id=run_id
            )
            self._fail(run_id, "INTERNAL", str(exc), started, task, task_id)
        finally:
            if staging:
                _safe_rmtree(staging, temp_root)
            self.services.cancel_events.pop(run_id, None)

    def _fail(
        self,
        run_id: int,
        code: str,
        message: str,
        started: float,
        task: dict | None,
        task_id: str,
    ) -> None:
        dao.update_run(
            run_id,
            status="failed",
            finished_at=now_iso(),
            error_code=code,
            error_message=message[:800],
            duration_ms=int((time.time() - started) * 1000),
        )
        self.services.log_store.error(
            "restore",
            "restore.failed",
            f"恢复失败：{task_id} [{code}] {message}",
            task_id=task_id,
            run_id=run_id,
        )
        run = dao.get_run(run_id)
        if run:
            if task is None:
                try:
                    task = self.services.task_service.get(task_id)
                except Exception:  # noqa: BLE001
                    task = {
                        "id": task_id,
                        "name": task_id,
                        "repository_effective": "-",
                        "notify": {"enabled": True, "min_level": "error", "extra_recipients": []},
                    }
            self.services.alert_service.evaluate_run(run, task)


def _source_parts(path: str) -> list[str]:
    """把 Windows / POSIX 绝对路径拆成 restic 恢复后的相对目录层级。"""
    text = str(path).replace("\\", "/").strip()
    return [part for part in text.split("/") if part]


def _candidate_roots(staging: str, source_paths: list[str]) -> list[str]:
    """计算暂存目录里每个源根的位置。

    restic 在 Windows 上把 `C:\\Users\\a` 恢复成 `<target>/C/Users/a`（盘符去掉冒号），
    这里同时尝试带冒号与不带冒号两种写法，命中哪个用哪个。
    """
    roots: list[str] = []
    for path in source_paths:
        parts = _source_parts(path)
        if not parts:
            continue
        variants = [parts]
        if re.match(r"^[A-Za-z]:$", parts[0]):
            variants.append([parts[0].rstrip(":"), *parts[1:]])
        for variant in variants:
            candidate = os.path.join(staging, *variant)
            if os.path.isdir(candidate):
                roots.append(candidate)
                break
    return roots


def _flatten(staging: str, target: str, source_paths: list[str], overwrite: str) -> None:
    """把暂存目录里各源根的子项搬进目标目录，剥离 C/Users 之类前缀。

    找不到源根时退化为搬运暂存目录顶层内容。
    """
    roots = _candidate_roots(staging, source_paths)
    if not roots:
        roots = [staging]
    for root in roots:
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            _merge_move(os.path.join(root, name), os.path.join(target, name), overwrite)


def _merge_move(source: str, destination: str, overwrite: str) -> None:
    """把 source 合并到 destination：目录递归合并，文件按 overwrite 策略处理。"""
    if _is_same_or_child(source, destination):
        return
    if os.path.exists(destination) and not os.path.isdir(destination):
        if overwrite == "never":
            return
        os.remove(destination)
    if os.path.isdir(source) and not os.path.islink(source):
        os.makedirs(destination, exist_ok=True)
        for name in os.listdir(source):
            _merge_move(os.path.join(source, name), os.path.join(destination, name), overwrite)
        try:
            os.rmdir(source)
        except OSError:
            pass
        return
    if os.path.exists(destination):
        if overwrite == "never":
            return
        if os.path.isdir(destination) and not os.path.islink(destination):
            shutil.rmtree(destination, ignore_errors=True)
        else:
            os.remove(destination)
    os.makedirs(os.path.dirname(destination) or ".", exist_ok=True)
    shutil.move(source, destination)


def _is_same_or_child(source: str, destination: str) -> bool:
    real_source = os.path.realpath(source)
    real_destination = os.path.realpath(destination)
    return real_source == real_destination or real_source.startswith(real_destination + os.sep)


def _count_files(root: str) -> int:
    total = 0
    for _root, _dirs, files in os.walk(root):
        total += len(files)
        if total > 300000:
            break
    return total


def _safe_rmtree(target: str, temp_root: str) -> None:
    """只允许删除 temp_root 之下的目录。"""
    try:
        real_target = os.path.realpath(target)
        real_temp = os.path.realpath(temp_root)
        if real_target.startswith(real_temp + os.sep):
            shutil.rmtree(real_target, ignore_errors=True)
    except OSError:
        pass
