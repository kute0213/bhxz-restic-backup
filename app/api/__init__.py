"""API 蓝图注册与统一错误处理。"""

from __future__ import annotations

import traceback

from flask import Flask, request
from werkzeug.exceptions import HTTPException

from app.api.auth_api import bp as auth_bp
from app.api.common import ApiError, fail
from app.api.logs_api import bp as logs_bp
from app.api.realtime_api import bp as stream_bp
from app.api.restore_api import bp as restore_bp
from app.api.runs_api import bp as runs_bp
from app.api.settings_api import bp as settings_bp
from app.api.snapshots_api import bp as snapshots_bp
from app.api.system_api import bp as system_bp
from app.api.tasks_api import bp as tasks_bp
from app.api.verify_api import bp as verify_bp
from app.security.path_guard import PathError
from app.services.task_service import TaskError

ALL_BLUEPRINTS = (
    auth_bp,
    tasks_bp,
    runs_bp,
    snapshots_bp,
    restore_bp,
    verify_bp,
    logs_bp,
    stream_bp,
    settings_bp,
    system_bp,
)


def register_api(app: Flask) -> None:
    for blueprint in ALL_BLUEPRINTS:
        app.register_blueprint(blueprint)

    @app.errorhandler(ApiError)
    def handle_api_error(exc: ApiError):
        return fail(exc.code, exc.message, exc.status, exc.field, exc.details)

    @app.errorhandler(TaskError)
    def handle_task_error(exc: TaskError):
        return fail("VALIDATION_FAILED", exc.message, 422, exc.field)

    @app.errorhandler(PathError)
    def handle_path_error(exc: PathError):
        return fail("VALIDATION_FAILED", str(exc), 422)

    @app.errorhandler(HTTPException)
    def handle_http_error(exc: HTTPException):
        if request.path.startswith("/api/"):
            code = "NOT_FOUND" if exc.code == 404 else f"HTTP_{exc.code}"
            return fail(code, exc.description or exc.name, exc.code or 500)
        return exc

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception):
        services = app.extensions.get("services")
        if services is not None:
            services.log_store.error(
                "web",
                "unhandled_exception",
                f"{type(exc).__name__}: {exc}",
                extra={"traceback": traceback.format_exc()[-2000:]},
            )
        if request.path.startswith("/api/"):
            return fail("INTERNAL", f"{type(exc).__name__}: {exc}", 500)
        return "服务器内部错误，请查看 data/logs 下的日志", 500
