"""保留策略：forget（+ 可选 prune），与备份完全解耦。"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from app.core import errors
from app.core import forget as core_forget
from app.core.errors import ResticError
from app.storage import dao
from app.utils.proclock import LockBusy, TaskLock
from app.utils.timeutil import now_iso

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services


class RetentionService:
    def __init__(self, services: "Services") -> None:
        self.services = services

    def start(self, task_id: str, trigger: str = "post-backup", prune: bool | None = None) -> int:
        task = self.services.task_service.get(task_id)
        if prune is None:
            prune = bool(task["retention"].get("auto_prune", True))
        run_id = dao.create_run(task_id, "forget", trigger)
        self.services.executor.submit(self._execute, task_id, run_id, prune)
        return run_id

    def _execute(self, task_id: str, run_id: int, prune: bool) -> None:
        log = self.services.log_store
        started = time.time()
        task = None
        try:
            task = self.services.task_service.get(task_id)
            ctx = self.services.restic_context(task)
            retention = task["retention"]
            with TaskLock(task_id, wait=300):
                dao.update_run(run_id, status="running", started_at=now_iso())
                result, removed = core_forget.run_forget(
                    ctx,
                    retention["keep_daily"],
                    retention["keep_weekly"],
                    retention["keep_monthly"],
                    retention["keep_tag_full"],
                )
                if result.exit_code != 0:
                    raise errors.classify(result.exit_code, result.stderr, result.stdout)
                removed_ids = [item.get("short_id") or item.get("id") for item in removed]
                dao.update_run(
                    run_id,
                    status="success",
                    finished_at=now_iso(),
                    exit_code=result.exit_code,
                    duration_ms=result.duration_ms,
                    detail=json.dumps(
                        {"removed": removed_ids, "repository": ctx.repository}, ensure_ascii=False
                    ),
                )
                log.info(
                    "retention",
                    "retention.forget_done",
                    f"保留策略执行完成：{task_id} 删除 {len(removed_ids)} 个快照",
                    task_id=task_id,
                    run_id=run_id,
                    extra={"removed": removed_ids},
                )
            if prune:
                self._prune(task_id)
        except LockBusy as exc:
            self._fail(run_id, "BUSY", str(exc), started, task, task_id)
        except ResticError as exc:
            self._fail(run_id, exc.code, exc.message, started, task, task_id)
        except Exception as exc:  # noqa: BLE001
            log.error(
                "retention",
                "retention.exception",
                f"保留策略异常：{type(exc).__name__}: {exc}",
                task_id=task_id,
                run_id=run_id,
            )
            self._fail(run_id, "INTERNAL", str(exc), started, task, task_id)

    def _prune(self, task_id: str) -> None:
        task = self.services.task_service.get(task_id)
        ctx = self.services.restic_context(task)
        run_id = dao.create_run(task_id, "prune", "post-forget")
        started = time.time()
        log = self.services.log_store
        try:
            with TaskLock(task_id, wait=300):
                dao.update_run(run_id, status="running", started_at=now_iso())
                result = core_forget.run_prune(ctx)
                if result.exit_code != 0:
                    raise errors.classify(result.exit_code, result.stderr, result.stdout)
                dao.update_run(
                    run_id,
                    status="success",
                    finished_at=now_iso(),
                    exit_code=result.exit_code,
                    duration_ms=result.duration_ms,
                    detail=json.dumps({"repository": ctx.repository}, ensure_ascii=False),
                )
                log.info("retention", "retention.prune_done", f"仓库整理完成：{task_id}", task_id=task_id)
        except ResticError as exc:
            self._fail(run_id, exc.code, exc.message, started, task, task_id)
        except Exception as exc:  # noqa: BLE001
            self._fail(run_id, "INTERNAL", str(exc), started, task, task_id)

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
        self.services.log_store.warn(
            "retention",
            "retention.failed",
            f"清理失败（不影响备份结果）：{task_id} [{code}] {message}",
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
