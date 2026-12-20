"""交互式 CLI 包：`python cli.py shell` 进入，`shell -c "指令"` 单次执行；
`python cli.py serve shell` 让面板与控制台同进程运行（日志继续输出到控制台）。

模块划分：
  registry.py  命令对象、注册表、轻量参数解析
  output.py    表格/JSON/键值输出与格式化
  shell.py     读取终端指令、别名展开、会话与历史
  helpers.py   任务取用、确认、等待运行
  commands/    按领域拆分的命令实现（会话/任务/执行/仓库/运行/日志/系统）
  docs/CLI.md  完整命令手册
"""

from app.cli.shell import build_registry, run_once, run_shell, execute_line

__all__ = ["build_registry", "run_shell", "run_once", "execute_line"]
