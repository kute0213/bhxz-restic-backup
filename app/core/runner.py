"""子进程执行封装：流式输出、超时、取消、进程树终止。"""

from __future__ import annotations

import os
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass, field

from app import settings


@dataclass
class CommandResult:
    argv: list[str]
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    timed_out: bool = False
    canceled: bool = False
    lines: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and not self.canceled

    def command_text(self) -> str:
        return " ".join(shlex.quote(part) for part in self.argv)


def run(
    argv: list[str],
    timeout_seconds: int | None = 3600,
    on_stdout_line=None,
    cancel_event: threading.Event | None = None,
    env_extra: dict | None = None,
) -> CommandResult:
    result = CommandResult(argv=list(argv))
    env = os.environ.copy()
    env["RESTIC_CACHE_DIR"] = str(settings.RESTIC_CACHE_DIR)
    env.setdefault("RESTIC_PROGRESS_FPS", "1")
    if env_extra:
        env.update(env_extra)

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    started = time.time()
    popen_kwargs = {}
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    process = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
        cwd=str(settings.BASE_DIR),
        creationflags=creationflags,
        **popen_kwargs,
    )

    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def read_stream(stream, chunks, callback=None):
        try:
            for line in iter(stream.readline, ""):
                chunks.append(line)
                if callback:
                    try:
                        callback(line.rstrip("\r\n"))
                    except Exception:  # noqa: BLE001 - 回调异常不能中断读取
                        pass
        finally:
            stream.close()

    stdout_thread = threading.Thread(
        target=read_stream, args=(process.stdout, stdout_chunks, on_stdout_line), daemon=True
    )
    stderr_thread = threading.Thread(target=read_stream, args=(process.stderr, stderr_chunks), daemon=True)
    stdout_thread.start()
    stderr_thread.start()

    deadline = started + timeout_seconds if timeout_seconds else None
    while True:
        if process.poll() is not None:
            break
        if cancel_event is not None and cancel_event.is_set():
            result.canceled = True
            _terminate_tree(process)
            break
        if deadline is not None and time.time() > deadline:
            result.timed_out = True
            _terminate_tree(process)
            break
        time.sleep(0.1)

    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        _terminate_tree(process, force=True)

    stdout_thread.join(timeout=5)
    stderr_thread.join(timeout=5)

    result.exit_code = process.returncode
    result.stdout = "".join(stdout_chunks)
    result.stderr = "".join(stderr_chunks)
    result.lines = [line for line in result.stdout.splitlines() if line.strip()]
    result.duration_ms = int((time.time() - started) * 1000)
    return result


def _terminate_tree(process: subprocess.Popen, force: bool = False) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                check=False,
                capture_output=True,
            )
        else:
            try:
                os.killpg(os.getpgid(process.pid), 9 if force else 15)
            except OSError:
                process.terminate()
    except Exception:  # noqa: BLE001
        try:
            process.kill()
        except Exception:  # noqa: BLE001
            pass


def check_restic_version(executable: str) -> str:
    try:
        completed = subprocess.run(
            [executable, "version"],
            capture_output=True,
            text=True,
            timeout=15,
            encoding="utf-8",
            errors="replace",
        )
        return (completed.stdout or completed.stderr or "").strip().splitlines()[0]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"无法执行 restic：{exc}") from exc
