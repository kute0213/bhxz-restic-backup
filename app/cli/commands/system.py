"""系统类命令：状态、自检、配置、设置、自动升级、管理员密码与审计。"""

from __future__ import annotations

import getpass
import os
import shutil

from app import bootstrap, settings, upgrade
from app.cli.helpers import confirm, parse_bool
from app.cli.output import fmt_bytes, fmt_time
from app.cli.registry import Args, CliError, Command
from app.services import mailer
from app.storage import config_store, dao


def _restic_version(ctx) -> str:
    return ctx.services.environment.get("restic", {}).get("version") or "未找到"


def cmd_status(ctx, _argv: list[str]) -> None:
    tasks = ctx.services.task_service.list_tasks()
    state = ctx.services.scheduler_service.state()
    storage = ctx.services.storage_service.summary()
    payload = {
        "version": settings.VERSION,
        "data_dir": str(settings.DATA_DIR),
        "tasks": len(tasks),
        "enabled_tasks": sum(1 for task in tasks if task["enabled"]),
        "running": ctx.services.scheduler_service.running,
        "scheduled_jobs": state.get("job_count"),
        "concurrency": ctx.services.gate.limit,
        "concurrency_in_use": ctx.services.gate.in_use,
        "vss_concurrency": ctx.services.vss_gate.limit,
        "vss_in_use": ctx.services.vss_gate.in_use,
        "default_read_mode": ctx.services.app_config.get("restic", {}).get("default_read_mode", "vss"),
        "queue_timeout_minutes": ctx.services.app_config["app"].get("queue_timeout_minutes"),
        "restic": _restic_version(ctx),
        "is_admin": bool(ctx.services.environment.get("is_admin")),
        "backup_root": storage.get("backup_root"),
        "backup_root_free": storage.get("free_bytes"),
        "log_db": "就绪" if ctx.services.log_store.ready else "不可用",
        "log_db_error": ctx.services.log_store.db_error,
        "dropped_logs": ctx.services.log_store.dropped,
    }
    ctx.out.data(payload)
    ctx.out.kv(
        {
            "版本": payload["version"],
            "数据目录": payload["data_dir"],
            "任务": f"{payload['tasks']}（启用 {payload['enabled_tasks']}）",
            "调度器": "运行中" if payload["running"] else "未启动",
            "已注册计划": state.get("job_count"),
            "并发备份": f"{payload['concurrency_in_use']}/{payload['concurrency']}",
            "VSS 槽位": f"{payload['vss_in_use']}/{payload['vss_concurrency']}",
            "默认读取模式": "VSS" if payload["default_read_mode"] == "vss" else "非 VSS",
            "排队超时": f"{payload['queue_timeout_minutes']} 分钟",
            "restic": payload["restic"],
            "管理员权限": "是" if payload["is_admin"] else "否",
            "统一备份位置": f"{payload['backup_root']}（剩余 {fmt_bytes(payload['backup_root_free'])}）",
            "日志库": payload["log_db"] + (f"（{payload['log_db_error']}）" if payload["log_db_error"] else ""),
            "丢弃日志": payload["dropped_logs"],
        }
    )


def cmd_doctor(ctx, _argv: list[str]) -> None:
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str, level: str = "error") -> None:
        checks.append({"name": name, "ok": ok, "detail": detail, "level": level})

    data_dir = settings.DATA_DIR
    check("数据目录", data_dir.exists() and os.access(data_dir, os.W_OK), str(data_dir))
    for name in ("CONFIG_DIR", "PASSWORDS_DIR", "TEMP_DIR", "EXPORTS_DIR", "CACHE_DIR", "LOG_DIR", "DB_DIR"):
        path = getattr(settings, name)
        check(name, path.exists() and os.access(path, os.W_OK), str(path))

    restic = _restic_version(ctx)
    check("restic", restic != "未找到", restic)

    tasks = ctx.services.task_service.list_tasks()
    check("任务配置", True, f"{len(tasks)} 个任务", level="warn")
    for error in ctx.services.task_service.errors:
        check("任务解析", False, error)

    check("调度器", ctx.services.scheduler_service.running, "已启动" if ctx.services.scheduler_service.running else "未启动", level="warn")
    check("日志库", ctx.services.log_store.ready, ctx.services.log_store.db_error or "就绪")

    try:
        from app.storage import sqlite

        sqlite.init_db()
        check("SQLite", True, str(settings.DB_FILE))
    except Exception as exc:  # noqa: BLE001
        check("SQLite", False, str(exc))

    root = str(ctx.services.app_config["paths"]["backup_root"])
    probe = root
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    free = 0
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        pass
    threshold = int(ctx.services.app_config.get("alerts", {}).get("disk_free_fail_percent", 5))
    check("备份位置", bool(probe) and os.access(probe, os.W_OK), f"{root}，剩余 {fmt_bytes(free)}")
    if free:
        total = shutil.disk_usage(probe).total
        percent = free / total * 100 if total else 0
        check("磁盘水位", percent >= threshold, f"{percent:.1f}%（阈值 {threshold}%）", level="warn")

    failed = [item for item in checks if not item["ok"]]
    ctx.out.data({"checks": checks, "ok": not failed})
    ctx.out.table(
        ["检查项", "结果", "说明"],
        [[item["name"], "通过" if item["ok"] else "异常", item["detail"]] for item in checks],
    )
    if failed:
        ctx.out.warn(f"{len(failed)} 项需要处理")
    else:
        ctx.out.ok("全部检查通过")


def cmd_config(ctx, argv: list[str]) -> None:
    args = Args(argv)
    section = args.positionals[0] if args.positionals else None
    config = config_store.load_app_config()
    if section:
        if section not in config:
            raise CliError(f"配置段不存在：{section}", f"可用：{', '.join(config.keys())}")
        payload = {section: config[section]}
    else:
        payload = config
    if ctx.out.json_mode:
        ctx.out.emit(payload)
        return
    for key, value in payload.items():
        ctx.out.section(key)
        if isinstance(value, dict):
            ctx.out.kv(value)
        else:
            ctx.out.line(f"  {value}")
    ctx.out.note(f"配置文件：{settings.CONFIG_DIR / 'app.yaml'}")


def cmd_settings(ctx, _argv: list[str]) -> None:
    alerts = ctx.services.app_config.get("alerts", {})
    payload = {
        "smtp": mailer.mail_settings_masked(),
        "alerts": {
            "enabled": bool(alerts.get("enabled", True)),
            "recipients": mailer.load_recipients(),
            "min_level": alerts.get("min_level", "error"),
            "on_success": bool(alerts.get("on_success", False)),
            "cooldown_minutes": int(alerts.get("cooldown_minutes", 30)),
        },
        "storage": ctx.services.storage_service.summary(),
        "admin": {"username": settings.ADMIN_USERNAME},
    }
    if ctx.out.json_mode:
        ctx.out.emit(payload)
        return
    smtp = payload["smtp"]
    ctx.out.section("邮件服务器")
    ctx.out.kv(
        {
            "地址": smtp.get("host") or "未配置",
            "端口": smtp.get("port"),
            "安全": smtp.get("security"),
            "账号": smtp.get("username") or "-",
            "发件人": smtp.get("from_addr") or "-",
        }
    )
    ctx.out.section("告警")
    ctx.out.kv(payload["alerts"])
    ctx.out.section("存储")
    ctx.out.kv(payload["storage"])
    ctx.out.note("修改告警/存储请用 settings set；SMTP 口令请到面板设置页填写")


SETTING_KEYS = {
    "alerts.enabled": "告警总开关（true/false）",
    "alerts.min_level": "最低告警级别（error/warn）",
    "alerts.on_success": "备份成功是否发邮件（true/false）",
    "alerts.cooldown_minutes": "告警冷却分钟数",
    "alerts.recipients": "收件人（逗号分隔）",
    "system.hostname": "快照主机标识",
    "system.max_concurrent_tasks": "普通最大并发备份数（1~16，立即生效）",
    "system.vss_max_concurrent_tasks": "VSS 最大并发备份数（1~16，默认 1）",
    "system.default_read_mode": "默认备份读取模式（vss / normal）",
    "system.queue_timeout_minutes": "排队超时分钟数（1~1440，立即生效）",
    "storage.backup_root": "统一备份位置（需配合 --apply-mode）",
}


def cmd_settings_set(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("apply-mode",), flags=("dry-run",))
    key = args.positional(0, "配置键")
    value = args.positional(1, "配置值")
    if key not in SETTING_KEYS:
        raise CliError(f"不支持的配置键：{key}", "可用：" + ", ".join(SETTING_KEYS))

    if key == "storage.backup_root":
        mode = args.get("apply-mode") or "new_only"
        if args.flag("dry-run"):
            preview = ctx.services.storage_service.preview(value)
            if ctx.out.json_mode:
                ctx.out.emit(preview)
            else:
                ctx.out.kv(
                    {
                        "新位置": preview["new_root"],
                        "受影响任务": len(preview["affected"]),
                        "需迁移数据": fmt_bytes(preview["required_free_bytes"]),
                        "目标剩余": fmt_bytes(preview["target_free_bytes"]),
                    }
                )
                ctx.out.note("预演结束，未写入")
            return
        if not ctx.yes:
            preview = ctx.services.storage_service.preview(value)
            if ctx.out.json_mode:
                ctx.out.emit(preview)
            else:
                ctx.out.kv(
                    {
                        "新位置": preview["new_root"],
                        "受影响任务": len(preview["affected"]),
                        "需迁移数据": fmt_bytes(preview["required_free_bytes"]),
                        "目标剩余": fmt_bytes(preview["target_free_bytes"]),
                    }
                )
            if not confirm(ctx, "确认修改统一备份位置？"):
                ctx.out.warn("已取消")
                return
        result = ctx.services.storage_service.update(value, apply_mode=mode, dry_run=False)
        ctx.out.ok(f"统一备份位置已更新为 {result['new_root']}（模式 {mode}）")
        return

    if key == "alerts.recipients":
        recipients = [item.strip() for item in value.replace("，", ",").split(",") if item.strip()]
        mailer.save_recipients(recipients)
        ctx.out.ok(f"收件人已更新：{', '.join(recipients) or '（空）'}")
        return

    config = config_store.load_app_config()
    if key == "system.hostname":
        config.setdefault("app", {})["hostname"] = value.strip()
        config_store.save_app_config(config)
        ctx.services.reload_all(force=True)
        ctx.out.ok(f"主机标识已更新：{value.strip()}")
        return

    if key == "system.max_concurrent_tasks":
        if not value.isdigit() or not 1 <= int(value) <= 16:
            raise CliError("普通最大并发备份数必须是 1~16 的整数")
        config.setdefault("app", {})["max_concurrent_tasks"] = int(value)
        config_store.save_app_config(config)
        ctx.services.reload_all(force=True)
        ctx.out.ok(f"普通最大并发备份数已调整为 {value}（立即生效，正在执行的备份不受影响）")
        return

    if key == "system.vss_max_concurrent_tasks":
        if not value.isdigit() or not 1 <= int(value) <= 16:
            raise CliError("VSS 最大并发备份数必须是 1~16 的整数")
        config.setdefault("app", {})["vss_max_concurrent_tasks"] = int(value)
        config_store.save_app_config(config)
        ctx.services.reload_all(force=True)
        ctx.out.ok(f"VSS 最大并发备份数已调整为 {value}（默认 1，建议保持 1）")
        return

    if key == "system.default_read_mode":
        mode = value.strip().lower()
        if mode not in ("vss", "normal"):
            raise CliError("默认读取模式只能是 vss 或 normal")
        config.setdefault("restic", {})["default_read_mode"] = mode
        config_store.save_app_config(config)
        ctx.services.reload_all(force=True)
        ctx.out.ok(f"默认备份读取模式已调整为 {mode}")
        return

    if key == "system.queue_timeout_minutes":
        if not value.isdigit() or not 1 <= int(value) <= 1440:
            raise CliError("排队超时必须是 1~1440 的整数分钟")
        config.setdefault("app", {})["queue_timeout_minutes"] = int(value)
        config_store.save_app_config(config)
        ctx.services.reload_all(force=True)
        ctx.out.ok(f"排队超时已调整为 {value} 分钟（任务未单独设置时生效）")
        return

    section, field = key.split(".", 1)
    target = config.setdefault(section, {})
    if field in ("enabled", "on_success"):
        target[field] = parse_bool(value)
    elif field == "cooldown_minutes":
        if not value.isdigit():
            raise CliError("冷却时间必须是整数")
        target[field] = int(value)
    elif field == "min_level":
        level = value.lower()
        if level not in ("error", "warn"):
            raise CliError("最低级别只能是 error 或 warn")
        target[field] = level
    config_store.save_app_config(config)
    ctx.services.reload_all(force=True)
    ctx.out.ok(f"已更新 {key} = {target[field]}")


def cmd_upgrade(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=("dry-run",))
    summary = upgrade.run(dry_run=args.flag("dry-run"))
    if ctx.out.json_mode:
        ctx.out.emit(summary)
        return
    prefix = "[预演] " if args.flag("dry-run") else ""
    ctx.out.line(f"{prefix}配置结构版本：{summary['config_version']}")
    if summary["app_config"]:
        ctx.out.line(f"{prefix}app.yaml 补键：{', '.join(summary['app_config'])}")
    for task_id, keys in summary.get("tasks", {}).items():
        ctx.out.line(f"{prefix}任务 {task_id}：{', '.join(keys)}")
    database = summary["database"]
    ctx.out.line(
        f"{prefix}数据库：SQLite={'就绪' if database['sqlite'] else '待初始化'} "
        f"DuckDB={'就绪' if database['duckdb'] else '待初始化'}"
        + (f" 错误：{database['error']}" if database.get("error") else "")
    )
    if not summary["changed"]:
        ctx.out.ok("配置已是最新，无需变更")


def cmd_password(ctx, argv: list[str]) -> None:
    from app.security import auth

    args = Args(argv, allowed=("password",))
    password = args.get("password") or ""
    if not password:
        password = getpass.getpass("新的管理员密码：")
        again = getpass.getpass("再输入一次：")
        if password != again:
            raise CliError("两次输入不一致")
    if len(password) < 8:
        raise CliError("密码至少 8 位")
    auth.reset_admin_password(password)
    ctx.out.ok("管理员密码已重置，请用新密码登录面板")


def cmd_paths(ctx, _argv: list[str]) -> None:
    items = {
        "数据目录": str(settings.DATA_DIR),
        "配置": str(settings.CONFIG_DIR),
        "任务配置": str(settings.TASKS_DIR),
        "仓库": str(settings.DEFAULT_BACKUP_ROOT),
        "密码文件": str(settings.PASSWORDS_DIR),
        "临时目录": str(settings.TEMP_DIR),
        "日志": str(settings.LOG_DIR),
        "导出": str(settings.EXPORTS_DIR),
        "SQLite": str(settings.DB_FILE),
        "DuckDB": str(settings.DUCKDB_FILE),
    }
    if ctx.out.json_mode:
        ctx.out.emit(items)
        return
    ctx.out.kv(items)


def cmd_audit(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("limit", "page"), aliases={"-n": "limit"})
    limit = max(1, args.int("limit", 30) or 30)
    page = max(1, args.int("page", 1) or 1)
    rows = dao.list_audit(limit=limit, offset=(page - 1) * limit)
    ctx.out.data(rows)
    ctx.out.table(
        ["时间", "操作者", "动作", "对象", "详情"],
        [
            [
                fmt_time(row.get("created_at")),
                row.get("actor"),
                row.get("action"),
                row.get("target") or "-",
                str(row.get("detail") or "")[:80],
            ]
            for row in rows
        ],
    )


def cmd_storage(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=("dry-run",), allowed=("preview",))
    if args.get("preview"):
        result = ctx.services.storage_service.preview(args.get("preview"))
        if ctx.out.json_mode:
            ctx.out.emit(result)
            return
        ctx.out.kv(
            {
                "当前": result["old_root"],
                "新位置": result["new_root"],
                "受影响任务": len(result["affected"]),
                "需迁移": fmt_bytes(result["required_free_bytes"]),
                "目标剩余": fmt_bytes(result["target_free_bytes"]),
                "阻塞": "；".join(result["blocking_errors"]) or "无",
            }
        )
        return
    summary = ctx.services.storage_service.summary()
    if ctx.out.json_mode:
        ctx.out.emit(summary)
        return
    ctx.out.kv(
        {
            "统一备份位置": summary["backup_root"],
            "可写": "是" if summary["writable"] else "否",
            "剩余空间": fmt_bytes(summary["free_bytes"]),
            "总容量": fmt_bytes(summary["total_bytes"]),
            "跟随全局的任务": summary["task_count_default"],
            "自定义目录任务": summary["task_count_custom"],
        }
    )


def cmd_doctor_env(ctx, _argv: list[str]) -> None:
    env = bootstrap.environment(ctx.services.app_config["restic"].get("executable", "restic"))
    if ctx.out.json_mode:
        ctx.out.emit(env)
        return
    ctx.out.kv(
        {
            "restic": env["restic"].get("version") or "未找到",
            "restic 路径": env["restic"].get("path") or "-",
            "管理员权限": "是" if env["is_admin"] else "否",
            "平台": env.get("platform"),
        }
    )


def register(registry) -> None:
    def add(name, summary, usage, handler, **kwargs):
        registry.add(Command(name=name, summary=summary, usage=usage, handler=handler, group="系统", **kwargs))

    add("status", "查看服务、调度、日志与存储总体状态", "status", cmd_status, aliases=("st",))
    add("doctor", "环境自检：目录、restic、数据库、磁盘水位", "doctor", cmd_doctor)
    add("env", "查看 restic 与系统环境", "env", cmd_doctor_env)
    add(
        "config show",
        "查看 app.yaml 配置（可指定段）",
        "config show [app|paths|restic|alerts|logging]",
        cmd_config,
        aliases=("config",),
    )
    add(
        "settings show",
        "查看 SMTP、告警、存储与管理员信息",
        "settings show",
        cmd_settings,
        aliases=("settings",),
    )
    add(
        "settings set",
        "修改告警/主机/统一备份位置等设置",
        "settings set <键> <值> [--apply-mode new_only|follow] [--dry-run]",
        cmd_settings_set,
        examples=("settings set alerts.on_success true", "settings set storage.backup_root D:/backups --apply-mode new_only"),
        detail="可用键：" + "；".join(f"{key}（{desc}）" for key, desc in SETTING_KEYS.items()),
    )
    add("upgrade", "检查并补齐配置与数据库结构（幂等）", "upgrade [--dry-run]", cmd_upgrade)
    add("password", "重置管理员密码", "password [--password 新密码]", cmd_password, aliases=("reset-password",))
    add("paths", "显示所有数据路径", "paths", cmd_paths)
    add("audit", "查看审计日志", "audit [--limit 30] [--page 1]", cmd_audit)
    add("storage", "查看统一备份位置与磁盘占用（可预演迁移）", "storage [--preview 新路径]", cmd_storage)
