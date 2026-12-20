"""主进程内调度：APScheduler 任务注册、对齐与下次执行时间。"""

from __future__ import annotations

import shutil
import time
from typing import TYPE_CHECKING

from apscheduler.schedulers.background import BackgroundScheduler

from app import settings
from app.storage import dao
from app.utils import cronutil
from app.utils.timeutil import iso

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services

WATCH_JOB = "rb:config-watch"
MAINTENANCE_JOB = "rb:maintenance"


class SchedulerService:
    def __init__(self, services: "Services") -> None:
        self.services = services
        self._scheduler: BackgroundScheduler | None = None
        self._job_crons: dict[str, str] = {}

    # ------------------------------------------------------------ 生命周期

    def start(self) -> None:
        timezone = self.services.app_config["app"]["timezone"]
        self._scheduler = BackgroundScheduler(
            timezone=timezone,
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300},
        )
        self._scheduler.start()
        repaired = dao.mark_interrupted()
        if repaired:
            self.services.log_store.warn(
                "scheduler", "runs.interrupted", f"启动时把 {repaired} 条未完成运行标记为中断"
            )
        self._scheduler.add_job(self._watch, "interval", seconds=5, id=WATCH_JOB, replace_existing=True)
        self._scheduler.add_job(
            self._maintenance, "cron", hour=4, minute=30, id=MAINTENANCE_JOB, replace_existing=True
        )
        self.sync()

    def shutdown(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None

    @property
    def running(self) -> bool:
        return bool(self._scheduler and self._scheduler.running)

    # ------------------------------------------------------------ 对齐

    def sync(self) -> None:
        if self._scheduler is None:
            return
        desired: dict[str, tuple[str, object, tuple, str]] = {}
        for task in self.services.task_service.list_tasks():
            if not task["enabled"]:
                continue
            task_id = task["id"]
            timezone = task["schedule"]["timezone"]
            desired[f"backup:{task_id}"] = (
                task["schedule"]["cron"],
                self._trigger_backup,
                (task_id, (task.get("backup") or {}).get("mode") == "full"),
                timezone,
            )
            if task["full_backup"]["enabled"]:
                desired[f"full:{task_id}"] = (
                    task["full_backup"]["cron"],
                    self._trigger_backup,
                    (task_id, True),
                    timezone,
                )
            if task["verify"].get("check_enabled", True):
                desired[f"check:{task_id}"] = (
                    task["verify"]["check_cron"],
                    self._trigger_check,
                    (task_id, task["verify"].get("read_data_subset")),
                    timezone,
                )
            if task["verify"]["restore_test_cron_enabled"]:
                desired[f"restoretest:{task_id}"] = (
                    task["verify"]["restore_test_cron"],
                    self._trigger_restore_test,
                    (task_id,),
                    timezone,
                )

        existing = {
            job.id for job in self._scheduler.get_jobs() if job.id not in (WATCH_JOB, MAINTENANCE_JOB)
        }
        for job_id in existing - set(desired):
            try:
                self._scheduler.remove_job(job_id)
            except Exception:  # noqa: BLE001
                pass
            self._job_crons.pop(job_id, None)

        for job_id, (cron, func, args, timezone) in desired.items():
            key = f"{cron}|{timezone}"
            if job_id in existing and self._job_crons.get(job_id) == key:
                continue
            try:
                trigger = cronutil.to_trigger(cron, timezone)
                if job_id in existing:
                    self._scheduler.reschedule_job(job_id, trigger=trigger)
                else:
                    self._scheduler.add_job(
                        func,
                        trigger=trigger,
                        id=job_id,
                        args=args,
                        replace_existing=True,
                        misfire_grace_time=300,
                    )
                self._job_crons[job_id] = key
            except Exception as exc:  # noqa: BLE001
                self.services.log_store.error(
                    "scheduler", "job.register_failed", f"注册计划失败：{job_id} {exc}"
                )

    # ------------------------------------------------------------ 查询

    def next_runs(self, task_id: str) -> dict:
        if self._scheduler is None:
            return {}
        result: dict[str, str | None] = {}
        for job in self._scheduler.get_jobs():
            if job.id.endswith(f":{task_id}"):
                result[job.id.split(":", 1)[0]] = iso(job.next_run_time)
        return result

    def all_next_runs(self) -> dict[str, dict]:
        if self._scheduler is None:
            return {}
        mapping: dict[str, dict] = {}
        for job in self._scheduler.get_jobs():
            if job.id in (WATCH_JOB, MAINTENANCE_JOB):
                continue
            prefix, _, task_id = job.id.partition(":")
            mapping.setdefault(task_id, {})[prefix] = iso(job.next_run_time)
        return mapping

    def state(self) -> dict:
        jobs = [job for job in (self._scheduler.get_jobs() if self._scheduler else []) if job.id not in (WATCH_JOB, MAINTENANCE_JOB)]
        return {
            "running": self.running,
            "job_count": len(jobs),
            "timezone": self.services.app_config["app"]["timezone"],
        }

    # ------------------------------------------------------------ 回调

    def _trigger_backup(self, task_id: str, full: bool) -> None:
        try:
            call = "全量基线" if full else "增量备份"
            self.services.backup_service.start(task_id, trigger="schedule", full=full)
            self.services.log_store.info("scheduler", "job.backup", f"计划触发{call}：{task_id}", task_id=task_id)
        except Exception as exc:  # noqa: BLE001 - 调度回调不能抛出
            self.services.log_store.error(
                "scheduler", "job.backup_failed", f"计划触发备份失败：{task_id} {exc}", task_id=task_id
            )

    def _trigger_check(self, task_id: str, subset: str | None) -> None:
        try:
            self.services.verify_service.start_check(task_id, subset, trigger="schedule")
            self.services.log_store.info("scheduler", "job.check", f"计划触发校验：{task_id}", task_id=task_id)
        except Exception as exc:  # noqa: BLE001
            self.services.log_store.error(
                "scheduler", "job.check_failed", f"计划触发校验失败：{task_id} {exc}", task_id=task_id
            )

    def _trigger_restore_test(self, task_id: str) -> None:
        try:
            self.services.verify_service.start_restore_test(task_id, trigger="schedule")
            self.services.log_store.info(
                "scheduler", "job.restore_test", f"计划触发恢复演练：{task_id}", task_id=task_id
            )
        except Exception as exc:  # noqa: BLE001
            self.services.log_store.error(
                "scheduler", "job.restore_test_failed", f"计划触发恢复演练失败：{task_id} {exc}", task_id=task_id
            )

    # ------------------------------------------------------------ 内部

    def _watch(self) -> None:
        try:
            result = self.services.task_service.reload()
            if result.get("ok") and result.get("changed"):
                self.sync()
                self.services.log_store.info(
                    "scheduler",
                    "scheduler.synced",
                    f"配置变更已生效：新增 {len(result['added'])}，更新 {len(result['updated'])}，移除 {len(result['removed'])}",
                )
        except Exception as exc:  # noqa: BLE001
            self.services.log_store.error("scheduler", "watch.failed", f"配置监听失败：{exc}")

    def _maintenance(self) -> None:
        try:
            self.services.log_store.purge_old()
            self._cleanup_temp()
            self.services.log_store.info("scheduler", "maintenance.done", "每日维护完成：日志清理与临时目录整理")
        except Exception as exc:  # noqa: BLE001
            self.services.log_store.error("scheduler", "maintenance.failed", f"每日维护失败：{exc}")

    def _cleanup_temp(self) -> None:
        root = settings.TEMP_DIR
        if not root.exists():
            return
        threshold = time.time() - 24 * 3600
        for entry in root.iterdir():
            if entry.name == "locks" or not entry.is_dir():
                continue
            try:
                if entry.stat().st_mtime < threshold:
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                continue
