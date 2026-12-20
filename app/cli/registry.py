"""交互式 CLI 的底层设施：命令对象、注册表与轻量参数解析。

设计目标：
  - 每个命令只声明「名字 / 摘要 / 用法 / 参数白名单 / 处理函数」，互不依赖；
  - 参数解析保持无 argparse 的轻量实现，支持 `--key value`、`--key=value`、布尔开关与 -n/-y 短别名；
  - 解析错误统一抛 CliError，由交互层打印，绝不中断整个会话。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Iterable

CRON_PART = re.compile(r"^[0-9*/,\-?LW#]+$")


class CliError(Exception):
    """命令层可预期的错误：提示用户，而不是抛栈。"""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


@dataclass(frozen=True)
class Command:
    name: str
    summary: str
    usage: str
    handler: Callable
    aliases: tuple[str, ...] = ()
    group: str = "常规"
    examples: tuple[str, ...] = ()
    detail: str = ""

    def help_lines(self) -> list[str]:
        lines = [f"用法：{self.usage}", f"说明：{self.summary}"]
        if self.aliases:
            lines.append(f"别名：{', '.join(self.aliases)}")
        if self.examples:
            lines.append("示例：")
            lines.extend(f"  {item}" for item in self.examples)
        if self.detail:
            lines.append(self.detail)
        return lines


class Registry:
    def __init__(self) -> None:
        self.commands: dict[str, Command] = {}
        self.order: list[str] = []

    def add(self, command: Command) -> None:
        for name in (command.name, *command.aliases):
            if name in self.commands:
                raise ValueError(f"命令重复注册：{name}")
            self.commands[name] = command
        self.order.append(command.name)

    def get(self, name: str) -> Command | None:
        return self.commands.get((name or "").strip().lower())

    def primary(self) -> list[Command]:
        return [self.commands[name] for name in self.order]

    def groups(self) -> dict[str, list[Command]]:
        grouped: dict[str, list[Command]] = {}
        for command in self.primary():
            grouped.setdefault(command.group, []).append(command)
        return grouped


class Args:
    """轻量参数解析器。

    flags   : 布尔开关名（不带值）
    allowed : 允许出现的键；出现其他键直接报错并提示 `help <命令>`
    aliases : 短参数映射，如 {"-n": "number"}
    """

    def __init__(
        self,
        argv: Iterable[str],
        *,
        flags: Iterable[str] = (),
        allowed: Iterable[str] = (),
        aliases: dict[str, str] | None = None,
    ) -> None:
        self.positionals: list[str] = []
        self.values: dict[str, list[str]] = {}
        self.switches: set[str] = set()
        bool_flags = set(flags)
        allowed_keys = set(allowed) | bool_flags
        alias_map = dict(aliases or {})

        tokens = list(argv)
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if token.startswith("--") and len(token) > 2:
                raw = token[2:]
                if "=" in raw:
                    key, value = raw.split("=", 1)
                    self._check(key, allowed_keys)
                    self.values.setdefault(key, []).append(value)
                else:
                    self._check(raw, allowed_keys)
                    if raw in bool_flags:
                        self.switches.add(raw)
                    elif index + 1 < len(tokens) and not tokens[index + 1].startswith("--"):
                        value = tokens[index + 1]
                        index += 1
                        if raw == "cron":
                            # 允许不写引号：--cron 0 3 * * * 自动合并成 5 段
                            parts = [value]
                            while (
                                len(parts) < 5
                                and index + 1 < len(tokens)
                                and not tokens[index + 1].startswith("--")
                                and CRON_PART.match(tokens[index + 1])
                            ):
                                index += 1
                                parts.append(tokens[index])
                            value = " ".join(parts)
                        self.values.setdefault(raw, []).append(value)
                    else:
                        self.switches.add(raw)
            elif token in alias_map:
                key = alias_map[token]
                if key in bool_flags:
                    self.switches.add(key)
                elif index + 1 < len(tokens) and not tokens[index + 1].startswith("--"):
                    self.values.setdefault(key, []).append(tokens[index + 1])
                    index += 1
                else:
                    self.switches.add(key)
            else:
                self.positionals.append(token)
            index += 1

    @staticmethod
    def _check(key: str, allowed: set[str]) -> None:
        if allowed and key not in allowed:
            raise CliError(f"未知参数 --{key}", f"可用参数：{', '.join(sorted(allowed))}")

    # ------------------------------------------------------------ 取值

    def get(self, name: str, default: str | None = None) -> str | None:
        items = self.values.get(name)
        return items[-1] if items else default

    def all(self, name: str) -> list[str]:
        return list(self.values.get(name) or [])

    def flag(self, name: str) -> bool:
        return name in self.switches

    def int(self, name: str, default: int | None = None) -> int | None:
        raw = self.get(name)
        if raw is None or raw == "":
            return default
        try:
            return int(raw)
        except ValueError:
            raise CliError(f"--{name} 必须是整数") from None

    def require(self, name: str, label: str | None = None) -> str:
        value = self.get(name)
        if value is None or value == "":
            raise CliError(f"缺少必填参数 --{name}", f"该参数用于{label or name}")
        return value

    def positional(self, index: int, label: str) -> str:
        if index >= len(self.positionals):
            raise CliError(f"缺少参数：{label}")
        return self.positionals[index]

    @property
    def rest(self) -> list[str]:
        return list(self.positionals)


@dataclass
class Context:
    """一次命令执行所需的全部上下文。"""

    services: object
    registry: Registry
    out: object
    yes: bool = False
    dry_run: bool = False
    aliases: dict[str, str] = field(default_factory=dict)
    exited: bool = False

    def execute(self, line: str) -> None:
        from app.cli.shell import execute_line

        execute_line(self, line)
