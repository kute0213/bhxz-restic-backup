"""单管理员认证：PBKDF2 密码、会话、登录限流。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

from flask import session

from app import settings
from app.storage import dao

PBKDF2_ITERATIONS = 600_000
PASSWORD_KEY = "admin.password_hash"
PASSWORD_UPDATED_KEY = "admin.password_updated_at"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algorithm, iterations, salt_hex, digest_hex = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def ensure_admin_password() -> None:
    """首次启动写入默认管理员密码的哈希，之后不再覆盖。"""
    if not dao.get_setting(PASSWORD_KEY):
        dao.set_setting(PASSWORD_KEY, hash_password(settings.DEFAULT_ADMIN_PASSWORD))


def reset_admin_password(new_password: str) -> None:
    dao.set_setting(PASSWORD_KEY, hash_password(new_password))
    from app.utils.timeutil import now_iso

    dao.set_setting(PASSWORD_UPDATED_KEY, now_iso())


def verify_login(username: str, password: str) -> bool:
    if (username or "").strip().lower() != settings.ADMIN_USERNAME.lower():
        return False
    return verify_password(password, dao.get_setting(PASSWORD_KEY))


def change_password(old_password: str, new_password: str) -> None:
    if not verify_password(old_password, dao.get_setting(PASSWORD_KEY)):
        raise ValueError("原密码不正确")
    if len(new_password or "") < 8:
        raise ValueError("新密码至少 8 位")
    reset_admin_password(new_password)


def login_session(username: str) -> None:
    session.clear()
    session["user"] = username
    session["login_at"] = time.time()


def logout_session() -> None:
    session.clear()


def is_authenticated() -> bool:
    user = session.get("user")
    if not user:
        return False
    timeout = settings.SESSION_TIMEOUT_HOURS * 3600
    login_at = session.get("login_at", 0)
    if timeout and time.time() - float(login_at) > timeout:
        session.clear()
        return False
    return True


def current_user() -> str | None:
    return session.get("user")


class LoginThrottle:
    """同一 IP 连续失败锁定，进程内实现。"""

    def __init__(self, max_failures: int = settings.LOGIN_MAX_FAILURES, lock_seconds: int = settings.LOGIN_LOCK_SECONDS):
        self.max_failures = max_failures
        self.lock_seconds = lock_seconds
        self._data: dict[str, list[float]] = {}
        self._guard = threading.Lock()

    def is_locked(self, ip: str) -> int:
        with self._guard:
            entry = self._data.get(ip)
            if not entry:
                return 0
            count, until = int(entry[0]), entry[1]
            if until and until > time.time():
                return int(until - time.time())
            if until and until <= time.time():
                self._data.pop(ip, None)
            return 0

    def fail(self, ip: str) -> None:
        with self._guard:
            count, until = self._data.get(ip, [0, 0])
            count += 1
            if count >= self.max_failures:
                self._data[ip] = [count, time.time() + self.lock_seconds]
            else:
                self._data[ip] = [count, 0]

    def success(self, ip: str) -> None:
        with self._guard:
            self._data.pop(ip, None)


throttle = LoginThrottle()
