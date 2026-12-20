"""接口公共设施：响应封装、鉴权装饰器、参数解析。"""

from __future__ import annotations

from functools import wraps

from flask import current_app, jsonify, request

from app.security import auth
from app.storage import dao


class ApiError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status: int = 400,
        field: str | None = None,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.field = field
        self.details = details or {}


def ok(data=None, meta: dict | None = None, status: int = 200):
    payload: dict = {"ok": True, "data": data if data is not None else {}}
    if meta:
        payload["meta"] = meta
    return jsonify(payload), status


def fail(code: str, message: str, status: int = 400, field: str | None = None, details: dict | None = None):
    payload = {
        "ok": False,
        "error": {"code": code, "message": message, "field": field, "details": details or {}},
    }
    return jsonify(payload), status


def body() -> dict:
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return {}


def login_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not auth.is_authenticated():
            raise ApiError("UNAUTHENTICATED", "请先登录", 401)
        return func(*args, **kwargs)

    return wrapper


def services():
    return current_app.extensions["services"]


def pagination(default_size: int = 50) -> tuple[int, int]:
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = min(200, max(1, int(request.args.get("page_size", default_size))))
    except (TypeError, ValueError):
        page_size = default_size
    return page, page_size


def audit(action: str, target: str | None = None, detail: dict | None = None) -> None:
    dao.add_audit(
        auth.current_user() or "admin",
        action,
        target,
        detail,
        request.headers.get("X-Forwarded-For", request.remote_addr),
    )
