"""服务层容器：统一装配各服务与共享资源。"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from app import bootstrap, settings
from app.core.command import ResticContext
from app.storage import config_store
from app.storage.log_store import LogStore
from app.utils.proclock import ConcurrencyGate

from app.services.alert_service import AlertService
from app.services.backup_service import BackupService
from app.services.logs_service import LogsService
from app.services.restore_service import RestoreService
from app.services.retention_service import RetentionService
from app.services.scheduler_service import SchedulerService
from app.services.storage_service import StorageService
from app.services.task_service import TaskService
from app.services.verify_service import VerifyService


class Services:
    def __init__(self, app_config: dict | None = None) -> None:
        self.app_config = app_config or config_store.load_app_config()
        logging_cfg = self.app_config.get("logging", {})
        self.log_store = LogStore(
            logging_cfg.get("duckdb_file") or settings.DUCKDB_FILE,
            int(logging_cfg.get("retention_days", 180)),
            logging_cfg.get("level", "INFO"),
        )
        concurrency = self._normalize_concurrency(self.app_config["app"].get("max_concurrent_tasks", 1))
        self._concurrency = concurrency
        self.gate = ConcurrencyGate(concurrency)
        # VSS 快照必须独占：同一时刻只允许一个带 --use-fs-snapshot 的备份
        self.vss_gate = ConcurrencyGate(1)
        self.executor = ThreadPoolExecutor(max_workers=max(4, concurrency + 2), thread_name_prefix="rb")
        self.progress: dict[int, dict] = {}
        self.cancel_events: dict[int, threading.Event] = {}
        self.environment: dict = {}

        self.task_service = TaskService(self)
        self.logs_service = LogsService(self)
        self.alert_service = AlertService(self)
        self.retention_service = RetentionService(self)
        self.backup_service = BackupService(self)
        self.verify_service = VerifyService(self)
        self.restore_service = RestoreService(self)
        self.storage_service = StorageService(self)
        self.scheduler_service = SchedulerService(self)

    # ------------------------------------------------------------ 生命周期

    def start(self, console: bool | None = None) -> None:
        self.log_store.start(console=console)
        self.environment = bootstrap.environment(self.app_config["restic"].get("executable", "restic"))
        self.task_service.reload(force=True)
        self.scheduler_service.start()
        self.log_store.info(
            "app",
            "app.started",
            f"服务启动：restic={self.environment['restic'].get('version') or '未找到'}，"
            f"管理员权限={'是' if self.environment['is_admin'] else '否'}，数据目录={settings.DATA_DIR}",
        )

    def shutdown(self) -> None:
        try:
            self.scheduler_service.shutdown()
        finally:
            self.executor.shutdown(wait=False)
            self.log_store.stop()

    # ------------------------------------------------------------ 配置

    def reload_all(self, force: bool = False) -> dict:
        self.app_config = config_store.load_app_config()
        self.log_store.retention_days = int(self.app_config.get("logging", {}).get("retention_days", 180))
        self.apply_runtime_settings()
        result = self.task_service.reload(force=force)
        self.scheduler_service.sync()
        return result

    @staticmethod
    def _normalize_concurrency(value) -> int:
        """最大并发备份数：默认 1（避免多任务同时 snapshot 触发 VSS 冲突）。"""
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = 1
        return max(1, min(16, number))

    def apply_runtime_settings(self) -> None:
        """应用可热更新的运行参数：最大并发备份数（闸门 + 线程池）。"""
        concurrency = self._normalize_concurrency(self.app_config["app"].get("max_concurrent_tasks", 1))
        self.gate.resize(concurrency)
        if concurrency != self._concurrency:
            old = self.executor
            self.executor = ThreadPoolExecutor(max_workers=max(4, concurrency + 2), thread_name_prefix="rb")
            self._concurrency = concurrency
            old.shutdown(wait=False)
            self.log_store.info(
                "app",
                "app.concurrency_changed",
                f"最大并发备份数已调整为 {concurrency}（已提交的任务继续完成）",
            )

    def restic_context(self, task: dict) -> ResticContext:
        restic_cfg = self.app_config.get("restic", {})
        backup_cfg = task.get("backup") or {}
        return ResticContext(
            executable=restic_cfg.get("executable") or "restic",
            repository=task["repository_effective"],
            password_file=task["password_file_effective"],
            host=task.get("host") or self.app_config["app"].get("hostname") or "backup-host",
            compression=backup_cfg.get("compression") or restic_cfg.get("default_compression") or "auto",
            use_fs_snapshot=bool(restic_cfg.get("use_fs_snapshot", True)),
            timeout_seconds=int(self.app_config["app"].get("task_timeout_minutes", 360)) * 60,
            cache_dir=str(settings.RESTIC_CACHE_DIR),
        )

    # ------------------------------------------------------------ 运行态

    def progress_for(self, run_id: int) -> dict | None:
        return self.progress.get(run_id)

    def cancel(self, run_id: int) -> bool:
        event = self.cancel_events.get(run_id)
        if event is None:
            return False
        event.set()
        return True
