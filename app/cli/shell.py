"""交互式命令控制台：读取终端指令、做别名展开，再交给命令模块执行。

日志隔离：进入控制台前会以 `console=False` 启动日志管理器，异步日志只写入
`data/logs/app.duckdb` 与 `app.log`，不会插到提示符中间；需要看日志请用
`logs tail` / `logs query` 这类命令，输出顺序完全可控。
"""

from __future__ import annotations

import contextlib
import difflib
import os
import re
import shlex
import sys
import time
import traceback

from app import settings
from app.cli.registry import CliError, Context, Registry
from app.cli.output import Output

HISTORY_FILE = settings.CACHE_DIR / "shell_history"
PROMPT = ""  # 不显示提示符：直接输入命令即可（MCSM / Agent 下发时更干净）
_SECRET_PATTERN = re.compile(r"(--password\s+)\S+", re.IGNORECASE)
_ANSI_PATTERN = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _sanitize_command(text: str) -> str:
    """命令审计前脱敏：口令类参数不落日志。"""
    return _SECRET_PATTERN.sub(r"\1******", text)


def _trim_output(text: str, limit: int = 2000) -> str:
    clean = _ANSI_PATTERN.sub("", text or "").strip()
    clean = re.sub(r"\n{3,}", "\n\n", clean)
    return clean[:limit] + ("…" if len(clean) > limit else "")


class _TeeWriter:
    """把 print 输出同时写回终端并留一份副本，用于命令结果审计。"""

    def __init__(self, stream) -> None:
        self._stream = stream
        self._chunks: list[str] = []
        self._size = 0

    def write(self, text: str) -> int:
        self._chunks.append(text)
        self._size += len(text)
        # 长命令（如 logs watch）只保留最近 100KB，避免内存无上限增长
        while self._size > 100_000 and len(self._chunks) > 1:
            self._size -= len(self._chunks.pop(0))
        return self._stream.write(text)

    def flush(self) -> None:
        try:
            self._stream.flush()
        except Exception:  # noqa: BLE001
            pass

    def isatty(self) -> bool:
        return bool(getattr(self._stream, "isatty", lambda: False)())

    def fileno(self):
        return self._stream.fileno()

    @property
    def encoding(self) -> str:
        return getattr(self._stream, "encoding", "utf-8")

    def text(self) -> str:
        return "".join(self._chunks)


def _install_prompt_hook():
    """让控制台日志在输出后重绘当前命令行（仅终端环境；MCSM 管道会原样输出）。"""
    try:
        from app.observability import set_console_hook
    except Exception:  # noqa: BLE001 - 日志模块缺失不影响控制台
        return None

    def hook(text: str) -> None:
        if not sys.stdout.isatty():
            sys.stdout.write(text)
            sys.stdout.flush()
            return
        try:
            import readline

            buffer_text = readline.get_line_buffer()
            sys.stdout.write("\r\033[K")
            sys.stdout.write(text)
            sys.stdout.write(PROMPT + buffer_text)
            if buffer_text:
                sys.stdout.write(f"\033[{len(buffer_text)}D")
            sys.stdout.flush()
        except Exception:  # noqa: BLE001
            sys.stdout.write(text)
            sys.stdout.flush()

    set_console_hook(hook)
    return hook

BUILTIN_ALIASES = {
    "ls": "tasks list",
    "ll": "tasks list --size 50",
    "show": "tasks show",
    "bk": "backup",
    "st": "status",
    "log": "logs tail",
    "snap": "snapshots list",
    "?": "help",
    "q": "exit",
    "quit": "exit",
}


def build_registry() -> Registry:
    from app.cli.commands import register_all

    registry = Registry()
    register_all(registry)
    return registry


def _resolve_alias(tokens: list[str], aliases: dict[str, str]) -> list[str]:
    for _ in range(5):
        if not tokens:
            return tokens
        head = tokens[0].lower()
        expansion = aliases.get(head)
        if not expansion:
            return tokens
        tokens = shlex.split(expansion) + tokens[1:]
    return tokens


def _setup_readline(registry: Registry):
    try:
        import readline
    except ImportError:  # pragma: no cover - Windows 精简环境
        return None
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        readline.read_history_file(str(HISTORY_FILE))
    except OSError:
        pass
    readline.set_history_length(2000)
    names = sorted({name for name in registry.commands})

    def complete(text, state):
        matches = [name for name in names if name.startswith(text)]
        return matches[state] if state < len(matches) else None

    readline.set_completer(complete)
    readline.parse_and_bind("tab: complete")
    return readline


def _audit(ctx: Context, level: str, event: str, message: str, extra: dict | None = None) -> None:
    """写命令审计日志：只进文件与数据库，不重复打印到控制台。"""
    store = getattr(ctx.services, "log_store", None)
    if store is None:
        return
    try:
        store.log(
            level,
            "cli",
            event,
            message[:4000],
            extra={"console": False, "source": "shell", **(extra or {})},
        )
    except Exception:  # noqa: BLE001 - 审计失败不能影响命令本身
        pass


def execute_line(ctx: Context, line: str) -> None:
    """执行一行指令（不含换行），内部处理别名、全局开关与异常。"""
    text = (line or "").strip()
    if not text or text.startswith("#"):
        return
    try:
        tokens = shlex.split(text, posix=os.name != "nt")
    except ValueError as exc:
        raise CliError(f"指令解析失败：{exc}", "检查引号是否成对") from exc
    if not tokens:
        return

    # 全局开关：--json / --yes 可出现在任意位置
    json_mode = False
    yes = False
    cleaned: list[str] = []
    for token in tokens:
        if token == "--json":
            json_mode = True
            continue
        if token in ("--yes", "-y"):
            yes = True
            continue
        cleaned.append(token)
    tokens = cleaned

    aliases = dict(BUILTIN_ALIASES)
    aliases.update(ctx.aliases)
    tokens = _resolve_alias(tokens, aliases)
    if not tokens:
        return

    command = None
    argv: list[str] = []
    for take in (3, 2, 1):
        if len(tokens) >= take:
            candidate = ctx.registry.get(" ".join(tokens[:take]))
            if candidate is not None:
                command = candidate
                argv = tokens[take:]
                break
    if command is None:
        close = difflib.get_close_matches(tokens[0], ctx.registry.commands.keys(), n=3, cutoff=0.5)
        hint = f"你是不是想执行：{', '.join(close)}" if close else "输入 help 查看全部命令"
        _audit(ctx, "WARN", "cli.command.failed", f"未知命令：{_sanitize_command(' '.join(tokens))}｜{hint}")
        raise CliError(f"未知命令：{tokens[0]}", hint)

    previous_json = ctx.out.json_mode
    previous_yes = ctx.yes
    ctx.out.json_mode = json_mode or previous_json
    ctx.yes = yes or previous_yes
    ctx.out.begin()

    # ---- 命令审计：命令本身与返回结果都写入日志（不重复打印到控制台） ----
    command_text = _sanitize_command(" ".join(tokens))

    def audit(level: str, event: str, message: str, extra: dict | None = None) -> None:
        return _audit(ctx, level, event, message, extra)

    audit("INFO", "cli.command", f"执行命令：{command_text}")
    tee = _TeeWriter(sys.stdout)
    started = time.time()
    try:
        with contextlib.redirect_stdout(tee):
            command.handler(ctx, argv)
    except SystemExit:
        audit(
            "INFO",
            "cli.command.done",
            f"命令结束：{command_text}｜退出控制台",
            {"duration_ms": int((time.time() - started) * 1000)},
        )
        raise
    except CliError as exc:
        output = _trim_output(tee.text())
        detail = f"命令失败：{command_text}｜{exc.message}"
        if exc.hint:
            detail += f"｜提示：{exc.hint}"
        if output:
            detail += f"｜输出：{output}"
        audit("WARN", "cli.command.failed", detail, {"duration_ms": int((time.time() - started) * 1000)})
        raise
    except Exception as exc:  # noqa: BLE001
        output = _trim_output(tee.text())
        detail = f"命令异常：{command_text}｜{type(exc).__name__}: {exc}"
        if output:
            detail += f"｜输出：{output}"
        audit("ERROR", "cli.command.failed", detail, {"duration_ms": int((time.time() - started) * 1000)})
        raise
    else:
        output = _trim_output(tee.text())
        message = f"命令完成：{command_text}"
        message += f"｜结果：\n{output}" if output else "｜无输出"
        audit("INFO", "cli.command.done", message, {"duration_ms": int((time.time() - started) * 1000)})
    finally:
        ctx.out.json_mode = previous_json
        ctx.yes = previous_yes


def run_shell(
    services,
    once: str | None = None,
    json_mode: bool = False,
    panel_url: str | None = None,
    console_logs: bool = False,
    keep_alive_on_eof: bool = False,
) -> int:
    """返回值：0=正常/exit，1=异常，2=参数错误，3=输入被关闭但需保持面板运行。"""
    registry = build_registry()
    out = Output(json_mode=json_mode, color=sys.stdout.isatty())
    ctx = Context(services=services, registry=registry, out=out)
    readline = _setup_readline(registry) if once is None else None

    if once:
        try:
            execute_line(ctx, once)
            return 0
        except CliError as exc:
            out.error(exc.message, exc.hint)
            return 2
        except Exception as exc:  # noqa: BLE001
            out.error(f"执行失败：{type(exc).__name__}: {exc}")
            if os.environ.get("RB_CLI_TRACE"):
                traceback.print_exc()
            return 1

    out.line(f"Restic 备份控制台 v{settings.VERSION}")
    if panel_url:
        out.line(f"面板地址：{panel_url}（与 shell 同进程运行，退出 shell 即停止面板）")
    out.line(f"数据目录：{settings.DATA_DIR}")
    if console_logs:
        out.line("输入 help 查看命令，help <命令> 查看用法，exit 退出。日志继续输出到控制台，历史日志用 logs tail 查看。")
    else:
        out.line("输入 help 查看命令，help <命令> 查看用法，exit 退出。异步日志只写文件与数据库，用 logs tail 查看。")
    if console_logs:
        _install_prompt_hook()
    try:
        while True:
            try:
                line = input(PROMPT)
            except EOFError:
                out.line()
                break
            except KeyboardInterrupt:
                out.line()
                continue
            try:
                execute_line(ctx, line)
            except SystemExit:
                break
            except CliError as exc:
                out.error(exc.message, exc.hint)
            except Exception as exc:  # noqa: BLE001 - 控制台不能因为单条命令崩溃
                out.error(f"执行失败：{type(exc).__name__}: {exc}")
                if os.environ.get("RB_CLI_TRACE"):
                    traceback.print_exc()
    finally:
        try:
            from app.observability import set_console_hook

            set_console_hook(None)
        except Exception:  # noqa: BLE001
            pass
    if readline is not None:
        try:
            readline.write_history_file(str(HISTORY_FILE))
        except OSError:
            pass
    if keep_alive_on_eof and not ctx.exited:
        return 3
    return 0


def run_once(services, line: str, json_mode: bool = False) -> int:
    return run_shell(services, once=line, json_mode=json_mode)
