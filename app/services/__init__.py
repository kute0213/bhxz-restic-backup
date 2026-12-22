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
from app.services.realtime import RealtimeHub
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
        concurrency = self._normalize_concurrency(self.app_config["app"].get("max_concurrent_tasks", 2))
        vss_concurrency = self._normalize_concurrency(
            self.app_config["app"].get("vss_max_concurrent_tasks", 1)
        )
        self._concurrency = concurrency
        self._vss_concurrency = vss_concurrency
        self.gate = ConcurrencyGate(concurrency)
        # VSS 快照专用闸门：默认 1，可配置；VSS 备份同时占用它和普通闸门
        self.vss_gate = ConcurrencyGate(vss_concurrency)
        self.executor = ThreadPoolExecutor(
            max_workers=max(4, concurrency + vss_concurrency + 2), thread_name_prefix="rb"
        )
        self.progress: dict[int, dict] = {}
        self.cancel_events: dict[int, threading.Event] = {}
        self.snapshot_synced_at: dict[str, float] = {}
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
        self.realtime_hub = RealtimeHub(self)

    # ------------------------------------------------------------ 生命周期

    def start(self, console: bool | None = None) -> None:
        self.log_store.start(console=console)
        self.environment = bootstrap.environment(self.app_config["restic"].get("executable", "restic"))
        self.task_service.reload(force=True)
        self.scheduler_service.start()
        self.realtime_hub.start()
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
            self.realtime_hub.stop()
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
    def _normalize_concurrency(value, default: int = 2) -> int:
        """并发上限统一收敛到 1~16。"""
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = default
        return max(1, min(16, number))

    def apply_runtime_settings(self) -> None:
        """应用可热更新的运行参数：普通并发与 VSS 并发（闸门 + 线程池）。"""
        concurrency = self._normalize_concurrency(self.app_config["app"].get("max_concurrent_tasks", 2))
        vss_concurrency = self._normalize_concurrency(
            self.app_config["app"].get("vss_max_concurrent_tasks", 1), default=1
        )
        self.gate.resize(concurrency)
        self.vss_gate.resize(vss_concurrency)
        if concurrency != self._concurrency or vss_concurrency != self._vss_concurrency:
            old = self.executor
            self.executor = ThreadPoolExecutor(
                max_workers=max(4, concurrency + vss_concurrency + 2), thread_name_prefix="rb"
            )
            self._concurrency = concurrency
            self._vss_concurrency = vss_concurrency
            old.shutdown(wait=False)
            self.log_store.info(
                "app",
                "app.concurrency_changed",
                f"并发上限已调整：普通 {concurrency}、VSS {vss_concurrency}（已提交的任务继续完成）",
            )

    def restic_context(self, task: dict) -> ResticContext:
        restic_cfg = self.app_config.get("restic", {})
        backup_cfg = task.get("backup") or {}
        read_mode = str(backup_cfg.get("read_mode") or restic_cfg.get("default_read_mode") or "vss").lower()
        return ResticContext(
            executable=restic_cfg.get("executable") or "restic",
            repository=task["repository_effective"],
            password_file=task["password_file_effective"],
            host=task.get("host") or self.app_config["app"].get("hostname") or "backup-host",
            compression=backup_cfg.get("compression") or restic_cfg.get("default_compression") or "auto",
            # 只有「读取模式 = VSS」且全局开关允许时才启用 --use-fs-snapshot
            use_fs_snapshot=bool(restic_cfg.get("use_fs_snapshot", True)) and read_mode == "vss",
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
