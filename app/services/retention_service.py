"""保留策略：按任务的多条策略执行 forget（+ 可选 prune），与备份完全解耦。

每条策略可绑定多个定时任务（cron 列表），也可选择在每次备份成功后自动执行。
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from app.core import errors
from app.core import forget as core_forget
from app.core import repository
from app.core.errors import ResticError
from app.storage import dao
from app.utils.proclock import LockBusy, TaskLock
from app.utils.timeutil import now_iso

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services

POLICY_KEYS = (
    "keep_last",
    "keep_hourly",
    "keep_daily",
    "keep_weekly",
    "keep_monthly",
    "keep_yearly",
    "keep_within",
    "keep_tag_full",
)


class RetentionService:
    def __init__(self, services: "Services") -> None:
        self.services = services

    # ------------------------------------------------------------ 触发

    def start(
        self,
        task_id: str,
        trigger: str = "post-backup",
        prune: bool | None = None,
        rule_id: str | None = None,
    ) -> int:
        task = self.services.task_service.get(task_id)
        rule = _find_rule(task, rule_id)
        if rule is None:
            raise ValueError("未配置可用的保留策略")
        if prune is None:
            prune = bool(rule.get("auto_prune", True))
        run_id = dao.create_run(task_id, "forget", trigger)
        self.services.executor.submit(self._execute, task_id, run_id, prune, rule["id"])
        return run_id

    def run_after_backup(self, task_id: str) -> list[int]:
        """备份成功后执行所有勾选「备份后自动执行」的策略。"""
        try:
            task = self.services.task_service.get(task_id)
        except Exception:  # noqa: BLE001 - 任务被删除时无需清理
            return []
        runs: list[int] = []
        for rule in (task.get("retention") or {}).get("rules") or []:
            if not rule.get("enabled", True) or not rule.get("run_after_backup"):
                continue
            try:
                runs.append(self.start(task_id, trigger="post-backup", rule_id=rule["id"]))
            except Exception as exc:  # noqa: BLE001 - 清理失败不能影响备份结果
                self.services.log_store.warn(
                    "retention",
                    "retention.trigger_failed",
                    f"触发保留策略失败（{rule.get('name') or rule['id']}）：{exc}",
                    task_id=task_id,
                )
        return runs

    # ------------------------------------------------------------ 执行

    def _execute(self, task_id: str, run_id: int, prune: bool, rule_id: str) -> None:
        log = self.services.log_store
        started = time.time()
        task = None
        rule = None
        try:
            task = self.services.task_service.get(task_id)
            rule = _find_rule(task, rule_id)
            if rule is None:
                raise ResticError("RULE_MISSING", f"保留策略不存在：{rule_id}")
            ctx = self.services.restic_context(task)
            with TaskLock(task_id, wait=300):
                dao.update_run(run_id, status="running", started_at=now_iso())
                policy = {key: rule.get(key) for key in POLICY_KEYS}
                result, removed = core_forget.run_forget(ctx, policy)
                if result.exit_code != 0:
                    error = errors.classify(result.exit_code, result.stderr, result.stdout)
                    if error.code != "REPO_LOCKED" or not self._try_unlock(ctx, task_id, run_id, "清理"):
                        raise error
                    result, removed = core_forget.run_forget(ctx, policy)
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
                        {
                            "rule_id": rule_id,
                            "rule_name": rule.get("name"),
                            "removed": removed_ids,
                            "repository": ctx.repository,
                        },
                        ensure_ascii=False,
                    ),
                )
                log.info(
                    "retention",
                    "retention.forget_done",
                    f"保留策略执行完成：{task_id} · {rule.get('name') or rule_id} 删除 {len(removed_ids)} 个快照",
                    task_id=task_id,
                    run_id=run_id,
                    extra={"removed": removed_ids, "rule_id": rule_id},
                )
            # forget 已生效，立刻同步面板快照缓存，避免“仓库已删除、面板还显示”
            try:
                self.services.backup_service.refresh_snapshots(task_id)
            except Exception as exc:  # noqa: BLE001 - 同步失败由列表接口兜底
                log.warn(
                    "retention",
                    "snapshot.sync_failed",
                    f"保留策略执行后同步快照列表失败：{exc}",
                    task_id=task_id,
                    run_id=run_id,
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
                    error = errors.classify(result.exit_code, result.stderr, result.stdout)
                    if error.code != "REPO_LOCKED" or not self._try_unlock(ctx, task_id, run_id, "仓库整理"):
                        raise error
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

    def _try_unlock(self, ctx, task_id: str, run_id: int, label: str) -> bool:
        """命中仓库锁时自动执行 restic unlock（只清残留锁），成功则允许调用方重试一次。"""
        log = self.services.log_store
        log.warn(
            "retention",
            "retention.unlock_attempt",
            f"{label}遇到仓库锁，尝试自动解锁：{task_id}",
            task_id=task_id,
            run_id=run_id,
        )
        time.sleep(2)  # 给刚结束的进程留出释放锁的时间，避免误判为仍在运行
        result = repository.unlock(ctx, remove_all=False)
        if result.exit_code != 0:
            log.warn(
                "retention",
                "retention.unlock_failed",
                f"{label}自动解锁失败：{task_id} {errors.summarize_stderr(result.stderr) or '未知原因'}",
                task_id=task_id,
                run_id=run_id,
            )
            return False
        log.info(
            "retention",
            "retention.unlock_done",
            f"{label}自动解锁完成，重试：{task_id}",
            task_id=task_id,
            run_id=run_id,
        )
        return True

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
                    task = {"id": task_id, "name": task_id, "repository_effective": "-"}
            self.services.alert_service.evaluate_run(run, task)


def _find_rule(task: dict, rule_id: str | None) -> dict | None:
    rules = (task.get("retention") or {}).get("rules") or []
    if rule_id:
        for rule in rules:
            if rule["id"] == rule_id:
                return rule
        return None
    for rule in rules:
        if rule.get("enabled", True):
            return rule
    return None
