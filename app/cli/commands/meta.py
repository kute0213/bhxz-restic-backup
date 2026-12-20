"""会话类命令：帮助、命令清单、版本、清屏、历史、别名与退出。"""

from __future__ import annotations

from app import settings
from app.cli.registry import Args, CliError, Command
from app.cli.shell import HISTORY_FILE


def cmd_help(ctx, argv: list[str]) -> None:
    args = Args(argv)
    if args.positionals:
        target = " ".join(args.positionals)
        command = ctx.registry.get(target) or ctx.registry.get(args.positionals[0])
        if command is None:
            raise CliError(f"没有命令：{target}", "输入 help 查看全部命令")
        ctx.out.line(f"{command.name} — {command.summary}")
        for line in command.help_lines():
            ctx.out.line(f"  {line}")
        return
    grouped = ctx.registry.groups()
    payload = {
        group: [{"name": item.name, "summary": item.summary, "aliases": list(item.aliases)} for item in items]
        for group, items in grouped.items()
    }
    if ctx.out.json_mode:
        ctx.out.emit(payload)
        return
    for group, items in grouped.items():
        ctx.out.section(group)
        width = max(len(item.name) for item in items)
        for item in items:
            alias = f"（别名：{', '.join(item.aliases)}）" if item.aliases else ""
            ctx.out.line(f"  {item.name.ljust(width)}  {item.summary}{alias}")
    ctx.out.line()
    ctx.out.note("用 help <命令> 查看用法与示例；--json 输出机器可读结果；--yes 跳过确认。")


def cmd_commands(ctx, _argv: list[str]) -> None:
    names = sorted(ctx.registry.commands)
    if ctx.out.json_mode:
        ctx.out.emit(names)
        return
    for name in names:
        ctx.out.line(name)


def cmd_version(ctx, _argv: list[str]) -> None:
    payload = {"version": settings.VERSION, "data_dir": str(settings.DATA_DIR)}
    if ctx.out.json_mode:
        ctx.out.emit(payload)
        return
    ctx.out.line(f"版本 {settings.VERSION}")
    ctx.out.line(f"数据目录 {settings.DATA_DIR}")


def cmd_clear(ctx, _argv: list[str]) -> None:
    if not ctx.out.json_mode:
        print("\033[2J\033[H", end="")


def cmd_history(ctx, argv: list[str]) -> None:
    args = Args(argv, allowed=("number",), aliases={"-n": "number"})
    limit = args.int("number", 30) or 30
    try:
        lines = HISTORY_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    items = lines[-limit:]
    if ctx.out.json_mode:
        ctx.out.emit(items)
        return
    for line in items:
        ctx.out.line(line)


def cmd_alias(ctx, argv: list[str]) -> None:
    args = Args(argv)
    if not args.positionals:
        items = {"内置别名": "见 help", **ctx.aliases}
        ctx.out.kv(items)
        return
    name = args.positionals[0]
    expansion = " ".join(args.positionals[1:]).strip()
    if not expansion:
        if name in ctx.aliases or name in ("ls", "ll", "show", "bk", "st", "log", "snap", "q", "quit"):
            ctx.out.line(f"{name} = {ctx.aliases.get(name, '(内置)')}")
            return
        raise CliError(f"没有别名：{name}")
    ctx.aliases[name] = expansion
    ctx.out.ok(f"已设置别名：{name} = {expansion}（仅当前会话）")


def cmd_unalias(ctx, argv: list[str]) -> None:
    args = Args(argv)
    name = args.positional(0, "别名")
    if name in ctx.aliases:
        ctx.aliases.pop(name)
        ctx.out.ok(f"已移除别名：{name}")
    else:
        ctx.out.warn(f"当前会话没有别名：{name}")


def cmd_exit(ctx, _argv: list[str]) -> None:
    ctx.exited = True
    raise SystemExit(0)


def register(registry) -> None:
    registry.add(
        Command(
            name="help",
            summary="查看全部命令或某个命令的用法",
            usage="help [命令]",
            handler=cmd_help,
            aliases=("?",),
            group="会话",
            examples=("help", "help tasks", "help backup"),
        )
    )
    registry.add(
        Command(
            name="commands",
            summary="只列出所有命令名（适合脚本补全）",
            usage="commands",
            handler=cmd_commands,
            group="会话",
        )
    )
    registry.add(
        Command(
            name="version",
            summary="显示程序版本与数据目录",
            usage="version",
            handler=cmd_version,
            group="会话",
        )
    )
    registry.add(
        Command(name="clear", summary="清屏", usage="clear", handler=cmd_clear, group="会话")
    )
    registry.add(
        Command(
            name="history",
            summary="查看本机会话历史",
            usage="history [-n 30]",
            handler=cmd_history,
            group="会话",
            examples=("history -n 50",),
        )
    )
    registry.add(
        Command(
            name="alias",
            summary="查看或设置会话内别名（如 alias p tasks list）",
            usage="alias [名称 展开内容]",
            handler=cmd_alias,
            group="会话",
            examples=("alias p tasks list", "p"),
        )
    )
    registry.add(
        Command(name="unalias", summary="移除会话别名", usage="unalias <名称>", handler=cmd_unalias, group="会话")
    )
    registry.add(
        Command(
            name="exit",
            summary="退出控制台",
            usage="exit",
            handler=cmd_exit,
            aliases=("quit",),
            group="会话",
        )
    )
