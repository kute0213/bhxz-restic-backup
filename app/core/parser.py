"""restic NDJSON 输出解析。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field


@dataclass
class BackupProgress:
    percent_done: float = 0.0
    files_done: int = 0
    bytes_done: int = 0
    total_files: int = 0
    total_bytes: int = 0
    current_files: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "percent_done": round(self.percent_done, 4),
            "files_done": self.files_done,
            "bytes_done": self.bytes_done,
            "total_files": self.total_files,
            "total_bytes": self.total_bytes,
        }


@dataclass
class BackupSummary:
    snapshot_id: str | None = None
    files_new: int = 0
    files_changed: int = 0
    files_unmodified: int = 0
    dirs_new: int = 0
    dirs_changed: int = 0
    data_added: int = 0
    total_bytes_processed: int = 0
    total_duration_ms: int = 0
    snapshot_time: str | None = None


class BackupParser:
    """逐行消费 restic backup --json 输出。"""

    def __init__(self) -> None:
        self.progress = BackupProgress()
        self.summary = BackupSummary()
        self.messages: list[str] = []
        self.errors: list[str] = []
        self.had_summary = False

    def feed(self, line: str) -> None:
        text = (line or "").strip()
        if not text:
            return
        if not text.startswith("{"):
            self.messages.append(text)
            return
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            self.messages.append(text)
            return
        kind = payload.get("message_type")
        if kind == "status":
            self.progress.percent_done = float(payload.get("percent_done") or 0.0)
            self.progress.files_done = int(payload.get("files_done") or 0)
            self.progress.bytes_done = int(payload.get("bytes_done") or 0)
            self.progress.total_files = int(payload.get("total_files") or 0)
            self.progress.total_bytes = int(payload.get("total_bytes") or 0)
            current = payload.get("current_files") or []
            if isinstance(current, list) and current:
                self.progress.current_files = [str(item) for item in current[:5]]
        elif kind == "summary":
            self.had_summary = True
            self.summary.snapshot_id = payload.get("snapshot_id")
            self.summary.files_new = int(payload.get("files_new") or 0)
            self.summary.files_changed = int(payload.get("files_changed") or 0)
            self.summary.files_unmodified = int(payload.get("files_unmodified") or 0)
            self.summary.dirs_new = int(payload.get("dirs_new") or 0)
            self.summary.dirs_changed = int(payload.get("dirs_changed") or 0)
            self.summary.data_added = int(payload.get("data_added") or 0)
            self.summary.total_bytes_processed = int(payload.get("total_bytes_processed") or 0)
            self.summary.total_duration_ms = int(payload.get("total_duration") or 0)
            snapshot = payload.get("snapshot") or {}
            if isinstance(snapshot, dict):
                self.summary.snapshot_time = snapshot.get("time")
        elif kind == "error":
            self.errors.append(str(payload.get("message") or payload.get("error") or payload))

    @property
    def snapshot_id(self) -> str | None:
        return self.summary.snapshot_id


def parse_json_lines(lines: list[str]) -> list[dict]:
    items: list[dict] = []
    for line in lines:
        text = (line or "").strip()
        if not text.startswith("{"):
            continue
        try:
            items.append(json.loads(text))
        except json.JSONDecodeError:
            continue
    return items


def extract_json_array(stdout: str) -> list[dict] | dict | None:
    """restic snapshots --json 输出为一个 JSON 数组，可能跨多行。"""
    text = (stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = text.find("[")
    end = text.rfind("]")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    return None


def parse_check_output(stdout: str) -> dict:
    """check --json 输出多行对象，汇总错误与 no errors 标记。"""
    errors: list[str] = []
    for payload in parse_json_lines(stdout.splitlines()):
        if payload.get("message_type") == "error":
            errors.append(str(payload.get("message") or payload))
    text = stdout or ""
    return {
        "errors": errors,
        "no_errors": "no errors were found" in text.lower(),
        "raw_length": len(text),
    }


def parse_forget_output(stdout: str) -> list[dict]:
    """forget --json 输出为「分组数组」，每组的 remove 字段才是被删除的快照。"""
    data = extract_json_array(stdout)
    removed: list[dict] = []
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            if "remove" in item or "keep" in item:
                for snapshot in item.get("remove") or []:
                    if isinstance(snapshot, dict):
                        removed.append(snapshot)
            elif item.get("id"):
                removed.append(item)
    return removed
