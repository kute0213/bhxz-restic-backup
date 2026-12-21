"""失败告警：判定、冷却、发件箱与重试。"""

from __future__ import annotations

import os
import threading
import time
from typing import TYPE_CHECKING

from app.services import mailer
from app.storage import dao
from app.utils import bytefmt
from app.utils.timeutil import human_duration, now_iso

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services

LEVEL_RANK = {"warn": 1, "error": 2}


class AlertService:
    def __init__(self, services: "Services") -> None:
        self.services = services

    # ------------------------------------------------------------ 对外入口

    def evaluate_run(self, run: dict, task: dict) -> None:
        status = run.get("status")
        kind = run.get("kind")
        alerts_cfg = self.services.app_config.get("alerts", {})
        if status == "success":
            if kind in ("backup", "full") and alerts_cfg.get("on_success"):
                self._notify_success(run, task)
            return
        level = "error"
        if status == "partial" or kind in ("forget", "prune"):
            level = "warn"
        subject = self._subject(run, task, level)
        body = self._body(run, task)
        self.dispatch(level, task["id"], run.get("id"), subject, body, task)

    def _notify_success(self, run: dict, task: dict) -> None:
        snapshot = str(run.get("snapshot_id") or "")[:8]
        subject = f"[备份完成] {task['name']}" + (f" - 快照 {snapshot}" if snapshot else "")
        body = self._body(run, task)
        self.dispatch(
            "info", task["id"], run.get("id"), subject, body, task, ignore_min_level=True
        )

    def disk_warning(self, task: dict, percent: float) -> None:
        subject = f"[磁盘预警] {task['name']} - 备份盘剩余 {percent:.1f}%"
        body = (
            f"统一备份位置剩余空间偏低：{percent:.1f}%\n"
            f"任务：{task['id']}（{task['name']}）\n"
            f"仓库：{task['repository_effective']}\n"
            "建议：清理旧快照、手动 prune，或迁移备份位置。\n"
        )
        self.dispatch("warn", task["id"], None, subject, body, task)

    def send_test(self, recipients: list[str], settings: mailer.MailSettings | None = None) -> None:
        mail_settings = settings or mailer.load_mail_settings()
        subject = "[备份系统] 测试邮件"
        body = f"这是一封测试邮件，发送时间：{now_iso()}\n如果你收到它，说明 SMTP 配置可用。\n"
        process = mailer.start_mail_process(mail_settings, recipients, subject, body)
        process.join(timeout=60)
        if process.is_alive():
            process.terminate()
            raise RuntimeError("测试邮件发送超时（60 秒）")
        if process.exitcode != 0:
            raise RuntimeError("测试邮件发送失败，请检查 SMTP 配置与网络")

    # ------------------------------------------------------------ 分发

    def dispatch(
        self,
        level: str,
        task_id: str | None,
        run_id: int | None,
        subject: str,
        body: str,
        task: dict | None = None,
        ignore_min_level: bool = False,
    ) -> None:
        alerts_cfg = self.services.app_config.get("alerts", {})
        if not alerts_cfg.get("enabled", True):
            self.services.log_store.warn("alert", "alert.disabled", f"告警未启用，跳过：{subject}", task_id=task_id)
            return

        min_level = str(alerts_cfg.get("min_level") or "error")
        if not ignore_min_level and LEVEL_RANK.get(level, 2) < LEVEL_RANK.get(min_level, 2):
            return

        cooldown = int(alerts_cfg.get("cooldown_minutes", 30))
        if task_id and cooldown > 0 and dao.recent_alert(task_id, level, cooldown):
            self.services.log_store.info(
                "alert",
                "alert.cooldown",
                f"告警处于冷却期，跳过：{subject}",
                task_id=task_id,
                run_id=run_id,
            )
            return

        recipients = self._recipients(task)
        if not recipients:
            self.services.log_store.warn(
                "alert", "alert.no_recipients", f"未配置收件人，告警仅记录：{subject}", task_id=task_id
            )
            return

        mail_settings = mailer.load_mail_settings()
        if not mail_settings.ready():
            self.services.log_store.warn(
                "alert", "alert.smtp_missing", f"SMTP 未配置，告警仅记录：{subject}", task_id=task_id
            )
            return

        alert_id = dao.enqueue_alert(level, task_id, run_id, subject, body, recipients)
        self.services.log_store.info(
            "alert", "alert.enqueued", f"告警已入队：{subject}", task_id=task_id, run_id=run_id
        )
        # 邮件在独立进程发送，这里只启动一个守护线程等待结果，不占用备份线程池
        self._deliver(alert_id, mail_settings, recipients, subject, body)

    def _recipients(self, task: dict | None = None) -> list[str]:
        """收件人统一来自设置页（全局告警配置）。"""
        return list(mailer.load_recipients())

    def _deliver(
        self,
        alert_id: int,
        mail_settings: mailer.MailSettings,
        recipients: list[str],
        subject: str,
        body: str,
    ) -> None:
        """启动独立线程监控邮件子进程，主线程（备份/调度）立即返回。"""
        threading.Thread(
            target=self._deliver_loop,
            args=(alert_id, mail_settings, recipients, subject, body),
            name=f"alert-mail-{alert_id}",
            daemon=True,
        ).start()

    def _deliver_loop(
        self,
        alert_id: int,
        mail_settings: mailer.MailSettings,
        recipients: list[str],
        subject: str,
        body: str,
    ) -> None:
        attempts = max(1, int(self.services.app_config.get("alerts", {}).get("max_attempts", 3)))
        delays = [1, 5, 15]
        last_error = ""
        for index in range(attempts):
            try:
                process = mailer.start_mail_process(mail_settings, recipients, subject, body)
                process.join(timeout=120)
                if process.is_alive():
                    process.terminate()
                    raise RuntimeError("发送进程超时（120 秒）")
                if process.exitcode != 0:
                    raise RuntimeError(f"发送进程退出码 {process.exitcode}")
                dao.mark_alert_sent(alert_id)
                self.services.log_store.info(
                    "alert", "alert.sent", f"告警邮件已发送：{subject} → {', '.join(recipients)}"
                )
                return
            except Exception as exc:  # noqa: BLE001 - 发送失败要重试且不能抛出
                last_error = str(exc)
                final = index == attempts - 1
                dao.mark_alert_failed(alert_id, last_error, final)
                self.services.log_store.error(
                    "alert", "alert.send_failed", f"告警发送失败（第 {index + 1} 次）：{last_error}"
                )
                if final:
                    return
                time.sleep(delays[min(index, len(delays) - 1)])

    # ------------------------------------------------------------ 文案

    def _subject(self, run: dict, task: dict, level: str) -> str:
        kind = run.get("kind")
        code = run.get("error_code") or ""
        if code == "DISK_FULL":
            return f"[磁盘告警] {task['name']} - {run.get('error_message') or '磁盘空间不足'}"
        if kind == "check":
            return f"[校验失败] {task['name']}"
        if kind == "restore_test":
            return f"[恢复演练失败] {task['name']}"
        if kind in ("forget", "prune"):
            return f"[清理失败] {task['name']}"
        if kind == "restore":
            return f"[恢复失败] {task['name']}"
        if run.get("status") == "partial":
            return f"[备份部分失败] {task['name']}"
        suffix = f" - {code}" if code else ""
        return f"[备份失败] {task['name']}{suffix}"

    def _body(self, run: dict, task: dict) -> str:
        base_url = (
            dao.get_setting("system.base_url")
            or f"http://{os.environ.get('RB_HOST', '127.0.0.1')}:{os.environ.get('RB_PORT', '8000')}"
        )
        lines = [
            f"任务：{task['id']}（{task['name']}）",
            f"动作：{run.get('kind')}　触发：{run.get('trigger')}",
            f"状态：{run.get('status')}",
            f"开始：{run.get('started_at')}",
            f"结束：{run.get('finished_at') or '-'}",
            f"耗时：{human_duration(run.get('duration_ms'))}",
            f"仓库：{task['repository_effective']}",
        ]
        if run.get("snapshot_id"):
            lines.append(f"快照：{run['snapshot_id']}")
        if run.get("data_added"):
            lines.append(f"新增数据：{bytefmt.human_bytes(run.get('data_added'))}")
        if run.get("error_code"):
            lines.append(f"错误码：{run['error_code']}")
        if run.get("error_message"):
            lines.append(f"错误信息：{run['error_message']}")
        hint = self._hint(run.get("error_code"))
        if hint:
            lines.append(f"建议：{hint}")
        if run.get("id"):
            lines.append(f"运行记录：#{run['id']}")
        lines.append(f"面板：{base_url}/tasks/{task['id']}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _hint(code: str | None) -> str:
        from app.core.errors import HINTS

        return HINTS.get(code or "", "")
