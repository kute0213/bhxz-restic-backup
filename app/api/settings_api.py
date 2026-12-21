"""设置接口：SMTP、告警、系统信息、统一备份位置。"""

from __future__ import annotations

from flask import Blueprint

from app import settings
from app.api.common import ApiError, audit, body, login_required, ok, services
from app.services import mailer
from app.storage import config_store, dao

bp = Blueprint("settings_api", __name__, url_prefix="/api/settings")


@bp.get("")
@login_required
def get_settings():
    svc = services()
    alerts_cfg = svc.app_config.get("alerts", {})
    return ok(
        {
            "smtp": mailer.mail_settings_masked(),
            "alerts": {
                "enabled": bool(alerts_cfg.get("enabled", True)),
                "recipients": mailer.load_recipients(),
                "min_level": alerts_cfg.get("min_level", "error"),
                "on_success": bool(alerts_cfg.get("on_success", False)),
                "cooldown_minutes": int(alerts_cfg.get("cooldown_minutes", 30)),
                "max_attempts": int(alerts_cfg.get("max_attempts", 3)),
            },
            "storage": svc.storage_service.summary(),
            "system": {
                "hostname": svc.app_config["app"].get("hostname"),
                "timezone": svc.app_config["app"].get("timezone"),
                "base_url": dao.get_setting("system.base_url") or "",
                "max_concurrent_tasks": svc.app_config["app"].get("max_concurrent_tasks"),
                "vss_max_concurrent_tasks": svc.app_config["app"].get("vss_max_concurrent_tasks"),
                "queue_timeout_minutes": svc.app_config["app"].get("queue_timeout_minutes"),
                "task_timeout_minutes": svc.app_config["app"].get("task_timeout_minutes"),
                "default_read_mode": svc.app_config.get("restic", {}).get("default_read_mode", "vss"),
            },
            "admin": {
                "username": settings.ADMIN_USERNAME,
                "password_updated_at": dao.get_setting("admin.password_updated_at"),
            },
        }
    )


@bp.put("")
@login_required
def update_settings():
    data = body()
    svc = services()

    if isinstance(data.get("smtp"), dict):
        mailer.save_mail_settings(data["smtp"])

    if isinstance(data.get("alerts"), dict):
        alerts = data["alerts"]
        if "recipients" in alerts and isinstance(alerts["recipients"], list):
            mailer.save_recipients([str(item) for item in alerts["recipients"]])
        config = config_store.load_app_config()
        section = config.setdefault("alerts", {})
        if "enabled" in alerts:
            section["enabled"] = bool(alerts["enabled"])
        if "min_level" in alerts:
            level = str(alerts["min_level"]).lower()
            if level not in ("error", "warn"):
                raise ApiError("VALIDATION_FAILED", "min_level 只能是 error 或 warn", 422, "alerts.min_level")
            section["min_level"] = level
        if "on_success" in alerts:
            section["on_success"] = bool(alerts["on_success"])
        if "cooldown_minutes" in alerts:
            try:
                section["cooldown_minutes"] = max(0, int(alerts["cooldown_minutes"]))
            except (TypeError, ValueError):
                raise ApiError("VALIDATION_FAILED", "冷却时间必须是整数", 422, "alerts.cooldown_minutes") from None
        config_store.save_app_config(config)
        svc.reload_all(force=True)

    if isinstance(data.get("system"), dict):
        system = data["system"]
        if "base_url" in system:
            dao.set_setting("system.base_url", str(system["base_url"]).strip())
        if "hostname" in system:
            config = config_store.load_app_config()
            config.setdefault("app", {})["hostname"] = str(system["hostname"]).strip()
            config_store.save_app_config(config)
            svc.reload_all(force=True)
        if "max_concurrent_tasks" in system:
            try:
                concurrency = int(system["max_concurrent_tasks"])
            except (TypeError, ValueError):
                raise ApiError(
                    "VALIDATION_FAILED", "普通最大并发备份数必须是整数", 422, "system.max_concurrent_tasks"
                ) from None
            if concurrency < 1 or concurrency > 16:
                raise ApiError(
                    "VALIDATION_FAILED", "普通最大并发备份数必须在 1~16 之间", 422, "system.max_concurrent_tasks"
                )
            config = config_store.load_app_config()
            config.setdefault("app", {})["max_concurrent_tasks"] = concurrency
            config_store.save_app_config(config)
            svc.reload_all(force=True)
        if "vss_max_concurrent_tasks" in system:
            try:
                vss_concurrency = int(system["vss_max_concurrent_tasks"])
            except (TypeError, ValueError):
                raise ApiError(
                    "VALIDATION_FAILED", "VSS 最大并发备份数必须是整数", 422, "system.vss_max_concurrent_tasks"
                ) from None
            if vss_concurrency < 1 or vss_concurrency > 16:
                raise ApiError(
                    "VALIDATION_FAILED",
                    "VSS 最大并发备份数必须在 1~16 之间",
                    422,
                    "system.vss_max_concurrent_tasks",
                )
            config = config_store.load_app_config()
            config.setdefault("app", {})["vss_max_concurrent_tasks"] = vss_concurrency
            config_store.save_app_config(config)
            svc.reload_all(force=True)
        if "default_read_mode" in system:
            read_mode = str(system["default_read_mode"] or "").strip().lower()
            if read_mode not in ("vss", "normal"):
                raise ApiError(
                    "VALIDATION_FAILED", "默认读取模式只能是 vss 或 normal", 422, "system.default_read_mode"
                )
            config = config_store.load_app_config()
            config.setdefault("restic", {})["default_read_mode"] = read_mode
            config_store.save_app_config(config)
            svc.reload_all(force=True)
        if "queue_timeout_minutes" in system:
            try:
                timeout = int(system["queue_timeout_minutes"])
            except (TypeError, ValueError):
                raise ApiError(
                    "VALIDATION_FAILED", "排队超时必须是整数分钟", 422, "system.queue_timeout_minutes"
                ) from None
            if timeout < 1 or timeout > 1440:
                raise ApiError(
                    "VALIDATION_FAILED", "排队超时必须在 1~1440 分钟之间", 422, "system.queue_timeout_minutes"
                )
            config = config_store.load_app_config()
            config.setdefault("app", {})["queue_timeout_minutes"] = timeout
            config_store.save_app_config(config)
            svc.reload_all(force=True)

    audit("settings.update")
    return ok({"saved": True})


@bp.post("/mail/test")
@login_required
def mail_test():
    data = body()
    recipients = [str(item).strip() for item in (data.get("to") or []) if str(item).strip()]
    if not recipients:
        recipients = mailer.load_recipients()
    if not recipients:
        raise ApiError("VALIDATION_FAILED", "请先填写收件人", 422, "to")
    try:
        services().alert_service.send_test(recipients)
    except Exception as exc:  # noqa: BLE001
        raise ApiError("MAIL_FAILED", f"测试邮件发送失败：{exc}", 500) from None
    audit("settings.mail_test", detail={"to": recipients})
    return ok({"sent": True, "to": recipients})


@bp.post("/mail/test-saved")
@login_required
def mail_test_saved():
    recipients = mailer.load_recipients()
    if not recipients:
        raise ApiError("VALIDATION_FAILED", "尚未配置收件人列表", 422, "recipients")
    try:
        services().alert_service.send_test(recipients)
    except Exception as exc:  # noqa: BLE001
        raise ApiError("MAIL_FAILED", f"测试邮件发送失败：{exc}", 500) from None
    audit("settings.mail_test_saved", detail={"to": recipients})
    return ok({"sent": True, "to": recipients})


@bp.get("/storage")
@login_required
def get_storage():
    return ok(services().storage_service.summary())


@bp.put("/storage")
@login_required
def update_storage():
    data = body()
    root = str(data.get("backup_root") or "").strip()
    mode = str(data.get("apply_mode") or "new_only")
    dry_run = bool(data.get("dry_run", True))
    svc = services()
    result = svc.storage_service.update(root, apply_mode=mode, dry_run=dry_run)
    if not dry_run:
        audit("settings.storage", "backup_root", {"new_root": root, "mode": mode})
    return ok(result)
