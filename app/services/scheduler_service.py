"""主进程内调度：按任务的执行计划列表与保留策略定时任务注册 APScheduler。"""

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
            for plan in task.get("schedules") or []:
                if not plan.get("enabled", True):
                    continue
                desired[f"plan:{task_id}:{plan['id']}"] = (
                    plan["cron"],
                    self._trigger_plan,
                    (task_id, plan["id"]),
                    plan["timezone"],
                )
            for rule in (task.get("retention") or {}).get("rules") or []:
                if not rule.get("enabled", True):
                    continue
                for index, bound in enumerate(rule.get("schedules") or []):
                    desired[f"retention:{task_id}:{rule['id']}:{index}"] = (
                        bound["cron"],
                        self._trigger_retention,
                        (task_id, rule["id"]),
                        bound["timezone"],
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

    def next_runs(self, task_id: str) -> dict[str, str]:
        """返回 {计划/策略键: 下次执行时间}，供任务详情与总览展示。"""
        if self._scheduler is None:
            return {}
        result: dict[str, str] = {}
        for job in self._scheduler.get_jobs():
            parts = job.id.split(":")
            if len(parts) < 3 or parts[1] != task_id:
                continue
            if parts[0] == "plan":
                key = f"plan:{parts[2]}"
            elif parts[0] == "retention":
                key = f"retention:{parts[2]}:{parts[3]}"
            else:
                continue
            result[key] = iso(job.next_run_time)
        return result

    def all_next_runs(self) -> dict[str, dict]:
        if self._scheduler is None:
            return {}
        mapping: dict[str, dict] = {}
        for job in self._scheduler.get_jobs():
            if job.id in (WATCH_JOB, MAINTENANCE_JOB):
                continue
            parts = job.id.split(":")
            if len(parts) < 3:
                continue
            mapping.setdefault(parts[1], {})[job.id] = iso(job.next_run_time)
        return mapping

    def state(self) -> dict:
        jobs = [
            job
            for job in (self._scheduler.get_jobs() if self._scheduler else [])
            if job.id not in (WATCH_JOB, MAINTENANCE_JOB)
        ]
        return {
            "running": self.running,
            "job_count": len(jobs),
            "timezone": self.services.app_config["app"]["timezone"],
        }

    # ------------------------------------------------------------ 回调

    def _trigger_plan(self, task_id: str, plan_id: str) -> None:
        log = self.services.log_store
        try:
            task = self.services.task_service.get(task_id)
            plan = next((item for item in task.get("schedules") or [] if item["id"] == plan_id), None)
            if plan is None:
                log.warn("scheduler", "job.plan_missing", f"计划不存在，跳过：{task_id}/{plan_id}", task_id=task_id)
                return
            action = plan["action"]
            if action == "backup":
                # 增量/全量由任务级 backup.mode 决定，计划内不再自由选择
                full = (task.get("backup") or {}).get("mode") == "full"
                self.services.backup_service.start(task_id, trigger="schedule", full=full)
            elif action == "check":
                self.services.verify_service.start_check(
                    task_id, plan.get("read_data_subset"), trigger="schedule"
                )
            elif action == "restore_test":
                self.services.verify_service.start_restore_test(
                    task_id, plan.get("verify_paths"), trigger="schedule"
                )
            elif action == "forget":
                run = False
                for rule in (task.get("retention") or {}).get("rules") or []:
                    if rule.get("enabled", True):
                        self.services.retention_service.start(
                            task_id, trigger="schedule", rule_id=rule["id"], prune=plan.get("prune")
                        )
                        run = True
                if not run:
                    log.warn(
                        "scheduler", "job.no_retention_rule", f"没有可用的保留策略：{task_id}", task_id=task_id
                    )
            log.info(
                "scheduler",
                "job.triggered",
                f"计划触发{_action_name(action)}：{task_id} · {plan.get('name') or plan_id}",
                task_id=task_id,
            )
        except Exception as exc:  # noqa: BLE001 - 调度回调不能抛出
            log.error(
                "scheduler", "job.failed", f"计划触发失败：{task_id}/{plan_id} {exc}", task_id=task_id
            )

    def _trigger_retention(self, task_id: str, rule_id: str) -> None:
        try:
            self.services.retention_service.start(task_id, trigger="schedule", rule_id=rule_id)
            self.services.log_store.info(
                "scheduler", "job.retention", f"计划触发保留策略：{task_id} · {rule_id}", task_id=task_id
            )
        except Exception as exc:  # noqa: BLE001
            self.services.log_store.error(
                "scheduler", "job.retention_failed", f"计划触发保留策略失败：{task_id} {exc}", task_id=task_id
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


def _action_name(action: str) -> str:
    return {
        "backup": "备份",
        "full_backup": "全量备份",
        "check": "仓库校验",
        "restore_test": "恢复演练",
        "forget": "保留清理",
    }.get(action, action)
