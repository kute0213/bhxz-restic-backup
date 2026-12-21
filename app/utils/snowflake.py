"""雪花算法（Snowflake）：64 位分布式唯一 ID。

结构（高位 → 低位）：
    41 位毫秒时间戳（自定义纪元 2024-01-01T00:00:00Z）
    10 位 worker id（0~1023，单机持久化在 data/config/worker.id，可用 RB_WORKER_ID 覆盖）
    12 位毫秒内序列（0~4095，同一毫秒最多 4096 个 ID）

约束：
  - 线程安全（模块内单例 + 互斥锁）；
  - 时钟回拨时钳制到上次时间戳，宁可等待也不产生重复 ID；
  - 同一毫秒序列耗尽时自旋到下一毫秒；
  - worker id 随机生成后落盘，进程重启仍复用，多个面板实例请显式设置不同的 RB_WORKER_ID。

任务 ID 直接使用十进制字符串，天然满足 `[a-z0-9][a-z0-9-]{1,39}` 的校验规则。
"""

from __future__ import annotations

import os
import secrets
import threading
import time

from app import settings

EPOCH_MS = 1704067200000  # 2024-01-01T00:00:00Z
WORKER_BITS = 10
SEQUENCE_BITS = 12
MAX_WORKER_ID = (1 << WORKER_BITS) - 1
MAX_SEQUENCE = (1 << SEQUENCE_BITS) - 1
WORKER_FILE = settings.CONFIG_DIR / "worker.id"


def _read_worker_file() -> int | None:
    try:
        text = WORKER_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(text) if text.isdigit() else None


def worker_id() -> int:
    """解析 worker id：环境变量 > 落盘文件 > 随机生成并落盘。"""
    raw = str(os.environ.get("RB_WORKER_ID") or "").strip()
    if raw.isdigit():
        return int(raw) % (MAX_WORKER_ID + 1)
    existing = _read_worker_file()
    if existing is not None:
        return existing % (MAX_WORKER_ID + 1)
    value = secrets.randbelow(MAX_WORKER_ID + 1)
    try:
        WORKER_FILE.parent.mkdir(parents=True, exist_ok=True)
        WORKER_FILE.write_text(str(value), encoding="utf-8")
    except OSError:
        pass
    return value


class SnowflakeGenerator:
    def __init__(self, worker: int | None = None) -> None:
        self.worker = (worker if worker is not None else worker_id()) % (MAX_WORKER_ID + 1)
        self._lock = threading.Lock()
        self._last_ms = 0
        self._sequence = 0

    def next_id(self) -> int:
        with self._lock:
            now = int(time.time() * 1000)
            if now < self._last_ms:
                # 时钟回拨：钳制到上次时间，避免同一时间戳重复
                now = self._last_ms
            if now == self._last_ms:
                self._sequence = (self._sequence + 1) & MAX_SEQUENCE
                if self._sequence == 0:
                    while now <= self._last_ms:
                        now = int(time.time() * 1000)
            else:
                self._sequence = 0
            self._last_ms = now
            return ((now - EPOCH_MS) << (WORKER_BITS + SEQUENCE_BITS)) | (self.worker << SEQUENCE_BITS) | self._sequence

    def next_str(self) -> str:
        return str(self.next_id())


_generator: SnowflakeGenerator | None = None
_generator_lock = threading.Lock()


def generator() -> SnowflakeGenerator:
    global _generator
    if _generator is None:
        with _generator_lock:
            if _generator is None:
                _generator = SnowflakeGenerator()
    return _generator


def next_id() -> int:
    return generator().next_id()


def next_str() -> str:
    """通用雪花 ID（十进制字符串）：运行记录、审计、告警、计划等长期对象统一使用。"""
    return generator().next_str()


def next_task_id() -> str:
    """任务 ID：十进制雪花 ID，保证唯一且在文件系统中可直接作为文件名。"""
    return generator().next_str()
