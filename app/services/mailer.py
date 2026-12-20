"""SMTP 邮件发送与邮件设置读写。"""

from __future__ import annotations

import json
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

from app.security import crypto
from app.storage import dao

KEYS = {
    "host": "smtp.host",
    "port": "smtp.port",
    "security": "smtp.security",
    "username": "smtp.username",
    "password": "smtp.password",
    "from_addr": "smtp.from_addr",
    "from_name": "smtp.from_name",
}
RECIPIENTS_KEY = "alert.recipients"


@dataclass
class MailSettings:
    host: str = ""
    port: int = 465
    security: str = "ssl"
    username: str = ""
    password: str = ""
    from_addr: str = ""
    from_name: str = "备份系统"

    def ready(self) -> bool:
        return bool(self.host and self.from_addr and self.port)


def load_mail_settings() -> MailSettings:
    values = dao.all_settings()
    settings = MailSettings()
    settings.host = values.get(KEYS["host"], "") or ""
    try:
        settings.port = int(values.get(KEYS["port"]) or 465)
    except (TypeError, ValueError):
        settings.port = 465
    settings.security = (values.get(KEYS["security"]) or "ssl").lower()
    settings.username = values.get(KEYS["username"], "") or ""
    settings.password = crypto.decrypt(values.get(KEYS["password"], "") or "")
    settings.from_addr = values.get(KEYS["from_addr"], "") or ""
    settings.from_name = values.get(KEYS["from_name"], "") or "备份系统"
    return settings


def save_mail_settings(payload: dict) -> None:
    mapping = {
        "host": payload.get("host"),
        "port": payload.get("port"),
        "security": payload.get("security"),
        "username": payload.get("username"),
        "from_addr": payload.get("from_addr"),
        "from_name": payload.get("from_name"),
    }
    for field, value in mapping.items():
        if value is not None:
            dao.set_setting(KEYS[field], str(value).strip())

    password = payload.get("password")
    if password:
        dao.set_setting(KEYS["password"], crypto.encrypt(str(password)))


def mail_settings_masked() -> dict:
    settings = load_mail_settings()
    return {
        "host": settings.host,
        "port": settings.port,
        "security": settings.security,
        "username": settings.username,
        "password": "********" if settings.password else "",
        "from_addr": settings.from_addr,
        "from_name": settings.from_name,
        "configured": settings.ready(),
    }


def load_recipients() -> list[str]:
    raw = dao.get_setting(RECIPIENTS_KEY)
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(item).strip() for item in data if str(item).strip()]
    except json.JSONDecodeError:
        return [item.strip() for item in str(raw).split(",") if item.strip()]
    return []


def save_recipients(recipients: list[str]) -> None:
    cleaned: list[str] = []
    for item in recipients:
        text = str(item).strip()
        if text and text not in cleaned:
            cleaned.append(text)
    dao.set_setting(RECIPIENTS_KEY, json.dumps(cleaned, ensure_ascii=False))


def send_mail(
    settings: MailSettings,
    recipients: list[str],
    subject: str,
    body: str,
    timeout: int = 30,
) -> None:
    if not recipients:
        raise RuntimeError("没有配置收件人")
    if not settings.ready():
        raise RuntimeError("SMTP 未配置完整（服务器 / 发件人 / 端口）")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = f"{settings.from_name} <{settings.from_addr}>" if settings.from_name else settings.from_addr
    message["To"] = ", ".join(recipients)
    message.set_content(body)

    if settings.security == "ssl":
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(settings.host, settings.port, timeout=timeout, context=context) as client:
            if settings.username:
                client.login(settings.username, settings.password)
            client.send_message(message)
    else:
        with smtplib.SMTP(settings.host, settings.port, timeout=timeout) as client:
            if settings.security == "starttls":
                client.starttls(context=ssl.create_default_context())
            if settings.username:
                client.login(settings.username, settings.password)
            client.send_message(message)
