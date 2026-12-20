"""cron 表达式的校验、描述与下次执行时间计算。"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger

WEEKDAYS = ("周日", "周一", "周二", "周三", "周四", "周五", "周六")

# APScheduler 的数字星期是 0=周一，标准 crontab 是 0/7=周日，必须显式转换
_DOW_NAMES = {0: "sun", 1: "mon", 2: "tue", 3: "wed", 4: "thu", 5: "fri", 6: "sat", 7: "sun"}


def _convert_dow(field: str) -> str:
    text = field.strip()
    if not text:
        return text
    if any(ch.isalpha() for ch in text):
        return text
    parts = []
    for chunk in text.split(","):
        step = ""
        if "/" in chunk:
            chunk, step = chunk.split("/", 1)
            step = f"/{step}"
        if chunk in ("*", ""):
            parts.append(f"*{step}")
            continue
        if "-" in chunk:
            start, end = chunk.split("-", 1)
            if start.isdigit() and end.isdigit():
                parts.append(f"{_DOW_NAMES[int(start) % 7]}-{_DOW_NAMES[int(end) % 7]}{step}")
            else:
                parts.append(f"{chunk}{step}")
            continue
        if chunk.isdigit():
            parts.append(f"{_DOW_NAMES[int(chunk) % 7]}{step}")
        else:
            parts.append(f"{chunk}{step}")
    return ",".join(parts)


def to_trigger(expr: str, timezone: str = "Asia/Shanghai") -> CronTrigger:
    """把标准 5 段 cron 转成 APScheduler 触发器（修正星期编号差异）。"""
    parts = str(expr).split()
    if len(parts) != 5:
        raise ValueError("cron 必须是 5 段：分 时 日 月 周")
    minute, hour, dom, month, dow = parts
    return CronTrigger(
        minute=minute,
        hour=hour,
        day=dom,
        month=month,
        day_of_week=_convert_dow(dow),
        timezone=timezone,
    )


def validate(expr: str, timezone: str = "Asia/Shanghai") -> None:
    """校验 5 段标准 cron，非法时抛出 ValueError。"""
    if not expr or not str(expr).strip():
        raise ValueError("cron 表达式不能为空")
    to_trigger(expr, timezone)


def next_run(expr: str, timezone: str = "Asia/Shanghai") -> datetime | None:
    trigger = to_trigger(expr, timezone)
    return trigger.get_next_fire_time(None, datetime.now(ZoneInfo(timezone)))


def min_interval_seconds(expr: str, timezone: str = "Asia/Shanghai") -> int | None:
    """估算最近两次触发间隔，用于拒绝过于频繁的计划。"""
    trigger = to_trigger(expr, timezone)
    start = datetime.now(ZoneInfo(timezone))
    first = trigger.get_next_fire_time(None, start)
    if first is None:
        return None
    second = trigger.get_next_fire_time(first, first + timedelta(seconds=1))
    if second is None:
        return None
    return int((second - first).total_seconds())


def describe(expr: str) -> str:
    parts = str(expr).split()
    if len(parts) != 5:
        return "无效表达式"
    minute, hour, dom, month, dow = parts
    if not (minute.isdigit() and hour.isdigit()):
        return "自定义计划"
    clock = f"{int(hour):02d}:{int(minute):02d}"
    if dom == "*" and month == "*" and dow == "*":
        return f"每天 {clock}"
    if dom == "*" and month == "*" and dow.isdigit():
        return f"每{WEEKDAYS[int(dow) % 7]} {clock}"
    if month == "*" and dow == "*" and dom.isdigit():
        return f"每月 {int(dom)} 日 {clock}"
    return "自定义计划"


def from_ui_mode(mode: str, hour: int, minute: int, weekday: int = 0, day: int = 1) -> str:
    """把面板的计划模式转换为 cron。"""
    if mode == "daily":
        return f"{int(minute)} {int(hour)} * * *"
    if mode == "weekly":
        return f"{int(minute)} {int(hour)} * * {int(weekday)}"
    if mode == "monthly":
        return f"{int(minute)} {int(hour)} {int(day)} * *"
    raise ValueError("未知的计划模式")


def parse_ui_mode(expr: str) -> dict:
    """从 cron 反推面板可显示的模式。"""
    parts = str(expr).split()
    if len(parts) != 5:
        return {"mode": "custom", "hour": 3, "minute": 0, "weekday": 0, "day": 1}
    minute, hour, dom, month, dow = parts
    if minute.isdigit() and hour.isdigit():
        if dom == "*" and month == "*" and dow == "*":
            return {"mode": "daily", "hour": int(hour), "minute": int(minute), "weekday": 0, "day": 1}
        if dom == "*" and month == "*" and dow.isdigit():
            return {
                "mode": "weekly",
                "hour": int(hour),
                "minute": int(minute),
                "weekday": int(dow) % 7,
                "day": 1,
            }
        if month == "*" and dow == "*" and dom.isdigit():
            return {"mode": "monthly", "hour": int(hour), "minute": int(minute), "weekday": 0, "day": int(dom)}
    return {"mode": "custom", "hour": 3, "minute": 0, "weekday": 0, "day": 1}
