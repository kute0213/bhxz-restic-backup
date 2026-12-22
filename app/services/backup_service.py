"""备份编排：仓库探测/初始化、restic backup、进度、统计与后续动作。"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from typing import TYPE_CHECKING

from app.core import backup as core_backup
from app.core import errors, repository
from app.core.errors import ResticError
from app.security import path_guard
from app.services.task_service import TaskError
from app.storage import dao
from app.utils.proclock import LockBusy, TaskLock
from app.utils.timeutil import now_iso

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services


class BackupService:
    def __init__(self, services: "Services") -> None:
        self.services = services

    # ------------------------------------------------------------ 触发

    def start(self, task_id: str, trigger: str = "manual", full: bool | None = None) -> int:
        task = self.services.task_service.get(task_id)
        if trigger == "schedule" and not task["enabled"]:
            raise TaskError(f"任务已禁用：{task_id}", "enabled")
        if full is None:
            full = (task.get("backup") or {}).get("mode") == "full"
        kind = "full" if full else "backup"
        run_id = dao.create_run(task_id, kind, trigger)
        cancel_event = threading.Event()
        self.services.cancel_events[run_id] = cancel_event
        self.services.progress[run_id] = {
            "phase": "queued",
            "percent_done": 0.0,
            "files_done": 0,
            "bytes_done": 0,
            "total_files": 0,
            "total_bytes": 0,
        }
        self.services.executor.submit(self._execute, task_id, run_id, full, cancel_event)
        return run_id

    def cancel(self, run_id: int) -> bool:
        event = self.services.cancel_events.get(run_id)
        if not event:
            return False
        event.set()
        return True

    # ------------------------------------------------------------ 执行

    def _execute(self, task_id: str, run_id: int, full: bool, cancel_event: threading.Event) -> None:
        log = self.services.log_store
        started = time.time()
        gate_held = False
        vss_held = False
        task = None
        try:
            task = self.services.task_service.get(task_id)
            ctx = self.services.restic_context(task)
            with TaskLock(task_id):
                queue_timeout = self.queue_timeout_seconds(task)
                vss = ctx.windows_snapshot_enabled()
                log.info(
                    "backup",
                    "backup.queued",
                    f"进入排队：{task_id}（排队超时 {queue_timeout // 60} 分钟，"
                    f"{'VSS 独占' if vss else '普通'}槽位）",
                    task_id=task_id,
                    run_id=run_id,
                )

                # 排队取槽位：VSS 备份先拿独占槽位（固定 1），再拿通用并发槽位；
                # 两者共用同一个排队超时，超时按 QUEUE_TIMEOUT 失败。
                deadline = time.time() + queue_timeout
                if vss:
                    if not self.services.vss_gate.acquire(timeout=queue_timeout):
                        raise ResticError(
                            "QUEUE_TIMEOUT",
                            f"排队超过 {queue_timeout // 60} 分钟：VSS 快照槽位被占用"
                            "（同一时刻只允许一个 VSS 备份）",
                        )
                    vss_held = True
                remaining = max(1.0, deadline - time.time())
                if not self.services.gate.acquire(timeout=remaining):
                    raise ResticError(
                        "QUEUE_TIMEOUT",
                        f"排队超过 {queue_timeout // 60} 分钟未获得执行槽位，请降低并发或错开备份时间",
                    )
                gate_held = True

                dao.update_run(run_id, status="running", started_at=now_iso())
                self.services.progress[run_id] = {
                    "phase": "starting",
                    "percent_done": 0.0,
                    "files_done": 0,
                    "bytes_done": 0,
                    "total_files": 0,
                    "total_bytes": 0,
                    "vss": vss,
                }
                log.info(
                    "backup",
                    "backup.start",
                    f"开始备份：{task_id} → {ctx.repository}" + ("（VSS 独占执行）" if vss else ""),
                    task_id=task_id,
                    run_id=run_id,
                    extra={"trigger": "full" if full else "backup", "sources": task["source_paths"], "vss": vss},
                )

                self._check_disk_space(ctx, task)
                if not repository.repo_exists(ctx):
                    init_result = repository.init_repo(ctx)
                    if init_result.exit_code != 0:
                        raise errors.classify(init_result.exit_code, init_result.stderr, init_result.stdout)
                    log.info(
                        "backup",
                        "repo.initialized",
                        f"仓库已初始化：{ctx.repository}",
                        task_id=task_id,
                        run_id=run_id,
                    )

                if not os.path.exists(task["password_file_effective"]):
                    path_guard.ensure_password_file(task["password_file_effective"])

                tags = list(task["tags"]) + (["full"] if full else [])
                last_write = [0.0]

                def on_progress(parsed) -> None:
                    snapshot = parsed.progress.as_dict()
                    snapshot["phase"] = "running"
                    snapshot["current_files"] = parsed.progress.current_files
                    self.services.progress[run_id] = snapshot
                    if time.time() - last_write[0] >= 3:
                        last_write[0] = time.time()
                        dao.update_run(run_id, total_bytes_processed=snapshot["bytes_done"])

                result, parsed = core_backup.run_backup(
                    ctx,
                    task["source_paths"],
                    tags,
                    task["exclude_patterns"],
                    task.get("backup") or {},
                    on_progress=on_progress,
                    timeout_seconds=ctx.timeout_seconds,
                    cancel_event=cancel_event,
                )

                if result.canceled:
                    raise ResticError("CANCELED", "运行被手动取消")
                if result.timed_out:
                    raise ResticError("TIMEOUT", "命令执行超时")
                if result.exit_code not in (0, 3):
                    raise errors.classify(result.exit_code, result.stderr, result.stdout)

                status = "success" if result.exit_code == 0 else "partial"
                summary = parsed.summary
                # 先刷新快照缓存再标记成功，避免面板读到“成功但快照列表为空”
                if summary.snapshot_id:
                    try:
                        self.refresh_snapshots(task_id, ctx)
                    except Exception as exc:  # noqa: BLE001 - 快照缓存失败不影响备份
                        log.warn(
                            "backup",
                            "snapshot.refresh_failed",
                            f"刷新快照缓存失败：{exc}",
                            task_id=task_id,
                            run_id=run_id,
                        )
                dao.update_run(
                    run_id,
                    status=status,
                    finished_at=now_iso(),
                    exit_code=result.exit_code,
                    snapshot_id=summary.snapshot_id,
                    files_new=summary.files_new,
                    files_changed=summary.files_changed,
                    files_unmodified=summary.files_unmodified,
                    data_added=summary.data_added,
                    total_bytes_processed=summary.total_bytes_processed,
                    duration_ms=result.duration_ms,
                    error_code="PARTIAL" if status == "partial" else None,
                    error_message="部分文件读取失败" if status == "partial" else None,
                    detail=json.dumps(
                        {
                            "repository": ctx.repository,
                            "tags": tags,
                            "trigger": "full" if full else "backup",
                            "stderr": errors.summarize_stderr(result.stderr),
                        },
                        ensure_ascii=False,
                    ),
                )
                self.services.progress[run_id] = {**self.services.progress.get(run_id, {}), "phase": "done"}

                log.info(
                    "backup",
                    "backup.finish",
                    f"备份完成：{task_id} 快照 {summary.snapshot_id or '-'} "
                    f"新增 {summary.files_new} 个文件 / {summary.data_added} 字节，耗时 {result.duration_ms} ms",
                    task_id=task_id,
                    run_id=run_id,
                )

                # 按各保留策略的「备份后自动执行」开关触发清理（内部已捕获异常）
                self.services.retention_service.run_after_backup(task_id)

                self._alert(run_id, task_id)

        except LockBusy as exc:
            # 同一任务已在运行：直接标记取消，不告警，避免邮件风暴
            dao.update_run(
                run_id,
                status="canceled",
                finished_at=now_iso(),
                error_code="BUSY",
                error_message=str(exc),
                duration_ms=int((time.time() - started) * 1000),
            )
            self.services.progress[run_id] = {**self.services.progress.get(run_id, {}), "phase": "canceled"}
            log.warn("backup", "backup.busy", f"任务已在运行，跳过本次触发：{task_id}", task_id=task_id, run_id=run_id)
        except ResticError as exc:
            self._fail(run_id, exc.code, exc.hint and f"{exc.message}｜{exc.hint}" or exc.message, exc.exit_code, started, task_id, task)
        except Exception as exc:  # noqa: BLE001
            log.error(
                "backup",
                "backup.exception",
                f"未预期异常：{type(exc).__name__}: {exc}",
                task_id=task_id,
                run_id=run_id,
            )
            self._fail(run_id, "INTERNAL", f"{type(exc).__name__}: {exc}", None, started, task_id, task)
        finally:
            if gate_held:
                self.services.gate.release()
            if vss_held:
                self.services.vss_gate.release()
            self.services.cancel_events.pop(run_id, None)

    # ------------------------------------------------------------ 辅助

    def queue_timeout_seconds(self, task: dict) -> int:
        """排队超时：任务级 queue_timeout_minutes 优先，否则取全局设置。"""
        raw = task.get("queue_timeout_minutes")
        if raw in (None, ""):
            raw = self.services.app_config.get("app", {}).get("queue_timeout_minutes", 15)
        try:
            minutes = int(float(raw))
        except (TypeError, ValueError):
            minutes = 15
        return max(1, min(1440, minutes)) * 60

    def _check_disk_space(self, ctx, task: dict) -> None:
        probe = ctx.repository
        while probe and not os.path.exists(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
        if not os.path.exists(probe):
            return
        try:
            usage = shutil.disk_usage(probe)
        except OSError:
            return
        if usage.total <= 0:
            return
        percent = usage.free / usage.total * 100
        alerts_cfg = self.services.app_config.get("alerts", {})
        fail_threshold = float(alerts_cfg.get("disk_free_fail_percent", 5))
        warn_threshold = float(alerts_cfg.get("disk_free_warn_percent", 15))
        log = self.services.log_store
        if percent < fail_threshold:
            raise ResticError(
                "DISK_FULL",
                f"备份盘剩余空间 {percent:.1f}%，低于阻断阈值 {fail_threshold:.0f}%",
            )
        if percent < warn_threshold:
            log.warn(
                "backup",
                "disk.low",
                f"备份盘剩余空间偏低：{percent:.1f}%",
                task_id=task["id"],
            )
            self.services.alert_service.disk_warning(task, percent)

    def refresh_snapshots(self, task_id: str, ctx=None) -> list[dict]:
        """从仓库重新读取快照并覆盖缓存，保证面板与仓库一致。

        - 备份成功后调用；
        - 保留策略（forget）执行成功后调用；
        - 快照列表接口在缓存过期时调用。

        失败时抛出异常，由调用方决定是告警还是继续展示旧缓存。
        """
        if ctx is None:
            task = self.services.task_service.get(task_id)
            ctx = self.services.restic_context(task)
        snapshots = repository.snapshots(ctx)
        dao.replace_snapshots(
            task_id,
            [
                {
                    "id": item.get("id"),
                    "short_id": item.get("short_id"),
                    "time": item.get("time"),
                    "hostname": item.get("hostname"),
                    "tags": item.get("tags") or [],
                    "paths": item.get("paths") or [],
                }
                for item in snapshots
            ],
        )
        self.services.snapshot_synced_at[task_id] = time.time()
        return snapshots

    def _fail(
        self,
        run_id: int,
        code: str,
        message: str,
        exit_code: int | None,
        started: float,
        task_id: str,
        task: dict | None,
    ) -> None:
        dao.update_run(
            run_id,
            status="failed",
            finished_at=now_iso(),
            exit_code=exit_code,
            error_code=code,
            error_message=message[:800],
            duration_ms=int((time.time() - started) * 1000),
        )
        self.services.progress[run_id] = {**self.services.progress.get(run_id, {}), "phase": "failed"}
        self.services.log_store.error(
            "backup",
            "backup.failed",
            f"备份失败：{task_id} [{code}] {message}",
            task_id=task_id,
            run_id=run_id,
        )
        self._alert(run_id, task_id, task)

    def _alert(self, run_id: int, task_id: str, task: dict | None = None) -> None:
        run = dao.get_run(run_id)
        if not run:
            return
        if task is None:
            try:
                task = self.services.task_service.get(task_id)
            except Exception:  # noqa: BLE001 - 任务被删除时仍要发出告警
                task = {"id": task_id, "name": task_id, "repository_effective": "-"}
        self.services.alert_service.evaluate_run(run, task)
