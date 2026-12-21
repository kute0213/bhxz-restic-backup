#!/usr/bin/env python3
"""命令行入口：serve / shell / run-task / check / restore / forget / reload / upgrade / reset-password。"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time

from app import bootstrap, settings, upgrade
from app.storage import dao


def build_app():
    from app import create_app

    return create_app(start_services=True)


def emit(services, level: str, event: str, message: str, module: str = "cli") -> None:
    """CLI 输出统一入口：一律经日志模块，带 `[时间] [级别] [模块] [事件]` 前缀。"""
    store = getattr(services, "log_store", None)
    if store is None:
        return
    store.log(level, module, event, message)


def open_logging(console: bool = True):
    """只启动日志模块，供不需要业务服务的命令（upgrade / reset-password）使用。"""
    from app.storage import config_store
    from app.storage.log_store import LogStore

    cfg = (config_store.load_app_config() or {}).get("logging", {})
    store = LogStore(
        cfg.get("duckdb_file") or settings.DUCKDB_FILE,
        int(cfg.get("retention_days", 180)),
        cfg.get("level", "INFO"),
    )
    store.start(console=console)
    return store


def log_upgrade(services, summary: dict) -> None:
    """自动升级摘要统一走日志（无变化时不输出）。"""
    if not summary.get("changed"):
        return
    emit(
        services,
        "INFO",
        "cli.upgrade",
        f"自动升级：app.yaml 补 {len(summary.get('app_config') or [])} 个键，"
        f"{len(summary.get('tasks') or {})} 个任务配置已补齐默认值",
    )


def build_offline_services():
    """CLI 单次操作用：不启动调度器，只启动日志与配置。"""
    from app.services import Services

    prepared = bootstrap.prepare()
    services = Services()
    # CLI 的所有输出本身就是日志，控制台落点必须开启
    services.log_store.start(console=True)
    services.task_service.reload(force=True)
    emit(services, "INFO", "cli.data_dir", f"数据目录：{settings.DATA_DIR}")
    log_upgrade(services, prepared.get("upgrade") or {})
    return services


def wait_run(services, run_id: int, timeout: int = 24 * 3600, follow_prune: bool = False) -> dict:
    deadline = time.time() + timeout
    last_status = None
    while time.time() < deadline:
        run = dao.get_run(run_id)
        if run and run["status"] != last_status:
            last_status = run["status"]
            level = "ERROR" if run["status"] in ("failed", "interrupted") else "INFO"
            detail = f"运行 #{run_id} {run['kind']} → {run['status']}"
            if run.get("error_code"):
                detail += f"（{run['error_code']}）"
            emit(services, level, "cli.run.status", detail)
        if run and run["status"] in ("success", "failed", "partial", "canceled", "interrupted"):
            if follow_prune and run["kind"] == "forget" and run["status"] == "success":
                return run
            return run
        time.sleep(1)
    return dao.get_run(run_id) or {}


def cmd_serve(args: argparse.Namespace) -> int:
    app = build_app()
    services = app.extensions["services"]
    emit(
        services,
        "INFO",
        "cli.serve",
        f"统一备份位置：{services.app_config['paths']['backup_root']}",
    )
    emit(services, "INFO", "cli.serve", f"面板地址：http://{args.host}:{args.port}")

    if args.mode == "shell":
        # serve + shell：面板在后台线程常驻，前台提供命令控制台，日志继续输出到控制台
        server = None
        try:
            from waitress import create_server

            server = create_server(app, host=args.host, port=args.port, threads=max(8, args.threads))
            threading.Thread(target=server.run, name="rb-panel", daemon=True).start()
            services.log_store.enable_console()
            emit(services, "INFO", "cli.serve", "面板已在后台启动，可直接在控制台执行命令；退出 shell 将同时停止面板。")
            from app.cli import run_shell

            code = run_shell(
                services,
                panel_url=f"http://{args.host}:{args.port}",
                keep_alive_on_eof=True,
            )
            if code == 3:
                # stdin 被关闭（例如 MCSM 以 DEVNULL 启动）：保持面板常驻，等待进程被终止
                emit(services, "INFO", "cli.serve", "标准输入已关闭，面板继续运行；如需停止请终止进程。")
                threading.Event().wait()
            return code
        finally:
            if server is not None:
                try:
                    server.close()
                except Exception:  # noqa: BLE001
                    pass
            services.shutdown()
    try:
        if args.debug:
            app.run(host=args.host, port=args.port, debug=True, use_reloader=False)
        else:
            from waitress import serve

            # SSE 长连接会长期占用工作线程，线程数需大于「同时在线的日志页 + 普通请求」
            serve(app, host=args.host, port=args.port, threads=max(8, args.threads))
    finally:
        services.shutdown()
    return 0


def cmd_run_task(args: argparse.Namespace) -> int:
    services = build_offline_services()
    try:
        run_id = services.backup_service.start(args.task_id, trigger="cli", full=True if args.full else None)
        run = wait_run(services, run_id)
        ok = run.get("status") in ("success", "partial")
        emit(
            services,
            "INFO" if ok else "ERROR",
            "cli.run.done",
            f"备份结果：{run.get('status')}　快照={run.get('snapshot_id') or '-'}　"
            f"新增={run.get('files_new')} 文件　数据={run.get('data_added')} 字节",
        )
        return 0 if ok else 1
    finally:
        services.shutdown()


def cmd_check(args: argparse.Namespace) -> int:
    services = build_offline_services()
    try:
        run_id = services.verify_service.start_check(args.task_id, args.subset, trigger="cli")
        run = wait_run(services, run_id)
        ok = run.get("status") == "success"
        emit(
            services,
            "INFO" if ok else "ERROR",
            "cli.check.done",
            f"校验结果：{run.get('status')} {run.get('error_message') or ''}".rstrip(),
        )
        return 0 if ok else 1
    finally:
        services.shutdown()


def cmd_forget(args: argparse.Namespace) -> int:
    services = build_offline_services()
    try:
        run_id = services.retention_service.start(args.task_id, trigger="cli", prune=not args.no_prune)
        run = wait_run(services, run_id)
        ok = run.get("status") == "success"
        emit(
            services,
            "INFO" if ok else "ERROR",
            "cli.forget.done",
            f"清理结果：{run.get('status')} {run.get('error_message') or ''}".rstrip(),
        )
        return 0 if ok else 1
    finally:
        services.shutdown()


def cmd_restore(args: argparse.Namespace) -> int:
    services = build_offline_services()
    try:
        result = services.restore_service.start(
            args.task_id,
            args.snapshot,
            target_dir=args.target or None,
            cleanup_after=args.cleanup,
            strip_components=not args.keep_structure,
        )
        run = wait_run(services, result["run_id"])
        ok = run.get("status") == "success"
        emit(
            services,
            "INFO" if ok else "ERROR",
            "cli.restore.done",
            f"恢复结果：{run.get('status')} → {result['target_dir']}",
        )
        return 0 if ok else 1
    finally:
        services.shutdown()


def cmd_upgrade(args: argparse.Namespace) -> int:
    summary = upgrade.run(dry_run=args.dry_run)
    store = open_logging()
    try:
        prefix = "[预演] " if args.dry_run else ""
        store.info("cli", "cli.upgrade", f"{prefix}配置结构版本：{summary['config_version']}")
        if summary["app_config"]:
            store.info("cli", "cli.upgrade", f"{prefix}app.yaml 补键：{', '.join(summary['app_config'])}")
        for task_id, keys in (summary["tasks"] or {}).items():
            store.info("cli", "cli.upgrade", f"{prefix}任务 {task_id} 补键：{', '.join(keys)}")
        database = summary["database"]
        detail = (
            f"{prefix}数据库：SQLite={'就绪' if database['sqlite'] else '待初始化'} "
            f"DuckDB={'就绪' if database['duckdb'] else '待初始化'}"
        )
        if database.get("error"):
            store.warn("cli", "cli.upgrade", f"{detail} 错误：{database['error']}")
        else:
            store.info("cli", "cli.upgrade", detail)
        if not summary["changed"]:
            store.info("cli", "cli.upgrade", f"{prefix}配置已是最新，无需变更")
        return 0
    finally:
        store.stop()


def cmd_shell(args: argparse.Namespace) -> int:
    """交互式命令控制台：所有输出经过日志模块，带统一前缀。"""
    from app.cli import run_shell
    from app.services import Services

    bootstrap.prepare()
    services = Services()
    # 输出即日志：单次 JSON 模式必须保持纯净，其余场景开启控制台落点
    services.start(console=False if (args.exec and args.json) else True)
    try:
        return run_shell(services, once=args.exec, json_mode=args.json)
    finally:
        services.shutdown()


def cmd_reload(_args: argparse.Namespace) -> int:
    services = build_offline_services()
    try:
        result = services.task_service.reload(force=True)
        if not result.get("ok"):
            emit(services, "ERROR", "cli.reload.failed", "配置重载失败：")
            for error in result.get("errors", []):
                emit(services, "ERROR", "cli.reload.failed", f"  - {error}")
            return 1
        emit(
            services,
            "INFO",
            "cli.reload",
            f"配置重载完成：新增 {result['added']} 更新 {result['updated']} 移除 {result['removed']}",
        )
        return 0
    finally:
        services.shutdown()


def cmd_reset_password(args: argparse.Namespace) -> int:
    from app.security import auth

    bootstrap.prepare()
    store = open_logging()
    try:
        password = args.password
        if not password:
            import getpass

            password = getpass.getpass("新的管理员密码：")
        if len(password) < 8:
            store.warn("cli", "cli.password", "管理员密码至少 8 位")
            return 1
        auth.reset_admin_password(password)
        store.info("cli", "cli.password", "管理员密码已重置，请用新密码登录面板")
        return 0
    finally:
        store.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cli.py", description="Windows 服务器增量备份系统")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="启动面板与内置调度（常驻）")
    serve.add_argument("mode", nargs="?", choices=("shell",), default=None, help="附加 shell：python cli.py serve shell")
    serve.add_argument("--host", default=os.environ.get("RB_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("RB_PORT", "8000")))
    serve.add_argument("--debug", action="store_true")
    serve.add_argument(
        "--threads",
        type=int,
        default=int(os.environ.get("RB_THREADS", "32")),
        help="Waitress 工作线程数（默认 32；SSE 日志长连接会各占一个线程）",
    )
    serve.set_defaults(func=cmd_serve)

    shell = sub.add_parser("shell", help="进入交互式命令控制台（推荐日常运维使用）")
    shell.add_argument("-c", "--exec", default=None, help="只执行一条指令后退出")
    shell.add_argument("--json", action="store_true", help="以 JSON 输出结果（配合 -c 适合脚本）")
    shell.set_defaults(func=cmd_shell)

    run_task = sub.add_parser("run-task", help="立即备份一个任务（排障用）")
    run_task.add_argument("task_id")
    run_task.add_argument("--full", action="store_true", help="打全量基线")
    run_task.set_defaults(func=cmd_run_task)

    check = sub.add_parser("check", help="手动执行 restic check")
    check.add_argument("task_id")
    check.add_argument("--subset", default=None, help="抽样比例，如 5%%")
    check.set_defaults(func=cmd_check)

    forget = sub.add_parser("forget", help="手动执行保留策略")
    forget.add_argument("task_id")
    forget.add_argument("--no-prune", action="store_true")
    forget.set_defaults(func=cmd_forget)

    restore = sub.add_parser("restore", help="恢复快照到指定目录")
    restore.add_argument("task_id")
    restore.add_argument("snapshot", nargs="?", default="latest")
    restore.add_argument("target", nargs="?", default=None)
    restore.add_argument("--cleanup", action="store_true", help="校验后删除临时目录")
    restore.add_argument(
        "--keep-structure",
        action="store_true",
        help="保留 restic 原始目录结构（默认剥离 C:/Users 等源路径前缀）",
    )
    restore.set_defaults(func=cmd_restore)

    upgrade_cmd = sub.add_parser("upgrade", help="检查并补齐配置文件、数据库结构（幂等）")
    upgrade_cmd.add_argument("--dry-run", action="store_true", help="只检查不写入")
    upgrade_cmd.set_defaults(func=cmd_upgrade)

    reload_cmd = sub.add_parser("reload", help="强制热重载任务配置")
    reload_cmd.set_defaults(func=cmd_reload)

    reset = sub.add_parser("reset-password", help="重置管理员密码")
    reset.add_argument("--password", default=None)
    reset.set_defaults(func=cmd_reset_password)

    args = parser.parse_args(argv)
    # 自动升级由 bootstrap.prepare() 统一执行（幂等），其摘要也经日志模块输出
    return int(args.func(args) or 0)


if __name__ == "__main__":
    from multiprocessing import freeze_support

    freeze_support()
    sys.exit(main())
