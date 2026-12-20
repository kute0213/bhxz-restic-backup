"""命令注册总入口：按领域拆分，每个领域一个模块，互不依赖。"""

from __future__ import annotations

from app.cli.registry import Registry


def register_all(registry: Registry) -> None:
    from app.cli.commands import (
        meta,
        ops,
        repo,
        runs,
        logs,
        system,
        tasks,
    )

    for module in (meta, tasks, ops, repo, runs, logs, system):
        module.register(registry)
