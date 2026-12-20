"""日志命令：尾部查看、条件查询、统计、导出、清理与实时跟随。

交互模式下异步日志的控制台落点已关闭，因此这里的输出是终端里唯一的日志来源。
"""

from __future__ import annotations

import time

from app import settings
from app.cli.output import fmt_time
from app.cli.registry import Args, CliError, Command


def _filters(args: Args) -> dict:
    data = {
        "level": args.get("level"),
        "task_id": args.get("task"),
        "run_id": args.get("run"),
        "q": args.get("q"),
        "from": args.get("from"),
        "to": args.get("to"),
    }
    return {key: value for key, value in data.items() if value}


def _print_rows(ctx, rows: list[dict]) -> None:
    ctx.out.table(
        ["时间", "级别", "模块", "任务", "运行", "事件", "内容"],
        [
            [
                fmt_time(row.get("ts")),
                row.get("level"),
                row.get("module"),
                row.get("task_id") or "-",
                row.get("run_id") or "-",
                row.get("event"),
                row.get("message"),
            ]
            for row in rows
        ],
    )


def cmd_tail(ctx, argv: list[str]) -> None:
    args = Args(
        argv,
        allowed=("number", "level", "task", "run", "q", "from", "to"),
        aliases={"-n": "number", "-l": "level", "-t": "task", "-r": "run"},
    )
    limit = args.int("number", 50) or 50
    rows = ctx.services.logs_service.tail(_filters(args), limit=limit)
    ctx.out.data(rows)
    _print_rows(ctx, rows)
    if ctx.out.json_mode:
        return
    service = ctx.services.log_store
    if service.db_error:
        ctx.out.warn(f"日志库异常：{service.db_error}")


def cmd_query(ctx, argv: list[str]) -> None:
    args = Args(
        argv,
        allowed=("level", "task", "run", "q", "from", "to", "page", "size"),
        aliases={"-l": "level", "-t": "task", "-r": "run", "-p": "page"},
    )
    raw = {
        **{key: value for key, value in _filters(args).items()},
        "page": args.get("page") or "1",
        "page_size": args.get("size") or "100",
    }
    result = ctx.services.logs_service.list(raw)
    ctx.out.data(result)
    _print_rows(ctx, result["rows"])
    if ctx.out.json_mode:
        return
    ctx.out.note(
        f"共 {result['total']} 条，第 {result['page']} 页，每页 {result['page_size']}；"
        f"级别统计：{', '.join(f'{key}={value}' for key, value in result['facets'].items())}"
    )


def cmd_stats(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("level", "task", "run", "q", "from", "to"))
    service = ctx.services.logs_service
    filters = service.filters(_filters(args))
    facets = service.facets(filters)
    total = ctx.services.log_store.count(**filters)
    ctx.out.data({"total": total, "facets": facets, "db_error": ctx.services.log_store.db_error})
    ctx.out.kv({"总数": total, **facets})


def cmd_export(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("level", "task", "run", "q", "from", "to"))
    result = ctx.services.logs_service.export(_filters(args))
    ctx.out.data(result)
    ctx.out.ok(f"已导出 {result['rows']} 条日志：{settings.EXPORTS_DIR / result['file']}")


def cmd_purge(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=("yes",))
    days = ctx.services.log_store.retention_days
    if not ctx.yes and not args.flag("yes"):
        raise CliError(f"将清理 {days} 天前的日志", "追加 --yes 确认")
    count = ctx.services.log_store.purge_old()
    ctx.out.ok(f"已清理 {count} 条过期日志（保留 {days} 天）")


def cmd_watch(ctx, argv: list[str]) -> None:
    args = Args(
        argv,
        allowed=("interval", "level", "task", "run", "q", "from", "to"),
        aliases={"-l": "level", "-t": "task", "-r": "run"},
    )
    interval = max(1, args.int("interval", 2) or 2)
    filters = ctx.services.logs_service.filters(_filters(args))
    seen: set[tuple] = set()
    ctx.out.note("开始实时跟随日志，Ctrl+C 退出")
    try:
        while True:
            rows = list(reversed(ctx.services.log_store.query(limit=200, **filters)))
            for row in rows:
                key = (row.get("ts"), row.get("module"), row.get("event"), row.get("message"), row.get("run_id"))
                if key in seen:
                    continue
                seen.add(key)
                if ctx.out.json_mode:
                    ctx.out.emit(row)
                else:
                    ctx.out.line(
                        f"{fmt_time(row.get('ts'))} {str(row.get('level')).ljust(5)} "
                        f"{row.get('module')} {row.get('event')} | {row.get('message')}"
                    )
            if len(seen) > 5000:
                seen = set(list(seen)[-1000:])
            time.sleep(interval)
    except KeyboardInterrupt:
        ctx.out.note("已停止日志跟随")


def register(registry) -> None:
    def add(name, summary, usage, handler, **kwargs):
        registry.add(Command(name=name, summary=summary, usage=usage, handler=handler, group="日志", **kwargs))

    add(
        "logs tail",
        "查看最近日志（默认 50 条）",
        "logs tail [-n 50] [--level ERROR] [--task 任务ID] [--run 运行ID] [--q 关键词]",
        cmd_tail,
        examples=("logs tail -n 20", "logs tail --level ERROR --task 393039196553322496"),
    )
    add(
        "logs query",
        "分页查询日志并给出级别统计",
        "logs query [--page 1] [--size 100] [--level] [--task] [--run] [--q] [--from 2026-12-20T20:00] [--to ...]",
        cmd_query,
    )
    add("logs stats", "按当前过滤条件统计日志", "logs stats [--level] [--task] [--run] [--q]", cmd_stats)
    add("logs export", "把日志导出为 CSV", "logs export [过滤条件同 logs query]", cmd_export)
    add("logs purge", "清理超过保留期的日志", "logs purge --yes", cmd_purge)
    add("logs watch", "实时跟随新日志（Ctrl+C 退出）", "logs watch [--interval 2] [--level] [--task] [--run]", cmd_watch)
