"""日志管理器：级别过滤、异步队列、批量分发与生命周期。

进程内单例，所有 Logger 共用同一个队列与后台写线程，保证 DuckDB 单写者。
"""

from __future__ import annotations

import queue
import threading
from typing import Iterable

from app.observability.levels import LogLevel
from app.observability.record import LogRecord
from app.observability.sinks import DuckDBSink, FileSink, Sink, ConsoleSink


class LoggingManager:
    def __init__(
        self,
        min_level: LogLevel | str = LogLevel.INFO,
        sinks: Iterable[Sink] | None = None,
        queue_size: int = 20000,
        batch_size: int = 200,
    ) -> None:
        self.min_level = LogLevel.parse(min_level)
        self.sinks: list[Sink] = list(sinks or [])
        self.batch_size = batch_size
        self._queue: queue.Queue = queue.Queue(maxsize=queue_size)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._dropped = 0
        self._started = False
        self._subscribers: set[queue.Queue] = set()
        self._sub_lock = threading.Lock()

    # ------------------------------------------------------------ 生命周期

    def start(self) -> None:
        if self._started:
            return
        for sink in self.sinks:
            sink.open()
        self._thread = threading.Thread(target=self._writer_loop, name="log-writer", daemon=True)
        self._thread.start()
        self._started = True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        for sink in self.sinks:
            sink.close()
        self._started = False

    def enable_console(self) -> bool:
        """确保存在控制台落点：CLI 命令输出依赖它，返回是否新增。"""
        for sink in self.sinks:
            if isinstance(sink, ConsoleSink):
                return False
        sink = ConsoleSink()
        sink.open()
        self.sinks.append(sink)
        return True

    # ------------------------------------------------------------ 写入

    def emit(self, record: LogRecord) -> bool:
        if record.level < self.min_level:
            return False
        try:
            self._queue.put_nowait(record)
            return True
        except queue.Full:
            self._dropped += 1
            return False

    def _writer_loop(self) -> None:
        batch: list[LogRecord] = []
        while not self._stop.is_set() or not self._queue.empty():
            try:
                batch.append(self._queue.get(timeout=0.4))
            except queue.Empty:
                pass
            while len(batch) < self.batch_size:
                try:
                    batch.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            if batch:
                self._dispatch(batch)
                batch = []
        if batch:
            self._dispatch(batch)

    def _dispatch(self, records: list[LogRecord]) -> None:
        for sink in self.sinks:
            try:
                sink.write(records)
            except Exception:  # noqa: BLE001 - 单个落点失败不影响其它落点
                continue
        self._publish(records)

    # ------------------------------------------------------------ 订阅（SSE）

    def subscribe(self, maxsize: int = 2000) -> queue.Queue:
        """注册一个实时日志订阅队列；调用方负责在结束时 unsubscribe。"""
        subscriber: queue.Queue = queue.Queue(maxsize=maxsize)
        with self._sub_lock:
            self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: queue.Queue) -> None:
        with self._sub_lock:
            self._subscribers.discard(subscriber)

    def _publish(self, records: list[LogRecord]) -> None:
        with self._sub_lock:
            if not self._subscribers:
                return
            targets = list(self._subscribers)
        rows = [record.to_dict() for record in records]
        for subscriber in targets:
            for row in rows:
                try:
                    subscriber.put_nowait(row)
                except queue.Full:
                    # 订阅端读得太慢：丢掉最旧一条，保证实时性优先
                    try:
                        subscriber.get_nowait()
                        subscriber.put_nowait(row)
                    except (queue.Empty, queue.Full):
                        break

    def flush(self, timeout: float = 2.0) -> None:
        waiter = threading.Event()
        waited = 0.0
        while self._queue.qsize() > 0 and waited < timeout:
            waiter.wait(0.05)
            waited += 0.05

    # ------------------------------------------------------------ 查询

    @property
    def dropped(self) -> int:
        total = self._dropped
        for sink in self.sinks:
            total += int(getattr(sink, "dropped", 0) or 0)
        return total

    @property
    def duckdb(self) -> DuckDBSink | None:
        for sink in self.sinks:
            if isinstance(sink, DuckDBSink):
                return sink
        return None

    @property
    def error(self) -> str | None:
        sink = self.duckdb
        return sink.error if sink else "未配置 DuckDB 日志落点"


# ---------------------------------------------------------------- 全局单例

_manager: LoggingManager | None = None


def configure(
    min_level: LogLevel | str = LogLevel.INFO,
    db_path=None,
    console: bool = True,
    log_file=None,
    queue_size: int = 20000,
) -> LoggingManager:
    """装配全局管理器；重复调用会先关闭旧实例。"""
    global _manager
    if _manager is not None:
        _manager.stop()
    sinks: list[Sink] = []
    if db_path is not None:
        sinks.append(DuckDBSink(db_path))
    if log_file is not None:
        sinks.append(FileSink(log_file))
    if console:
        sinks.append(ConsoleSink())
    _manager = LoggingManager(min_level=min_level, sinks=sinks, queue_size=queue_size)
    return _manager


def get_manager() -> LoggingManager:
    global _manager
    if _manager is None:
        _manager = LoggingManager(sinks=[])
    return _manager


def enable_console() -> bool:
    """确保全局管理器存在控制台落点（CLI 命令输出依赖它）。"""
    return get_manager().enable_console()


def set_console_hook(hook) -> None:
    """给控制台落点安装写入钩子（交互式控制台用于重绘提示符）。

    hook=None 时恢复直接写入，不影响 serve 模式。
    """
    manager = get_manager()
    for sink in manager.sinks:
        if isinstance(sink, ConsoleSink):
            sink.set_hook(hook)


def shutdown() -> None:
    global _manager
    if _manager is not None:
        _manager.stop()
        _manager = None
