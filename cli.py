#!/usr/bin/env python3
"""命令行入口：serve / run-task / check / restore / forget / reload / reset-password。"""

from __future__ import annotations

import argparse
import os
import sys
import time

from app import bootstrap, settings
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
    try:
        if args.debug:
            app.run(host=args.host, port=args.port, debug=True, use_reloader=False)
        else:
            from waitress import serve

            serve(app, host=args.host, port=args.port, threads=8)
    finally:
        services.shutdown()
    return 0


def cmd_run_task(args: argparse.Namespace) -> int:
    services = build_offline_services()
    try:
        run_id = services.backup_service.start(args.task_id, trigger="cli", full=args.full)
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
            args.task_id, args.snapshot, target_dir=args.target or None, cleanup_after=args.cleanup
        )
        run = wait_run(services, result["run_id"])
        print(f"恢复结果: {run.get('status')} → {result['target_dir']}")
        return 0 if run.get("status") == "success" else 1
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
    serve.add_argument("--host", default=os.environ.get("RB_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("RB_PORT", "8000")))
    serve.add_argument("--debug", action="store_true")
    serve.set_defaults(func=cmd_serve)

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
    restore.set_defaults(func=cmd_restore)

    reload_cmd = sub.add_parser("reload", help="强制热重载任务配置")
    reload_cmd.set_defaults(func=cmd_reload)

    reset = sub.add_parser("reset-password", help="重置管理员密码")
    reset.add_argument("--password", default=None)
    reset.set_defaults(func=cmd_reset_password)

    args = parser.parse_args(argv)
    print(f"数据目录：{settings.DATA_DIR}")
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
