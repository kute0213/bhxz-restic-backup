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


def build_offline_services():
    """CLI 单次操作用：不启动调度器，只启动日志与配置。"""
    from app.services import Services

    bootstrap.prepare()
    services = Services()
    services.log_store.start()
    services.task_service.reload(force=True)
    return services


def wait_run(services, run_id: int, timeout: int = 24 * 3600, follow_prune: bool = False) -> dict:
    deadline = time.time() + timeout
    last_status = None
    while time.time() < deadline:
        run = dao.get_run(run_id)
        if run and run["status"] != last_status:
            last_status = run["status"]
            print(f"[{run['status']}] run #{run_id} {run['kind']} {run['error_code'] or ''}", flush=True)
        if run and run["status"] in ("success", "failed", "partial", "canceled", "interrupted"):
            if follow_prune and run["kind"] == "forget" and run["status"] == "success":
                return run
            return run
        time.sleep(1)
    return dao.get_run(run_id) or {}


def cmd_serve(args: argparse.Namespace) -> int:
    app = build_app()
    services = app.extensions["services"]
    env = services.environment
    print(f"restic: {env.get('restic', {}).get('version') or '未找到'}")
    print(f"管理员权限: {'是' if env.get('is_admin') else '否'}")
    print(f"统一备份位置: {services.app_config['paths']['backup_root']}")
    print(f"面板地址: http://{args.host}:{args.port}")

    if args.mode == "shell":
        # serve + shell：面板在后台线程常驻，前台提供命令控制台，日志继续输出到控制台
        server = None
        try:
            from waitress import create_server

            server = create_server(app, host=args.host, port=args.port, threads=max(8, args.threads))
            threading.Thread(target=server.run, name="rb-panel", daemon=True).start()
            print("面板已在后台启动，可直接在控制台执行命令；退出 shell 将同时停止面板。")
            from app.cli import run_shell

            code = run_shell(
                services,
                panel_url=f"http://{args.host}:{args.port}",
                console_logs=True,
                keep_alive_on_eof=True,
            )
            if code == 3:
                # stdin 被关闭（例如 MCSM 以 DEVNULL 启动）：保持面板常驻，等待进程被终止
                print("标准输入已关闭，面板继续运行；如需停止请终止进程。", flush=True)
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
        print(
            f"结果: {run.get('status')} 快照={run.get('snapshot_id') or '-'} "
            f"新增={run.get('files_new')} 文件 数据={run.get('data_added')} 字节"
        )
        return 0 if run.get("status") in ("success", "partial") else 1
    finally:
        services.shutdown()


def cmd_check(args: argparse.Namespace) -> int:
    services = build_offline_services()
    try:
        run_id = services.verify_service.start_check(args.task_id, args.subset, trigger="cli")
        run = wait_run(services, run_id)
        print(f"校验结果: {run.get('status')} {run.get('error_message') or ''}")
        return 0 if run.get("status") == "success" else 1
    finally:
        services.shutdown()


def cmd_forget(args: argparse.Namespace) -> int:
    services = build_offline_services()
    try:
        run_id = services.retention_service.start(args.task_id, trigger="cli", prune=not args.no_prune)
        run = wait_run(services, run_id)
        print(f"清理结果: {run.get('status')} {run.get('error_message') or ''}")
        return 0 if run.get("status") == "success" else 1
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
        print(f"恢复结果: {run.get('status')} → {result['target_dir']}")
        return 0 if run.get("status") == "success" else 1
    finally:
        services.shutdown()


def cmd_upgrade(args: argparse.Namespace) -> int:
    summary = upgrade.run(dry_run=args.dry_run)
    prefix = "[预演] " if args.dry_run else ""
    print(f"{prefix}配置结构版本：{summary['config_version']}")
    if summary["app_config"]:
        print(f"{prefix}app.yaml 补键：{', '.join(summary['app_config'])}")
    if summary["tasks"]:
        for task_id, keys in summary["tasks"].items():
            print(f"{prefix}任务 {task_id} 补键：{', '.join(keys)}")
    database = summary["database"]
    print(
        f"{prefix}数据库：SQLite={'就绪' if database['sqlite'] else '待初始化'} "
        f"DuckDB={'就绪' if database['duckdb'] else '待初始化'}"
        + (f" 错误：{database['error']}" if database.get("error") else "")
    )
    if not summary["changed"]:
        print(f"{prefix}配置已是最新，无需变更")
    return 0


def cmd_shell(args: argparse.Namespace) -> int:
    """交互式命令控制台：日志控制台落点关闭，命令输出顺序完全可控。"""
    from app.cli import run_shell
    from app.services import Services

    bootstrap.prepare()
    services = Services()
    services.start(console=False)
    try:
        return run_shell(services, once=args.exec, json_mode=args.json)
    finally:
        services.shutdown()


def cmd_reload(_args: argparse.Namespace) -> int:
    services = build_offline_services()
    try:
        result = services.task_service.reload(force=True)
        if not result.get("ok"):
            print("重载失败：")
            for error in result.get("errors", []):
                print(f"  - {error}")
            return 1
        print(f"重载完成：新增 {result['added']} 更新 {result['updated']} 移除 {result['removed']}")
        return 0
    finally:
        services.shutdown()


def cmd_reset_password(args: argparse.Namespace) -> int:
    from app.security import auth

    bootstrap.prepare()
    password = args.password
    if not password:
        import getpass

        password = getpass.getpass("新的管理员密码：")
    if len(password) < 8:
        print("密码至少 8 位")
        return 1
    auth.reset_admin_password(password)
    print("管理员密码已重置，请用新密码登录面板")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cli.py", description="Windows 服务器增量备份系统")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="启动面板与内置调度（常驻）")
    serve.add_argument("mode", nargs="?", choices=("shell",), default=None, help="附加 shell：python cli.py serve shell")
    serve.add_argument("--host", default=os.environ.get("RB_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("RB_PORT", "8000")))
    serve.add_argument("--debug", action="store_true")
    serve.add_argument(
        "--threads", type=int, default=int(os.environ.get("RB_THREADS", "16")), help="Waitress 工作线程数（默认 16）"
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
    quiet = args.command == "shell" and bool(getattr(args, "exec", None))
    if not quiet:
        print(f"数据目录：{settings.DATA_DIR}")
    if args.command != "upgrade" and not quiet:
        # 所有命令运行前统一执行自动升级（幂等，只补缺失键）
        summary = upgrade.run()
        if summary["changed"]:
            print(
                f"自动升级：app.yaml 补 {len(summary['app_config'])} 个键，"
                f"{len(summary['tasks'])} 个任务配置已补齐默认值"
            )
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
