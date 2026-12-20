"""交互式 CLI 输出层：所有文本输出统一经过日志模块，带时间/级别前缀。

  - 文本模式：每行输出写一条日志（模块 cli、事件 cli.output），由控制台落点打印
    `[时间] [级别] [cli] [cli.output] 内容`，同时落 DuckDB 与 app.log，可被面板检索；
  - JSON 模式：原始 JSON 直接打印，保证脚本可解析；同时以 console=False 记一条审计日志；
  - 颜色仅在终端（isatty）启用，且只作用于日志正文。
"""

from __future__ import annotations

import json
import unicodedata
from datetime import datetime

RESET = "\033[0m"
BOLD = "\033[1m"
COLORS = {"ok": "\033[32m", "warn": "\033[33m", "error": "\033[31m", "info": "\033[36m"}


def text_width(value: str) -> int:
    width = 0
    for char in str(value):
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def truncate(value: str, limit: int) -> str:
    text = str(value)
    if limit <= 0 or text_width(text) <= limit:
        return text
    result = ""
    width = 0
    for char in text:
        step = 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        if width + step > limit - 1:
            break
        result += char
        width += step
    return result + "…"


def pad(value: str, width: int, align: str = "left") -> str:
    text = str(value)
    space = max(0, width - text_width(text))
    if align == "right":
        return " " * space + text
    if align == "center":
        left = space // 2
        return " " * left + text + " " * (space - left)
    return text + " " * space


def fmt_bytes(value) -> str:
    try:
        size = float(value or 0)
    except (TypeError, ValueError):
        return "-"
    if size <= 0:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if size < 1024 or unit == "PB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} PB"


def fmt_duration(ms) -> str:
    try:
        total = int(ms or 0)
    except (TypeError, ValueError):
        return "-"
    if total <= 0:
        return "-"
    seconds, millis = divmod(total, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{seconds:02d}s"
    if minutes:
        return f"{minutes}m{seconds:02d}s"
    return f"{seconds}s" if millis == 0 else f"{seconds}.{millis // 100}s"


def fmt_time(value) -> str:
    if value in (None, ""):
        return "-"
    text = str(value).replace("T", " ")
    if text.endswith("Z"):
        text = text[:-1]
    if "." in text:
        text = text.split(".", 1)[0]
    return text[:19]


class Output:
    """所有命令共用的输出器。

    log(level, message, extra=None) 由 shell 注入；未注入时退化为 print（便于单测）。
    `json_mode=True` 时只输出原始 JSON，不写文本日志。
    """

    def __init__(self, json_mode: bool = False, color: bool = True, log=None) -> None:
        self.json_mode = json_mode
        self.color = color
        self.log = log
        self._emitted = False

    def begin(self) -> None:
        """每条命令开始前重置输出状态（JSON 模式只允许一帧结果）。"""
        self._emitted = False

    # ------------------------------------------------------------ 落点

    def _write(self, level: str, text: str = "") -> None:
        for line in str(text).splitlines():
            if not line.strip():
                continue
            if self.log is not None:
                try:
                    self.log(level, line)
                    continue
                except Exception:  # noqa: BLE001 - 日志失败时退回直接输出
                    pass
            print(line)

    def _paint(self, kind: str, text: str) -> str:
        if not self.color:
            return text
        return f"{COLORS.get(kind, '')}{text}{RESET}"

    # ------------------------------------------------------------ 基础

    def line(self, text: str = "") -> None:
        self._write("INFO", text)

    def ok(self, message: str) -> None:
        if self.json_mode:
            if not self._emitted:
                self.emit({"ok": True, "message": message})
            return
        self._write("INFO", f"{self._paint('ok', '✔')} {message}")

    def warn(self, message: str) -> None:
        if self.json_mode:
            if not self._emitted:
                self.emit({"ok": True, "warning": message})
            return
        self._write("WARN", f"{self._paint('warn', '!')} {message}")

    def error(self, message: str, hint: str | None = None) -> None:
        if self.json_mode:
            self.emit({"ok": False, "error": message, "hint": hint})
            return
        self._write("ERROR", f"{self._paint('error', '✘')} {message}")
        if hint:
            self._write("INFO", f"  {self._paint('info', '提示')}：{hint}")

    def note(self, message: str) -> None:
        if self.json_mode:
            return
        self._write("INFO", f"{self._paint('info', '·')} {message}")

    def emit(self, payload) -> None:
        text = json.dumps(payload, ensure_ascii=False, default=_default, indent=2)
        print(text)
        self._emitted = True
        if self.log is not None:
            try:
                # 原始 JSON 已直接打印，这里只留审计副本，避免控制台重复
                self.log("INFO", text, {"console": False, "event": "cli.json"})
            except Exception:  # noqa: BLE001
                pass

    def data(self, payload) -> None:
        if self.json_mode:
            self.emit(payload)

    # ------------------------------------------------------------ 结构化

    def table(self, headers: list[str], rows: list[list], *, align: list[str] | None = None) -> None:
        if self.json_mode:
            if not self._emitted:
                self.emit({"columns": headers, "rows": rows})
            return
        if not rows:
            self._write("INFO", f"{self._paint('info', '·')} 没有匹配的数据")
            return
        cells = [[truncate(item, 46) for item in row] for row in rows]
        widths = [text_width(header) for header in headers]
        for row in cells:
            for index, cell in enumerate(row):
                widths[index] = max(widths[index], text_width(cell))
        aligns = align or ["left"] * len(headers)
        header_line = "  ".join(
            self._paint("info", pad(header, widths[index])) for index, header in enumerate(headers)
        )
        self._write("INFO", header_line)
        self._write("INFO", "─" * min(120, sum(widths) + 2 * (len(headers) - 1)))
        for row in cells:
            self._write(
                "INFO", "  ".join(pad(cell, widths[index], aligns[index]) for index, cell in enumerate(row))
            )

    def kv(self, items: dict, title: str | None = None) -> None:
        if self.json_mode:
            if not self._emitted:
                self.emit(items)
            return
        if title:
            self._write("INFO", self._paint("info", title))
        width = max((text_width(str(key)) for key in items), default=0)
        for key, value in items.items():
            self._write("INFO", f"{pad(str(key), width)}  {value}")

    def section(self, title: str) -> None:
        if self.json_mode:
            return
        text = f"{BOLD}{title}{RESET}" if self.color else title
        self._write("INFO", text)
        self._write("INFO", self._paint("info", "─" * min(60, max(12, text_width(title)))))


def _default(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)
