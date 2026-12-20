"""片段路由：面板内无刷新切换时返回的 HTML 片段。

片段必须禁用缓存：面板升级后浏览器若复用旧片段，新 JS 会找不到已改名的节点
（历史问题：日志页 `Cannot read properties of null (reading 'addEventListener')`）。
"""

from __future__ import annotations

from flask import Blueprint, make_response, render_template

from app.web.views import VIEWS, page_login_required

bp = Blueprint("partials", __name__)


@bp.get("/partials/<view>")
@page_login_required
def partial(view: str):
    if view not in VIEWS:
        return "未知视图", 404
    response = make_response(render_template(f"pages/{view}.html"))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response
