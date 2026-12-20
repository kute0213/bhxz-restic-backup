"""页面层：Jinja2 首屏渲染与无刷新片段。"""

from __future__ import annotations

from functools import wraps
from typing import Callable

from flask import Blueprint, redirect, render_template, request, url_for

from app import settings
from app.security import auth

bp = Blueprint("web", __name__)

VIEWS = {
    "dashboard": "总览",
    "tasks": "任务",
    "task-form": "任务配置",
    "task-detail": "任务详情",
    "run-detail": "执行详情",
    "snapshots": "快照",
    "restore": "恢复",
    "verify": "校验",
    "logs": "日志",
    "settings": "设置",
}


def page_login_required(func: Callable):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not auth.is_authenticated():
            return redirect(url_for("web.login", next=request.path))
        return func(*args, **kwargs)

    return wrapper


def render_page(view: str, title: str, **context):
    return render_template(
        "base.html",
        view=view,
        title=title,
        views=VIEWS,
        version=settings.VERSION,
        username=auth.current_user(),
        **context,
    )


@bp.get("/login")
def login():
    if auth.is_authenticated():
        return redirect("/")
    return render_template("login.html", version=settings.VERSION, next=request.args.get("next") or "/")


@bp.get("/")
@page_login_required
def dashboard():
    return render_page("dashboard", "总览")


@bp.get("/tasks")
@page_login_required
def tasks():
    return render_page("tasks", "任务")


@bp.get("/tasks/new")
@page_login_required
def task_new():
    return render_page("task-form", "新建任务")


@bp.get("/tasks/<task_id>")
@page_login_required
def task_detail(task_id: str):
    return render_page("task-detail", "任务详情", task_id=task_id)


@bp.get("/tasks/<task_id>/edit")
@page_login_required
def task_edit(task_id: str):
    return render_page("task-form", "编辑任务", task_id=task_id)


@bp.get("/runs/<int:run_id>")
@page_login_required
def run_detail(run_id: int):
    return render_page("run-detail", "执行详情", run_id=run_id)


@bp.get("/snapshots")
@page_login_required
def snapshots():
    return render_page("snapshots", "快照")


@bp.get("/restore")
@page_login_required
def restore():
    return render_page("restore", "恢复")


@bp.get("/verify")
@page_login_required
def verify():
    return render_page("verify", "校验")


@bp.get("/logs")
@page_login_required
def logs():
    return render_page("logs", "日志")


@bp.get("/settings")
@page_login_required
def settings_page():
    return render_page("settings", "设置")
