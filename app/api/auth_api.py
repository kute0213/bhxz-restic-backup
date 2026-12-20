"""认证接口。"""

from __future__ import annotations

from flask import Blueprint, request

from app import settings
from app.api.common import ApiError, audit, body, login_required, ok
from app.security import auth

bp = Blueprint("auth_api", __name__, url_prefix="/api/auth")


@bp.get("/status")
def status():
    return ok(
        {
            "authenticated": auth.is_authenticated(),
            "username": auth.current_user(),
            "must_change_password": False,
        }
    )


@bp.post("/login")
def login():
    data = body()
    username = str(data.get("username") or "").strip() or settings.ADMIN_USERNAME
    password = str(data.get("password") or "")
    ip = request.remote_addr or "unknown"

    remain = auth.throttle.is_locked(ip)
    if remain > 0:
        raise ApiError("RATE_LIMITED", f"登录失败次数过多，请 {remain} 秒后再试", 429)

    if not auth.verify_login(username, password):
        auth.throttle.fail(ip)
        audit("auth.login_failed", username)
        raise ApiError("UNAUTHENTICATED", "管理员密码错误", 401)

    auth.throttle.success(ip)
    auth.login_session(username)
    audit("auth.login", username)
    return ok({"username": username})


@bp.post("/logout")
@login_required
def logout():
    audit("auth.logout", auth.current_user())
    auth.logout_session()
    return ok({})


@bp.post("/password")
@login_required
def change_password():
    data = body()
    try:
        auth.change_password(str(data.get("old_password") or ""), str(data.get("new_password") or ""))
    except ValueError as exc:
        field = "old_password" if "原密码" in str(exc) else "new_password"
        raise ApiError("VALIDATION_FAILED", str(exc), 422, field) from None
    audit("auth.password")
    auth.logout_session()
    return ok({"relogin": True})
