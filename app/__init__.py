"""Flask 应用工厂。"""

from __future__ import annotations

from datetime import timedelta

from flask import Flask, request

from app import bootstrap, settings
from app.api import register_api
from app.security import crypto
from app.services import Services
from app.web import partials as web_partials
from app.web import views as web_views


def create_app(start_services: bool = True) -> Flask:
    prepared = bootstrap.prepare()

    app = Flask(
        __name__,
        static_folder=str(settings.BASE_DIR / "app" / "web" / "static"),
        static_url_path="/static",
        template_folder=str(settings.BASE_DIR / "app" / "web" / "templates"),
    )
    app.config.update(
        SECRET_KEY=crypto.secret_key().decode("utf-8"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=settings.SESSION_TIMEOUT_HOURS),
        JSON_AS_ASCII=False,
        SEND_FILE_MAX_AGE_DEFAULT=0,
    )

    @app.after_request
    def _revalidate_static(response):
        """静态资源必须每次回源校验：否则升级后浏览器会继续用旧 JS 调新接口。"""
        if request.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        elif response.mimetype == "text/html":
            response.headers["Cache-Control"] = "no-store"
        return response

    services = Services(prepared["app_config"])
    app.extensions["services"] = services
    if start_services:
        services.start()
        upgrade_summary = prepared.get("upgrade") or {}
        if upgrade_summary.get("changed"):
            services.log_store.info(
                "upgrade",
                "upgrade.applied",
                f"自动升级完成：app.yaml 补 {len(upgrade_summary.get('app_config') or [])} 个键，"
                f"{len(upgrade_summary.get('tasks') or {})} 个任务配置补默认值",
            )

    register_api(app)
    app.register_blueprint(web_views.bp)
    app.register_blueprint(web_partials.bp)
    return app
