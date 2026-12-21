"""实时数据流：磁盘容量、磁盘读写速度、运行中任务速度（SSE）。"""

from __future__ import annotations

import json
import queue

from flask import Blueprint, Response, stream_with_context

from app.api.common import login_required, ok, services

bp = Blueprint("stream_api", __name__, url_prefix="/api/stream")

HEARTBEAT_SECONDS = 15


def _encode(frame: dict) -> str:
    return f"event: metrics\ndata: {json.dumps(frame, ensure_ascii=False)}\n\n"


@bp.get("/now")
@login_required
def stream_now():
    """一次性快照：供脚本、单元验证或 SSE 不可用时兜底。"""
    return ok(services().realtime_hub.snapshot())


@bp.get("")
@login_required
def stream_metrics():
    """SSE：首帧立即返回当前快照，随后按采样周期推送统一帧。"""
    hub = services().realtime_hub
    channel, first = hub.subscribe()

    def generate():
        try:
            yield _encode(first)
            while True:
                try:
                    frame = channel.get(timeout=HEARTBEAT_SECONDS)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                yield _encode(frame)
        except GeneratorExit:
            return
        finally:
            hub.unsubscribe(channel)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
