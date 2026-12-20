"""Flask 应用工厂。"""

from __future__ import annotations

from datetime import timedelta

from flask import Flask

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
    )

    services = Services(prepared["app_config"])
    app.extensions["services"] = services
    if start_services:
        services.start()

    register_api(app)
    app.register_blueprint(web_views.bp)
    app.register_blueprint(web_partials.bp)
    return app
