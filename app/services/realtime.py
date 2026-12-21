"""实时数据采集与 SSE 广播：磁盘容量 / 磁盘读写速度 / 运行中任务速度。

设计要点：
- **单采样线程**：无论多少页面订阅，同一时刻只做一次采样，然后广播给所有订阅者；
- **每订阅者独立小队列**：队列满时丢最旧帧（实时性优先，不反压采样）；
- **无订阅者时降频**：没有页面在看时每 5 秒才采一次，避免空转；
- 采样线程为守护线程，异常只记录不退出。
"""

from __future__ import annotations

import os
import queue
import shutil
import threading
import time
from typing import TYPE_CHECKING

from app import settings
from app.storage import dao

if TYPE_CHECKING:  # pragma: no cover
    from app.services import Services

INTERVAL = 1.0  # 有订阅者时的采样间隔（秒）
IDLE_INTERVAL = 5.0  # 无订阅者时的采样间隔（秒）
QUEUE_SIZE = 4  # 每个订阅者最多积压的帧数


def _disk_usage(path: str) -> dict:
    """容量信息：路径不存在时向上找最近的已存在目录。"""
    probe = path
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe.rstrip("/\\"))
        if parent == probe:
            break
        probe = parent
    try:
        usage = shutil.disk_usage(probe or path)
    except OSError:
        return {"total": None, "free": None, "used": None, "percent": None}
    percent = round(usage.used / usage.total * 100, 1) if usage.total else None
    return {
        "total": usage.total,
        "free": usage.free,
        "used": usage.used,
        "percent": percent,
    }


def _device_key(path: str) -> str:
    """同一块盘返回同一个 key（Windows 用盘符，其它用 st_dev）。"""
    try:
        return f"dev:{os.stat(path).st_dev}"
    except OSError:
        return f"path:{path}"


def _same_disk(left: str, right: str) -> bool:
    try:
        return os.stat(left).st_dev == os.stat(right).st_dev
    except OSError:
        drive_left = os.path.splitdrive(left)[0].lower()
        drive_right = os.path.splitdrive(right)[0].lower()
        return bool(drive_left) and drive_left == drive_right


def _io_counters() -> tuple[dict | None, list[dict]]:
    """系统总读写与各物理设备读写（psutil 缺失时返回 None）。"""
    try:
        import psutil
    except ImportError:  # pragma: no cover - 可选依赖
        return None, []
    try:
        total = psutil.disk_io_counters(perdisk=False)
    except Exception:  # noqa: BLE001 - 采集失败不能影响服务
        total = None
    devices: list[dict] = []
    try:
        per_disk = psutil.disk_io_counters(perdisk=True) or {}
    except Exception:  # noqa: BLE001
        per_disk = {}
    for name, counter in per_disk.items():
        if name.lower().startswith(("ram", "loop", "fd", "sr", "zram")):
            continue  # 跳过内存盘/回环设备，只保留真实磁盘
        devices.append(
            {
                "name": name,
                "label": name.replace("PhysicalDrive", "物理磁盘 ") if name.startswith("PhysicalDrive") else name,
                "read_bytes": counter.read_bytes,
                "write_bytes": counter.write_bytes,
            }
        )
    devices.sort(key=lambda item: item["read_bytes"] + item["write_bytes"], reverse=True)
    if total is None:
        return None, devices[:4]
    return {"read_bytes": total.read_bytes, "write_bytes": total.write_bytes}, devices[:4]


def _rate(current: float | None, previous: float | None, seconds: float) -> float | None:
    if current is None or previous is None or seconds <= 0:
        return None
    return max(0.0, (current - previous) / seconds)


class RealtimeHub:
    """实时采样 + 广播。所有方法线程安全。"""

    def __init__(self, services: "Services") -> None:
        self.services = services
        self._lock = threading.Lock()
        self._sample_lock = threading.Lock()
        self._subscribers: list[queue.Queue] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._seq = 0
        self._prev_io: tuple[float, float, float] | None = None  # (read, write, ts)
        self._prev_devices: dict[str, tuple[float, float, float]] = {}
        self._prev_runs: dict[int, tuple[float, float]] = {}
        self._last_signature: tuple | None = None

    # ------------------------------------------------------------ 生命周期

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="rb-realtime", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=2)

    # ------------------------------------------------------------ 订阅

    def subscribe(self) -> tuple[queue.Queue, dict]:
        """订阅并立即返回一帧当前快照，避免前端等待首个采样周期。"""
        channel: queue.Queue = queue.Queue(maxsize=QUEUE_SIZE)
        with self._lock:
            self._subscribers.append(channel)
        return channel, self.snapshot()

    def unsubscribe(self, channel: queue.Queue) -> None:
        with self._lock:
            if channel in self._subscribers:
                self._subscribers.remove(channel)

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    # ------------------------------------------------------------ 采样

    def snapshot(self) -> dict:
        with self._sample_lock:
            return self._build_frame()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if self.subscriber_count():
                    with self._sample_lock:
                        frame = self._build_frame()
                    self._broadcast(frame)
                    self._stop.wait(INTERVAL)
                else:
                    self._stop.wait(IDLE_INTERVAL)
            except Exception as exc:  # noqa: BLE001 - 采样异常不能让线程退出
                try:
                    self.services.log_store.warn("realtime", "realtime.sample_failed", f"实时采样失败：{exc}")
                except Exception:  # noqa: BLE001
                    pass
                self._stop.wait(INTERVAL)

    def _build_frame(self) -> dict:
        now = time.time()
        data_path = str(settings.DATA_DIR)
        backup_root = str(self.services.app_config.get("paths", {}).get("backup_root") or data_path)

        disks = [
            {"key": "data", "label": "数据盘", "path": data_path, **_disk_usage(data_path)},
        ]
        if _same_disk(data_path, backup_root):
            disks[0]["label"] = "数据盘 / 备份盘"
        else:
            disks.append({"key": "backup", "label": "备份盘", "path": backup_root, **_disk_usage(backup_root)})
        for disk in disks:
            disk["device"] = _device_key(disk["path"])

        total_io, devices = _io_counters()
        read_bps = write_bps = None
        if total_io is not None:
            if self._prev_io is not None:
                prev_read, prev_write, prev_ts = self._prev_io
                read_bps = _rate(total_io["read_bytes"], prev_read, now - prev_ts)
                write_bps = _rate(total_io["write_bytes"], prev_write, now - prev_ts)
            self._prev_io = (total_io["read_bytes"], total_io["write_bytes"], now)

        device_frames = []
        for device in devices:
            previous = self._prev_devices.get(device["name"])
            item = {"name": device["name"], "label": device["label"], "read_bps": None, "write_bps": None}
            if previous is not None:
                read = _rate(device["read_bytes"], previous[0], now - previous[2])
                write = _rate(device["write_bytes"], previous[1], now - previous[2])
                item["read_bps"] = int(read) if read is not None else None
                item["write_bps"] = int(write) if write is not None else None
            self._prev_devices[device["name"]] = (device["read_bytes"], device["write_bytes"], now)
            device_frames.append(item)

        runs = []
        try:
            active = dao.active_runs()
        except Exception:  # noqa: BLE001 - 数据库忙时保留上一帧能力
            active = []
        seen: dict[int, tuple[float, float]] = {}
        signature = []
        for row in active:
            progress = dict(self.services.progress.get(row["id"]) or {})
            bytes_done = float(progress.get("bytes_done") or row.get("total_bytes_processed") or 0)
            total_bytes = float(progress.get("total_bytes") or row.get("total_bytes_processed") or 0)
            previous = self._prev_runs.get(row["id"])
            speed = None
            if previous is not None:
                speed = _rate(bytes_done, previous[0], now - previous[1])
            seen[row["id"]] = (bytes_done, now)
            percent = progress.get("percent_done")
            if percent is None and total_bytes:
                percent = min(1.0, bytes_done / total_bytes)
            eta = None
            if speed and total_bytes and percent is not None:
                remaining = max(0.0, total_bytes - bytes_done)
                eta = int(remaining / speed) if speed > 1 else None
            runs.append(
                {
                    "id": row["id"],
                    "task_id": row["task_id"],
                    "kind": row["kind"],
                    "status": row["status"],
                    "phase": progress.get("phase") or row["status"],
                    "percent": round(float(percent or 0.0), 4),
                    "bytes_done": int(bytes_done),
                    "total_bytes": int(total_bytes),
                    "files_done": int(progress.get("files_done") or 0),
                    "total_files": int(progress.get("total_files") or 0),
                    "speed_bps": int(speed) if speed is not None else None,
                    "eta_seconds": eta,
                    "vss": bool(progress.get("vss")),
                    "started_at": row.get("started_at"),
                }
            )
            signature.append((row["id"], row["status"]))
        self._prev_runs = seen

        signature.sort()
        changed = self._last_signature is not None and tuple(signature) != self._last_signature
        self._last_signature = tuple(signature)
        self._seq += 1

        return {
            "seq": self._seq,
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "disks": disks,
            "io": {
                "available": total_io is not None,
                "read_bps": int(read_bps) if read_bps is not None else None,
                "write_bps": int(write_bps) if write_bps is not None else None,
                "devices": device_frames,
            },
            "runs": runs,
            "counts": {
                "running": sum(1 for item in runs if item["status"] == "running"),
                "queued": sum(1 for item in runs if item["status"] == "queued"),
                "gate_in_use": self.services.gate.in_use,
                "vss_in_use": self.services.vss_gate.in_use,
            },
            "changed": changed,
        }

    def _broadcast(self, frame: dict) -> None:
        with self._lock:
            channels = list(self._subscribers)
        for channel in channels:
            while True:
                try:
                    channel.put_nowait(frame)
                    break
                except queue.Full:
                    try:
                        channel.get_nowait()  # 丢掉最旧帧，保证看到的是最新数据
                    except queue.Empty:
                        break
