"""任务级互斥锁与并发闸门。

内存锁负责同进程内线程互斥，文件锁负责跨进程（面板 + CLI）互斥。
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from app import settings


class LockBusy(RuntimeError):
    """任务已在执行中。"""


_registry_guard = threading.Lock()
_registry: dict[str, threading.Lock] = {}


def _memory_lock(name: str) -> threading.Lock:
    with _registry_guard:
        return _registry.setdefault(name, threading.Lock())


class TaskLock:
    """非阻塞独占锁，拿不到直接抛 LockBusy。"""

    def __init__(self, name: str, lock_dir: Path | None = None, wait: float = 0) -> None:
        self.name = name
        self.path = Path(lock_dir or settings.LOCKS_DIR) / f"{name}.lock"
        self.wait = wait
        self._mem = _memory_lock(name)
        self._fh = None

    def acquire(self, wait: float = 0) -> None:
        deadline = time.time() + max(0.0, float(wait))
        while True:
            if self._mem.acquire(blocking=False):
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    self._fh = open(self.path, "a+b")
                    if _lock_file(self._fh):
                        return
                    self._fh.close()
                    self._fh = None
                except Exception:
                    if self._fh is not None:
                        self._fh.close()
                        self._fh = None
                finally:
                    if self._fh is None:
                        try:
                            self._mem.release()
                        except RuntimeError:
                            pass
            if time.time() >= deadline:
                raise LockBusy(f"任务 {self.name} 正在运行")
            time.sleep(0.5)

    def release(self) -> None:
        if self._fh is not None:
            try:
                _unlock_file(self._fh)
            finally:
                self._fh.close()
                self._fh = None
        try:
            self._mem.release()
        except RuntimeError:
            pass

    def __enter__(self) -> "TaskLock":
        self.acquire(self.wait)
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def _lock_file(fh) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock_file(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


class ConcurrencyGate:
    """全局并发闸门。"""

    def __init__(self, limit: int = 2) -> None:
        self._sem = threading.BoundedSemaphore(max(1, int(limit)))

    def try_acquire(self) -> bool:
        return self._sem.acquire(blocking=False)

    def acquire(self, timeout: float | None = None) -> bool:
        if timeout is None:
            self._sem.acquire()
            return True
        return self._sem.acquire(timeout=timeout)

    def release(self) -> None:
        try:
            self._sem.release()
        except ValueError:
            pass
