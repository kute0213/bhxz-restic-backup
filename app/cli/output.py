"""交互式 CLI 输出层：表格、键值、JSON、提示与格式化。

与日志系统完全解耦：交互模式下日志只写文件与 DuckDB（控制台落点关闭），
因此终端里只会出现命令自身的确定性输出，不会被异步日志打断。
"""

from __future__ import annotations

import json
import unicodedata
from datetime import datetime

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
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
    """所有命令共用的输出器。`json_mode=True` 时只输出机器可读 JSON。"""

    def __init__(self, json_mode: bool = False, color: bool = True) -> None:
        self.json_mode = json_mode
        self.color = color
        self._emitted = False

    def begin(self) -> None:
        """每条命令开始前重置输出状态（JSON 模式只允许一帧结果）。"""
        self._emitted = False

    # ------------------------------------------------------------ 基础

    def line(self, text: str = "") -> None:
        print(text)

    def _paint(self, kind: str, text: str) -> str:
        if not self.color:
            return text
        return f"{COLORS.get(kind, '')}{text}{RESET}"

    def ok(self, message: str) -> None:
        if self.json_mode:
            if not self._emitted:
                self.emit({"ok": True, "message": message})
            return
        print(f"{self._paint('ok', '✔')} {message}")

    def warn(self, message: str) -> None:
        if self.json_mode:
            if not self._emitted:
                self.emit({"ok": True, "warning": message})
            return
        print(f"{self._paint('warn', '!')} {message}")

    def error(self, message: str, hint: str | None = None) -> None:
        if self.json_mode:
            self.emit({"ok": False, "error": message, "hint": hint})
            return
        print(f"{self._paint('error', '✘')} {message}")
        if hint:
            print(f"  {self._paint('info', '提示')}：{hint}")

    def note(self, message: str) -> None:
        if self.json_mode:
            return
        prefix = self._paint("info", "·")
        print(f"{prefix} {message}")

    def emit(self, payload) -> None:
        print(json.dumps(payload, ensure_ascii=False, default=_default, indent=2))
        self._emitted = True

    # ------------------------------------------------------------ 结构化

    def data(self, payload) -> None:
        """命令的统一出口：JSON 模式直接打印，否则由调用方再转表格。"""
        if self.json_mode:
            self.emit(payload)

    def table(self, headers: list[str], rows: list[list], *, align: list[str] | None = None) -> None:
        if self.json_mode:
            if not self._emitted:
                self.emit({"columns": headers, "rows": rows})
            return
        if not rows:
            print(f"{self._paint('info', '·')} 没有匹配的数据")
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
        print(header_line)
        print(self._paint("info", "─" * min(120, sum(widths) + 2 * (len(headers) - 1))))
        for row in cells:
            print("  ".join(pad(cell, widths[index], aligns[index]) for index, cell in enumerate(row)))

    def kv(self, items: dict, title: str | None = None) -> None:
        if self.json_mode:
            if not self._emitted:
                self.emit(items)
            return
        if title:
            print(self._paint("info", title))
        width = max((text_width(str(key)) for key in items), default=0)
        for key, value in items.items():
            print(f"{pad(str(key), width)}  {value}")

    def section(self, title: str) -> None:
        if self.json_mode:
            return
        print()
        if self.color:
            print(f"{BOLD}{title}{RESET}")
        else:
            print(title)
        print(self._paint("info", "─" * min(60, max(12, text_width(title)))))


def _default(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)
