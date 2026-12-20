"""校验：restic check 与恢复演练（restore-test）。"""

from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from typing import TYPE_CHECKING

from app.core import check as core_check
from app.core import repository
from app.core import restore as core_restore
from app.core import errors
from app.core.errors import ResticError
from app.storage import dao
from app.utils.proclock import LockBusy, TaskLock
from app.utils.timeutil import now_iso

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services


class VerifyService:
    def __init__(self, services: "Services") -> None:
        self.services = services

    # ------------------------------------------------------------ 触发

    def start_check(self, task_id: str, read_data_subset: str | None = None, trigger: str = "manual") -> int:
        task = self.services.task_service.get(task_id)
        if read_data_subset is None:
            for plan in task.get("schedules") or []:
                if plan["action"] == "check" and plan.get("read_data_subset"):
                    read_data_subset = plan["read_data_subset"]
                    break
        run_id = dao.create_run(task_id, "check", trigger)
        self.services.executor.submit(self._run_check, task_id, run_id, read_data_subset)
        return run_id

    def start_restore_test(
        self, task_id: str, verify_paths: list[str] | None = None, trigger: str = "manual"
    ) -> int:
        task = self.services.task_service.get(task_id)
        if verify_paths is None:
            merged: list[str] = []
            for plan in task.get("schedules") or []:
                if plan["action"] != "restore_test":
                    continue
                for item in plan.get("verify_paths") or []:
                    if item not in merged:
                        merged.append(item)
            verify_paths = merged
        run_id = dao.create_run(task_id, "restore_test", trigger)
        self.services.executor.submit(self._run_restore_test, task_id, run_id, list(verify_paths))
        return run_id

    # ------------------------------------------------------------ check

    def _run_check(self, task_id: str, run_id: int, read_data_subset: str | None) -> None:
        log = self.services.log_store
        started = time.time()
        task = None
        try:
            task = self.services.task_service.get(task_id)
            ctx = self.services.restic_context(task)
            with TaskLock(task_id, wait=300):
                dao.update_run(run_id, status="running", started_at=now_iso())
                if not repository.repo_exists(ctx):
                    raise ResticError("REPO_MISSING", "仓库不存在，无法校验")
                result, info = core_check.run_check(ctx, read_data_subset)
                if result.exit_code != 0:
                    raise errors.classify(result.exit_code, result.stderr, result.stdout)
                dao.update_run(
                    run_id,
                    status="success",
                    finished_at=now_iso(),
                    exit_code=result.exit_code,
                    duration_ms=result.duration_ms,
                    detail=json.dumps(
                        {
                            "read_data_subset": read_data_subset,
                            "no_errors": info.get("no_errors", False),
                            "errors": info.get("errors", [])[:20],
                        },
                        ensure_ascii=False,
                    ),
                )
                log.info(
                    "verify",
                    "check.done",
                    f"仓库校验完成：{task_id}（抽样 {read_data_subset or '结构校验'}）",
                    task_id=task_id,
                    run_id=run_id,
                )
        except LockBusy as exc:
            self._fail(run_id, "BUSY", str(exc), started, task, task_id, "check")
        except ResticError as exc:
            self._fail(run_id, exc.code, exc.message, started, task, task_id, "check")
        except Exception as exc:  # noqa: BLE001
            log.error("verify", "check.exception", f"校验异常：{type(exc).__name__}: {exc}", task_id=task_id, run_id=run_id)
            self._fail(run_id, "INTERNAL", str(exc), started, task, task_id, "check")

    # ------------------------------------------------------------ 恢复演练

    def _run_restore_test(self, task_id: str, run_id: int, expected: list[str]) -> None:
        log = self.services.log_store
        started = time.time()
        task = None
        target = os.path.join(str(self.services.app_config["paths"]["temp_root"]), f"verify-{uuid.uuid4().hex[:10]}")
        try:
            task = self.services.task_service.get(task_id)
            ctx = self.services.restic_context(task)
            with TaskLock(task_id, wait=300):
                dao.update_run(run_id, status="running", started_at=now_iso())
                if not repository.repo_exists(ctx):
                    raise ResticError("REPO_MISSING", "仓库不存在，无法演练")
                result = core_restore.run_restore(ctx, "latest", target)
                if result.exit_code != 0:
                    raise errors.classify(result.exit_code, result.stderr, result.stdout)

                expected_paths = expected or []
                verified, missing = self._verify_paths(target, expected_paths)
                file_count = _count_files(target)
                if missing:
                    raise ResticError(
                        "VERIFY_MISMATCH",
                        f"恢复演练关键文件缺失：{', '.join(missing[:5])}",
                    )
                if file_count == 0:
                    raise ResticError("VERIFY_EMPTY", "恢复目录为空，快照可能不可用")
                dao.update_run(
                    run_id,
                    status="success",
                    finished_at=now_iso(),
                    exit_code=0,
                    duration_ms=result.duration_ms,
                    detail=json.dumps(
                        {
                            "target": target,
                            "verified_paths": verified,
                            "file_count": file_count,
                        },
                        ensure_ascii=False,
                    ),
                )
                log.info(
                    "verify",
                    "restore_test.done",
                    f"恢复演练通过：{task_id}，校验 {len(verified)} 个关键文件，共 {file_count} 个文件",
                    task_id=task_id,
                    run_id=run_id,
                )
        except LockBusy as exc:
            self._fail(run_id, "BUSY", str(exc), started, task, task_id, "restore_test")
        except ResticError as exc:
            self._fail(run_id, exc.code, exc.message, started, task, task_id, "restore_test")
        except Exception as exc:  # noqa: BLE001
            log.error(
                "verify", "restore_test.exception", f"恢复演练异常：{type(exc).__name__}: {exc}", task_id=task_id, run_id=run_id
            )
            self._fail(run_id, "INTERNAL", str(exc), started, task, task_id, "restore_test")
        finally:
            # 演练目录用完即删，只清理本系统生成的 temp 子目录
            try:
                if os.path.isdir(target) and os.path.realpath(target).startswith(
                    os.path.realpath(str(self.services.app_config["paths"]["temp_root"]))
                ):
                    shutil.rmtree(target, ignore_errors=True)
            except OSError:
                pass

    def _verify_paths(self, target: str, expected: list[str]) -> tuple[list[str], list[str]]:
        if not expected:
            return [], []
        # 一次遍历收集恢复目录中所有文件的归一化路径，避免逐个全盘扫描
        restored: list[str] = []
        for root, _dirs, files in os.walk(target):
            for name in files:
                try:
                    restored.append(os.path.join(root, name).replace("\\", "/").lower())
                except OSError:
                    continue
            if len(restored) > 300000:
                break
        verified: list[str] = []
        missing: list[str] = []
        for item in expected:
            suffix = _relative_suffix(item)
            if any(path.endswith(suffix) for path in restored):
                verified.append(item)
            else:
                missing.append(item)
        return verified, missing

    # ------------------------------------------------------------ 汇总

    def summary(self) -> list[dict]:
        result = []
        for task in self.services.task_service.list_tasks():
            check_run = dao.last_run(task["id"], kind="check")
            restore_run = dao.last_run(task["id"], kind="restore_test")
            check_plans = [p for p in task.get("schedules") or [] if p["action"] == "check"]
            restore_plans = [p for p in task.get("schedules") or [] if p["action"] == "restore_test"]
            result.append(
                {
                    "task_id": task["id"],
                    "name": task["name"],
                    "enabled": task["enabled"],
                    "repository": task["repository_effective"],
                    "check": _brief(check_run),
                    "restore_test": _brief(restore_run),
                    "check_plans": _plan_brief(check_plans),
                    "restore_plans": _plan_brief(restore_plans),
                    "check_cron": "；".join(p["cron"] for p in check_plans if p.get("enabled", True)),
                    "restore_test_cron": "；".join(
                        p["cron"] for p in restore_plans if p.get("enabled", True)
                    ),
                    "restore_test_enabled": any(p.get("enabled", True) for p in restore_plans),
                }
            )
        return result

    def _fail(
        self,
        run_id: int,
        code: str,
        message: str,
        started: float,
        task: dict | None,
        task_id: str,
        kind: str,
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
            "verify",
            f"{kind}.failed",
            f"{kind} 失败：{task_id} [{code}] {message}",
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


def _plan_brief(plans: list[dict]) -> list[dict]:
    return [
        {
            "id": plan["id"],
            "name": plan.get("name"),
            "cron": plan["cron"],
            "enabled": plan.get("enabled", True),
        }
        for plan in plans
    ]


def _brief(run: dict | None) -> dict | None:
    if not run:
        return None
    return {
        "id": run["id"],
        "status": run["status"],
        "started_at": run["started_at"],
        "finished_at": run["finished_at"],
        "duration_ms": run["duration_ms"],
        "error_code": run["error_code"],
        "error_message": run["error_message"],
    }


def _relative_suffix(path: str) -> str:
    text = str(path).replace("\\", "/").lower()
    if len(text) > 1 and text[1] == ":":
        text = text[2:]
    return text.lstrip("/")


def _count_files(root: str) -> int:
    total = 0
    for _root, _dirs, files in os.walk(root):
        total += len(files)
        if total > 300000:
            break
    return total
