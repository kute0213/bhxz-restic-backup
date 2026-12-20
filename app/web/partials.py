"""片段路由：面板内无刷新切换时返回的 HTML 片段。"""

from __future__ import annotations

from flask import Blueprint, render_template

from app.web.views import VIEWS, page_login_required

bp = Blueprint("partials", __name__)


@bp.get("/partials/<view>")
@page_login_required
def partial(view: str):
    if view not in VIEWS:
        return "未知视图", 404
    return render_template(f"pages/{view}.html")
