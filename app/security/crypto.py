"""会话密钥与敏感字段加密（Fernet）。"""

from __future__ import annotations

import os

from cryptography.fernet import Fernet, InvalidToken

from app import settings

_cached_key: bytes | None = None


def secret_key() -> bytes:
    """读取或首次生成 data/cache/secret.key（权限 600）。"""
    global _cached_key
    if _cached_key is not None:
        return _cached_key
    path = settings.SECRET_KEY_FILE
    if path.exists():
        _cached_key = path.read_bytes().strip()
        return _cached_key
    settings.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(key)
    _cached_key = key
    return key


def _fernet() -> Fernet:
    return Fernet(secret_key())


def encrypt(text: str) -> str:
    if text is None:
        return ""
    return _fernet().encrypt(text.encode("utf-8")).decode("utf-8")


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""
