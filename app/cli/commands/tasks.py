"""任务类命令：随时查看、增删改任务、管理执行计划与保留策略。"""

from __future__ import annotations

import json

from app.cli.helpers import confirm, payload_of, require_task
from app.cli.registry import Args, CliError, Command
from app.storage import config_store

ID_ALIAS = {"-n": "name", "-t": "tag", "-s": "source"}


def _task_brief(task: dict) -> dict:
    return {
        "id": task["id"],
        "name": task["name"],
        "enabled": task["enabled"],
        "repository": task["repository_effective"],
        "mode": (task.get("backup") or {}).get("mode", "incremental"),
        "plans": len(task.get("schedules") or []),
        "rules": len((task.get("retention") or {}).get("rules") or []),
    }


def cmd_list(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=("all",), allowed=("page", "size", "enabled", "disabled"))
    tasks = ctx.services.task_service.list_tasks()
    if args.flag("enabled"):
        tasks = [item for item in tasks if item["enabled"]]
    if args.flag("disabled"):
        tasks = [item for item in tasks if not item["enabled"]]
    page = max(1, args.int("page", 1) or 1)
    size = max(1, args.int("size", 50) or 50)
    total = len(tasks)
    rows = tasks[(page - 1) * size : page * size]
    ctx.out.data({"total": total, "page": page, "rows": [_task_brief(item) for item in rows]})
    ctx.out.table(
        ["任务 ID", "名称", "状态", "模式", "计划", "策略", "仓库"],
        [
            [
                item["id"],
                item["name"],
                "启用" if item["enabled"] else "禁用",
                (item.get("backup") or {}).get("mode", "incremental"),
                len(item.get("schedules") or []),
                len((item.get("retention") or {}).get("rules") or []),
                item["repository_effective"],
            ]
            for item in rows
        ],
    )
    ctx.out.note(f"共 {total} 个任务，第 {page} 页，每页 {size}")


def cmd_show(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    from app.core import repository

    repo_exists = repository.repo_exists(ctx.services.restic_context(task))
    host_effective = task.get("host") or ctx.services.app_config["app"].get("hostname") or "backup-host"
    queue_timeout = ctx.services.backup_service.queue_timeout_seconds(task) // 60
    if ctx.out.json_mode:
        payload = dict(task)
        payload["repo_exists"] = repo_exists
        payload["host_effective"] = host_effective
        payload["queue_timeout_effective"] = queue_timeout
        ctx.out.emit(payload)
        return
    ctx.out.kv(
        {
            "任务 ID": task["id"],
            "名称": task["name"],
            "状态": "启用" if task["enabled"] else "禁用",
            "说明": task.get("description") or "-",
            "仓库": task["repository_effective"],
            "仓库模式": task["repository_mode"],
            "仓库已初始化": "是" if repo_exists else "否",
            "密码文件": task["password_file_effective"],
            "备份模式": (task.get("backup") or {}).get("mode", "incremental"),
            "压缩": (task.get("backup") or {}).get("compression"),
            "主机": host_effective,
            "排队超时": f"{queue_timeout} 分钟" + ("" if task.get("queue_timeout_minutes") else "（跟随全局）"),
            "标签": ", ".join(task.get("tags") or []) or "-",
            "源目录": "\n            ".join(task.get("source_paths") or []),
        },
        title=f"任务 {task['id']}",
    )
    ctx.out.section("执行计划")
    ctx.out.table(
        ["计划 ID", "名称", "动作", "cron", "状态", "参数"],
        [
            [
                plan["id"],
                plan.get("name"),
                plan["action"],
                plan["cron"],
                "启用" if plan.get("enabled", True) else "停用",
                _plan_params(plan),
            ]
            for plan in task.get("schedules") or []
        ],
    )
    ctx.out.section("保留策略")
    ctx.out.table(
        ["策略 ID", "名称", "保留规则", "定时", "备份后", "状态"],
        [
            [
                rule["id"],
                rule.get("name"),
                _rule_summary(rule),
                "; ".join(item["cron"] for item in rule.get("schedules") or []) or "-",
                "是" if rule.get("run_after_backup") else "否",
                "启用" if rule.get("enabled", True) else "停用",
            ]
            for rule in (task.get("retention") or {}).get("rules") or []
        ],
    )


def _plan_params(plan: dict) -> str:
    parts = []
    if plan.get("read_data_subset"):
        parts.append(f"抽样 {plan['read_data_subset']}")
    if plan.get("action") == "forget" and plan.get("prune"):
        parts.append("prune")
    if plan.get("verify_paths"):
        parts.append(f"演练 {len(plan['verify_paths'])} 个文件")
    return " / ".join(parts) or "-"


def _rule_summary(rule: dict) -> str:
    labels = (
        ("keep_last", "最近"),
        ("keep_hourly", "每小时"),
        ("keep_daily", "每日"),
        ("keep_weekly", "每周"),
        ("keep_monthly", "每月"),
        ("keep_yearly", "每年"),
    )
    parts = [f"{label} {rule[key]}" for key, label in labels if rule.get(key)]
    if rule.get("keep_within"):
        parts.append(f"窗口 {rule['keep_within']}")
    if rule.get("keep_tag_full"):
        parts.append("保底 full")
    if rule.get("auto_prune"):
        parts.append("自动 prune")
    return " / ".join(parts) or "-"


def _read_mode(value):
    """读取模式参数：vss / normal；global（默认）表示跟随全局设置。"""
    if value in (None, ""):
        return None
    mode = str(value).strip().lower()
    if mode in ("global", "inherit"):
        return None
    if mode not in ("vss", "normal"):
        raise CliError("读取模式只能是 vss / normal / global")
    return mode


def cmd_create(ctx, argv: list[str]) -> None:
    args = Args(
        argv,
        flags=("no-plan", "disabled"),
        allowed=(
            "name",
            "source",
            "description",
            "mode",
            "read-mode",
            "cron",
            "tag",
            "exclude",
            "repo",
            "password-file",
            "host",
            "plan-name",
            "timezone",
            "compression",
        ),
        aliases=ID_ALIAS,
    )
    name = args.require("name", "任务名称")
    sources = args.all("source") + [item for item in args.positionals]
    if not sources:
        raise CliError("至少需要一个源目录", "用 --source D:/data 指定，或把路径放在末尾")
    payload: dict = {
        "name": name,
        "enabled": not args.flag("disabled"),
        "description": args.get("description") or "",
        "source_paths": sources,
        "exclude_patterns": args.all("exclude"),
        "tags": args.all("tag"),
        "repository": args.get("repo") or None,
        "password_file": args.get("password-file") or None,
        "host": args.get("host") or None,
        "backup": {
            "mode": args.get("mode") or "incremental",
            "read_mode": _read_mode(args.get("read-mode")),
            "compression": args.get("compression") or "auto",
        },
        "schedules": [],
        "retention": {"rules": []},
    }
    if not args.flag("no-plan"):
        payload["schedules"].append(
            {
                "name": args.get("plan-name") or "每日备份",
                "action": "backup",
                "cron": args.get("cron") or "0 3 * * *",
                "timezone": args.get("timezone") or None,
            }
        )
    saved = ctx.services.task_service.save(payload)
    ctx.out.ok(f"任务已创建：{saved['id']}（仓库 {saved['repository_effective']}）")


def cmd_update(ctx, argv: list[str]) -> None:
    args = Args(
        argv,
        flags=("enabled", "disabled"),
        allowed=(
            "name",
            "description",
            "mode",
            "read-mode",
            "host",
            "repo",
            "password-file",
            "source",
            "exclude",
            "tag",
            "compression",
        ),
        aliases=ID_ALIAS,
    )
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    payload = payload_of(task)

    if args.get("name") is not None:
        payload["name"] = args.get("name")
    if args.get("description") is not None:
        payload["description"] = args.get("description")
    if args.get("host") is not None:
        payload["host"] = args.get("host") or None
    if args.get("repo") is not None:
        payload["repository"] = args.get("repo") or None
    if args.get("password-file") is not None:
        payload["password_file"] = args.get("password-file") or None
    if args.all("source"):
        payload["source_paths"] = args.all("source")
    if args.all("exclude"):
        payload["exclude_patterns"] = args.all("exclude")
    if args.all("tag"):
        payload["tags"] = args.all("tag")
    if args.get("mode") is not None:
        payload.setdefault("backup", {})["mode"] = args.get("mode")
    if args.get("read-mode") is not None:
        payload.setdefault("backup", {})["read_mode"] = _read_mode(args.get("read-mode"))
    if args.get("compression") is not None:
        payload.setdefault("backup", {})["compression"] = args.get("compression")
    if args.flag("enabled"):
        payload["enabled"] = True
    if args.flag("disabled"):
        payload["enabled"] = False

    saved = ctx.services.task_service.save(payload, task_id)
    ctx.out.ok(f"任务已更新：{saved['id']}")


def cmd_delete(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    require_task(ctx, task_id)
    if not confirm(ctx, f"确认删除任务配置 {task_id}？（不会删除仓库数据）"):
        ctx.out.warn("已取消")
        return
    ctx.services.task_service.delete(task_id)
    ctx.out.ok(f"任务已删除：{task_id}（仓库文件保留在原位置）")


def _set_enabled(ctx, argv: list[str], enabled: bool) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    ctx.services.task_service.set_enabled(task_id, enabled)
    ctx.out.ok(f"任务 {task_id} 已{'启用' if enabled else '禁用'}")


def cmd_enable(ctx, argv: list[str]) -> None:
    _set_enabled(ctx, argv, True)


def cmd_disable(ctx, argv: list[str]) -> None:
    _set_enabled(ctx, argv, False)


def cmd_validate(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    normalized = ctx.services.task_service.validate(payload_of(task), task_id)
    if ctx.out.json_mode:
        ctx.out.emit(
            {
                "ok": True,
                "repository_effective": normalized["repository_effective"],
                "password_file_effective": normalized["password_file_effective"],
            }
        )
        return
    ctx.out.ok("校验通过")
    ctx.out.kv(
        {
            "仓库": normalized["repository_effective"],
            "密码文件": normalized["password_file_effective"],
            "计划数": len(normalized["schedules"]),
            "策略数": len(normalized["retention"]["rules"]),
        }
    )


def cmd_reload(ctx, _argv: list[str]) -> None:
    result = ctx.services.task_service.reload(force=True)
    if not result.get("ok"):
        ctx.out.error("重载失败", "；".join(result.get("errors") or [])[:400])
        return
    ctx.services.scheduler_service.sync()
    ctx.out.ok(
        f"配置已重载：新增 {len(result['added'])}，更新 {len(result['updated'])}，移除 {len(result['removed'])}"
    )


def cmd_export(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("output",), aliases={"-o": "output"})
    task_id = args.positional(0, "任务 ID")
    task = require_task(ctx, task_id)
    from pathlib import Path

    target_path = Path(args.get("output") or str(config_store.task_path(task_id))).expanduser()
    payload = payload_of(task)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.suffix.lower() == ".json":
        with open(target_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
    else:
        config_store.atomic_write_yaml(target_path, payload)
    ctx.out.ok(f"已导出到 {target_path}")


# ---------------------------------------------------------------- 计划


def _plans(ctx, task_id: str) -> list[dict]:
    return list(require_task(ctx, task_id).get("schedules") or [])


def _save_plans(ctx, task_id: str, plans: list[dict]) -> None:
    payload = payload_of(require_task(ctx, task_id))
    payload["schedules"] = plans
    ctx.services.task_service.save(payload, task_id)


def cmd_plans(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    plans = _plans(ctx, task_id)
    ctx.out.data(plans)
    ctx.out.table(
        ["计划 ID", "名称", "动作", "cron", "状态", "参数"],
        [
            [
                plan["id"],
                plan.get("name"),
                plan["action"],
                plan["cron"],
                "启用" if plan.get("enabled", True) else "停用",
                _plan_params(plan),
            ]
            for plan in plans
        ],
    )


def _plan_flags(args: Args, plan: dict) -> dict:
    if args.get("name") is not None:
        plan["name"] = args.get("name")
    if args.get("cron") is not None:
        plan["cron"] = args.get("cron")
    if args.get("action") is not None:
        plan["action"] = args.get("action")
    if args.get("timezone") is not None:
        plan["timezone"] = args.get("timezone")
    if args.get("subset") is not None:
        plan["read_data_subset"] = args.get("subset") or None
    if args.flag("prune"):
        plan["prune"] = True
    if args.flag("no-prune"):
        plan["prune"] = False
    if args.all("path"):
        plan["verify_paths"] = args.all("path")
    if args.flag("enabled"):
        plan["enabled"] = True
    if args.flag("disabled"):
        plan["enabled"] = False
    return plan


PLAN_FLAGS = ("prune", "no-prune", "enabled", "disabled")
PLAN_ALLOWED = ("name", "cron", "action", "timezone", "subset", "path")


def cmd_plan_add(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=PLAN_FLAGS, allowed=PLAN_ALLOWED, aliases={"-n": "name"})
    task_id = args.positional(0, "任务 ID")
    plans = _plans(ctx, task_id)
    plan = _plan_flags(args, {"action": "backup", "cron": "0 3 * * *"})
    if not plan.get("cron"):
        raise CliError("计划必须指定 --cron")
    plans.append(plan)
    _save_plans(ctx, task_id, plans)
    ctx.out.ok(f"计划已添加：{plan.get('cron')} → 任务 {task_id}")


def cmd_plan_update(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=PLAN_FLAGS, allowed=("plan", *PLAN_ALLOWED), aliases={"-n": "name"})
    task_id = args.positional(0, "任务 ID")
    plan_id = args.require("plan", "计划 ID")
    plans = _plans(ctx, task_id)
    target = next((item for item in plans if item["id"] == plan_id), None)
    if target is None:
        raise CliError(f"计划不存在：{plan_id}", "执行 tasks plans <任务ID> 查看计划 ID")
    _plan_flags(args, target)
    _save_plans(ctx, task_id, plans)
    ctx.out.ok(f"计划已更新：{plan_id}")


def cmd_plan_delete(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("plan",), aliases={"-p": "plan"})
    task_id = args.positional(0, "任务 ID")
    plan_id = args.require("plan", "计划 ID")
    plans = [item for item in _plans(ctx, task_id) if item["id"] != plan_id]
    _save_plans(ctx, task_id, plans)
    ctx.out.ok(f"计划已删除：{plan_id}")


def _plan_toggle(ctx, argv: list[str], enabled: bool) -> None:
    args = Args(argv, allowed=("plan",), aliases={"-p": "plan"})
    task_id = args.positional(0, "任务 ID")
    plan_id = args.require("plan", "计划 ID")
    plans = _plans(ctx, task_id)
    target = next((item for item in plans if item["id"] == plan_id), None)
    if target is None:
        raise CliError(f"计划不存在：{plan_id}")
    target["enabled"] = enabled
    _save_plans(ctx, task_id, plans)
    ctx.out.ok(f"计划 {plan_id} 已{'启用' if enabled else '停用'}")


def cmd_plan_enable(ctx, argv: list[str]) -> None:
    _plan_toggle(ctx, argv, True)


def cmd_plan_disable(ctx, argv: list[str]) -> None:
    _plan_toggle(ctx, argv, False)


# ---------------------------------------------------------------- 保留策略


def _rules(ctx, task_id: str) -> list[dict]:
    return list((require_task(ctx, task_id).get("retention") or {}).get("rules") or [])


def _save_rules(ctx, task_id: str, rules: list[dict]) -> None:
    payload = payload_of(require_task(ctx, task_id))
    payload["retention"] = {"rules": rules}
    ctx.services.task_service.save(payload, task_id)


def cmd_rules(ctx, argv: list[str]) -> None:
    args = Args(argv)
    task_id = args.positional(0, "任务 ID")
    rules = _rules(ctx, task_id)
    ctx.out.data(rules)
    ctx.out.table(
        ["策略 ID", "名称", "保留规则", "定时", "备份后", "状态"],
        [
            [
                rule["id"],
                rule.get("name"),
                _rule_summary(rule),
                "; ".join(item["cron"] for item in rule.get("schedules") or []) or "-",
                "是" if rule.get("run_after_backup") else "否",
                "启用" if rule.get("enabled", True) else "停用",
            ]
            for rule in rules
        ],
    )


RULE_FLAGS = (
    "tag-full",
    "no-tag-full",
    "prune",
    "no-prune",
    "after-backup",
    "no-after-backup",
    "enabled",
    "disabled",
)
RULE_ALLOWED = (
    "name",
    "last",
    "hourly",
    "daily",
    "weekly",
    "monthly",
    "yearly",
    "within",
    "cron",
    "timezone",
)


def _rule_flags(args: Args, rule: dict) -> dict:
    if args.get("name") is not None:
        rule["name"] = args.get("name")
    for key in ("last", "hourly", "daily", "weekly", "monthly", "yearly"):
        if args.get(key) is not None:
            rule[f"keep_{key}"] = args.int(key, 0)
    if args.get("within") is not None:
        rule["keep_within"] = args.get("within") or None
    if args.flag("tag-full"):
        rule["keep_tag_full"] = True
    if args.flag("no-tag-full"):
        rule["keep_tag_full"] = False
    if args.flag("prune"):
        rule["auto_prune"] = True
    if args.flag("no-prune"):
        rule["auto_prune"] = False
    if args.flag("after-backup"):
        rule["run_after_backup"] = True
    if args.flag("no-after-backup"):
        rule["run_after_backup"] = False
    if args.flag("enabled"):
        rule["enabled"] = True
    if args.flag("disabled"):
        rule["enabled"] = False
    if args.all("cron"):
        rule["schedules"] = [
            {"cron": cron, "timezone": args.get("timezone") or None} for cron in args.all("cron")
        ]
    return rule


def cmd_rule_add(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=RULE_FLAGS, allowed=RULE_ALLOWED, aliases={"-n": "name"})
    task_id = args.positional(0, "任务 ID")
    rules = _rules(ctx, task_id)
    rule = _rule_flags(args, {"keep_daily": 7})
    rules.append(rule)
    _save_rules(ctx, task_id, rules)
    ctx.out.ok(f"保留策略已添加：{rule.get('name') or _rule_summary(rule)}")


def cmd_rule_update(ctx, argv: list[str]) -> None:
    args = Args(argv, flags=RULE_FLAGS, allowed=("rule", *RULE_ALLOWED), aliases={"-n": "name", "-r": "rule"})
    task_id = args.positional(0, "任务 ID")
    rule_id = args.require("rule", "策略 ID")
    rules = _rules(ctx, task_id)
    target = next((item for item in rules if item["id"] == rule_id), None)
    if target is None:
        raise CliError(f"策略不存在：{rule_id}", "执行 tasks rules <任务ID> 查看策略 ID")
    _rule_flags(args, target)
    _save_rules(ctx, task_id, rules)
    ctx.out.ok(f"保留策略已更新：{rule_id}")


def cmd_rule_delete(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("rule",), aliases={"-r": "rule"})
    task_id = args.positional(0, "任务 ID")
    rule_id = args.require("rule", "策略 ID")
    rules = [item for item in _rules(ctx, task_id) if item["id"] != rule_id]
    _save_rules(ctx, task_id, rules)
    ctx.out.ok(f"保留策略已删除：{rule_id}")


def _rule_toggle(ctx, argv: list[str], enabled: bool) -> None:
    args = Args(argv, allowed=("rule",), aliases={"-r": "rule"})
    task_id = args.positional(0, "任务 ID")
    rule_id = args.require("rule", "策略 ID")
    rules = _rules(ctx, task_id)
    target = next((item for item in rules if item["id"] == rule_id), None)
    if target is None:
        raise CliError(f"策略不存在：{rule_id}")
    target["enabled"] = enabled
    _save_rules(ctx, task_id, rules)
    ctx.out.ok(f"策略 {rule_id} 已{'启用' if enabled else '停用'}")


def cmd_rule_enable(ctx, argv: list[str]) -> None:
    _rule_toggle(ctx, argv, True)


def cmd_rule_disable(ctx, argv: list[str]) -> None:
    _rule_toggle(ctx, argv, False)


def register(registry) -> None:
    def add(name, summary, usage, handler, **kwargs):
        registry.add(Command(name=name, summary=summary, usage=usage, handler=handler, group="任务", **kwargs))

    add("tasks list", "列出任务（分页/按状态过滤）", "tasks list [--page 1] [--size 50] [--enabled|--disabled]", cmd_list, aliases=("tasks ls",))
    add("tasks show", "查看任务完整配置", "tasks show <任务ID>", cmd_show, examples=("tasks show 393039196553322496",))
    add(
        "tasks create",
        "新建任务（默认附带一条每日备份计划）",
        "tasks create --name 名称 --source 路径 [--source 路径2] [--mode incremental|full] [--read-mode vss|normal] [--cron 0 3 * * *] [--no-plan]",
        cmd_create,
    )
    add(
        "tasks update",
        "修改任务字段（未给出的字段保持不变）",
        "tasks update <任务ID> [--name] [--mode] [--read-mode vss|normal|global] [--host] [--repo] [--tag] [--exclude] [--source] [--enabled|--disabled]",
        cmd_update,
    )
    add("tasks delete", "删除任务配置（不删仓库）", "tasks delete <任务ID> [--yes]", cmd_delete)
    add("tasks enable", "启用任务调度", "tasks enable <任务ID>", cmd_enable)
    add("tasks disable", "停用任务调度", "tasks disable <任务ID>", cmd_disable)
    add("tasks validate", "校验任务配置并显示解析后的路径", "tasks validate <任务ID>", cmd_validate)
    add("tasks reload", "强制热重载任务配置并同步调度", "tasks reload", cmd_reload)
    add("tasks export", "导出任务配置为 YAML/JSON", "tasks export <任务ID> [--output 路径]", cmd_export)
    add("tasks plans", "列出任务的执行计划", "tasks plans <任务ID>", cmd_plans)
    add(
        "tasks plan add",
        "给任务添加一条执行计划",
        "tasks plan add <任务ID> --cron 0 3 * * * [--action backup|check|restore_test|forget] [--name] [--subset 5%] [--prune|--no-prune] [--path 文件] [--disabled]",
        cmd_plan_add,
    )
    add(
        "tasks plan update",
        "修改执行计划",
        "tasks plan update <任务ID> --plan <计划ID> [--cron] [--action] [--name] [--subset] [--prune|--no-prune] [--disabled]",
        cmd_plan_update,
    )
    add("tasks plan delete", "删除执行计划", "tasks plan delete <任务ID> --plan <计划ID>", cmd_plan_delete)
    add("tasks plan enable", "启用执行计划", "tasks plan enable <任务ID> --plan <计划ID>", cmd_plan_enable)
    add("tasks plan disable", "停用执行计划", "tasks plan disable <任务ID> --plan <计划ID>", cmd_plan_disable)
    add("tasks rules", "列出保留策略", "tasks rules <任务ID>", cmd_rules)
    add(
        "tasks rule add",
        "添加保留策略（可绑定多个定时）",
        "tasks rule add <任务ID> --daily 7 --weekly 4 [--cron 0 5 * * *] [--cron 0 17 * * *] [--after-backup]",
        cmd_rule_add,
    )
    add(
        "tasks rule update",
        "修改保留策略",
        "tasks rule update <任务ID> --rule <策略ID> [--daily 7] [--within 30d] [--cron ...] [--no-prune]",
        cmd_rule_update,
    )
    add("tasks rule delete", "删除保留策略", "tasks rule delete <任务ID> --rule <策略ID>", cmd_rule_delete)
    add("tasks rule enable", "启用保留策略", "tasks rule enable <任务ID> --rule <策略ID>", cmd_rule_enable)
    add("tasks rule disable", "停用保留策略", "tasks rule disable <任务ID> --rule <策略ID>", cmd_rule_disable)
